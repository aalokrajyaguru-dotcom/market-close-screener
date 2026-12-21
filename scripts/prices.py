"""Daily prices/market cap + monthly history aggregation from official
bhavcopies. One file per day per exchange covers every company, so the
history backfill is chunked by date range across Actions runs and only
monthly aggregates are stored (data/monthly/<ISIN>.json). Prices are
unadjusted; split/bonus adjustment factors come from the NSE corporate
actions API where parseable (demergers have no clean factor — disclosed)."""
import csv, io, json, re, zipfile
from datetime import date, timedelta
from common import get, get_json, DATA, load_json, save_json

def _rows_from_zip(body):
    zf = zipfile.ZipFile(io.BytesIO(body))
    name = zf.namelist()[0]
    return list(csv.DictReader(io.StringIO(zf.read(name).decode("utf-8", "replace"))))

def _normalise_rows(rows, exchange):
    """Map any bhavcopy vintage to {ISIN, HghPric, LwPric, ClsPric,
    TckrSymb/FinInstrmId}. The current UDiFF format only exists from
    2024; the Value Line graph needs history back to listing, so the
    legacy formats are parsed too:
      NSE legacy cmDDMMMYYYYbhav.csv: SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,
        ...,ISIN (ISIN present in the file).
      BSE legacy EQDDMMYY.CSV: SC_CODE,SC_NAME,SC_GROUP,...,OPEN,HIGH,
        LOW,CLOSE — NO ISIN, so rows carry bse_code and the caller maps
        code -> ISIN from the universe.
    Rows that cannot be identified are dropped, never guessed."""
    out = []
    for r in rows:
        keys = {(k or "").strip().upper(): v for k, v in r.items()}
        try:
            if "ISIN" in keys and "HGHPRIC" in keys:          # UDiFF (2024+)
                rec = {"ISIN": (keys.get("ISIN") or "").strip(),
                       "HghPric": keys.get("HGHPRIC"), "LwPric": keys.get("LWPRIC"),
                       "ClsPric": keys.get("CLSPRIC"),
                       "TckrSymb": (keys.get("TCKRSYMB") or "").strip(),
                       "FinInstrmId": (keys.get("FININSTRMID") or "").strip(),
                       "SctySrs": (keys.get("SCTYSRS") or "").strip()}
            elif exchange == "NSE" and "SYMBOL" in keys:      # NSE legacy
                if (keys.get("SERIES") or "").strip() not in ("EQ", "BE", "BZ"):
                    continue
                rec = {"ISIN": (keys.get("ISIN") or "").strip(),
                       "HghPric": keys.get("HIGH"), "LwPric": keys.get("LOW"),
                       "ClsPric": keys.get("CLOSE"),
                       "TckrSymb": (keys.get("SYMBOL") or "").strip(),
                       "FinInstrmId": "", "SctySrs": (keys.get("SERIES") or "").strip()}
            elif exchange == "BSE" and "SC_CODE" in keys:     # BSE legacy
                if (keys.get("SC_TYPE") or "").strip() not in ("Q", ""):
                    continue
                rec = {"ISIN": "", "HghPric": keys.get("HIGH"),
                       "LwPric": keys.get("LOW"), "ClsPric": keys.get("CLOSE"),
                       "TckrSymb": "", "SctySrs": "",
                       "FinInstrmId": (keys.get("SC_CODE") or "").strip()}
            else:
                continue
            float(rec["HghPric"]); float(rec["LwPric"]); float(rec["ClsPric"])
        except Exception:
            continue
        out.append(rec)
    return out

def nse_bhavcopy(d):
    url = f"https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
    body, st = get(url, cache_key=f"bhav/nse_{d:%Y%m%d}.zip", retries=2, min_gap=0.8)
    if st == 200 and body[:2] == b"PK":
        return _normalise_rows(_rows_from_zip(body), "NSE")
    # Pre-UDiFF archive (history backfill before 2024).
    url = (f"https://nsearchives.nseindia.com/content/historical/EQUITIES/"
           f"{d:%Y}/" + f"{d:%b}".upper() + "/cm" + f"{d:%d%b%Y}".upper()
           + "bhav.csv.zip")
    body, st = get(url, cache_key=f"bhav/nse_legacy_{d:%Y%m%d}.zip",
                   retries=2, min_gap=0.8)
    return _normalise_rows(_rows_from_zip(body), "NSE") if st == 200 and body[:2] == b"PK" else []

def bse_bhavcopy(d):
    url = f"https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{d:%Y%m%d}_F_0000.CSV"
    body, st = get(url, cache_key=f"bhav/bse_{d:%Y%m%d}.csv", retries=2, min_gap=0.8)
    if st == 200 and b"ISIN" in body[:512]:
        return _normalise_rows(
            list(csv.DictReader(io.StringIO(body.decode("utf-8", "replace")))), "BSE")
    # Pre-UDiFF archive: EQDDMMYY_CSV.ZIP (verified live 2026-12-21).
    # The UDiFF URL for old dates returns an HTML page with status 200,
    # hence the ISIN sniff above instead of trusting the status code.
    url = f"https://www.bseindia.com/download/BhavCopy/Equity/EQ{d:%d%m%y}_CSV.ZIP"
    body, st = get(url, cache_key=f"bhav/bse_legacy_{d:%Y%m%d}.zip",
                   retries=2, min_gap=0.8)
    return _normalise_rows(_rows_from_zip(body), "BSE") if st == 200 and body[:2] == b"PK" else []

def parse_mcap_csv(text):
    """Parse PR-bundle mcap CSV text -> {symbol: {...}}.

    Headers carry trailing spaces (e.g. "Market Cap(Rs.)              ");
    normalise keys or every row raises KeyError and market cap silently
    falls back to paid-up-capital share counts (2026-12-18 audit).
    Header matching is case/space-insensitive for the known columns.
    """
    out = {}
    for raw in csv.DictReader(io.StringIO(text)):
        r = {(k or "").strip().lower(): v for k, v in raw.items()}
        try:
            out[r["symbol"].strip()] = {
                "shares": float(r["issue size"]),
                "market_cap": float(r["market cap(rs.)"]),
                "close": float(r["close price/paid up value(rs.)"]),
                "last_trade_date": r.get("last trade date")}
        except Exception:
            continue
    return out

def nse_mcap_with_stats(d):
    """PR bundle -> ({symbol: {...}}, stats). Stats let validation fail
    loudly if the file is missing or parses to zero rows instead of
    silently publishing fallback market caps."""
    url = f"https://nsearchives.nseindia.in/archives/equities/bhavcopy/pr/PR{d:%d%m%y}.zip"
    body, st = get(url, cache_key=f"bhav/pr_{d:%Y%m%d}.zip", retries=2, min_gap=0.8)
    if st != 200 or not body:
        return {}, {"file_found": False, "rows_parsed": 0, "status": st}
    zf = zipfile.ZipFile(io.BytesIO(body))
    out, found = {}, False
    for name in zf.namelist():
        if name.lower().startswith("mcap"):
            found = True
            out.update(parse_mcap_csv(zf.read(name).decode("utf-8", "replace")))
    return out, {"file_found": found, "rows_parsed": len(out), "status": st}

def nse_mcap(d):
    """PR bundle -> {symbol: {shares, market_cap, close, last_trade_date}}"""
    return nse_mcap_with_stats(d)[0]

def latest_session(lookback=10):
    """Most recent date with an NSE bhavcopy (polls back over holidays)."""
    d = date.today()
    for _ in range(lookback):
        if d.weekday() < 5 and nse_bhavcopy(d):
            return d
        d -= timedelta(days=1)
    return None

def daily_prices(d):
    """{isin: {close, exchange}} NSE preferred, BSE fills gaps."""
    out = {}
    for r in bse_bhavcopy(d):
        isin = (r.get("ISIN") or "").strip()
        if isin.startswith("INE"):
            try:
                out[isin] = {"close": float(r["ClsPric"]), "exchange": "BSE",
                             "bse_code": (r.get("FinInstrmId") or "").strip()}
            except Exception:
                pass
    for r in nse_bhavcopy(d):
        isin = (r.get("ISIN") or "").strip()
        if isin.startswith("INE") and (r.get("SctySrs") or "") in ("EQ", "BE", "BZ"):
            try:
                out[isin] = {"close": float(r["ClsPric"]), "exchange": "NSE",
                             "symbol": (r.get("TckrSymb") or "").strip()}
            except Exception:
                pass
    return out

def _day_rows(d, isins, bse_code_to_isin):
    """One day's {isin: (high, low, close)}, NSE preferred over BSE."""
    by_isin = {}
    for src, fn in (("BSE", bse_bhavcopy), ("NSE", nse_bhavcopy)):
        for r in fn(d):
            isin = (r.get("ISIN") or "").strip()
            if not isin.startswith("INE"):
                # BSE legacy rows have no ISIN; map scrip code via universe
                isin = (bse_code_to_isin or {}).get(
                    (r.get("FinInstrmId") or "").strip(), "")
            if not isin.startswith("INE") or (isins and isin not in isins):
                continue
            try:
                h, l, c = float(r["HghPric"]), float(r["LwPric"]), float(r["ClsPric"])
            except Exception:
                continue
            if h > 0 and l > 0 and c > 0:
                by_isin[isin] = (h, l, c)  # NSE processed last, wins
    return by_isin

def aggregate_monthly(start, end, isins=None, bse_code_to_isin=None, workers=6):
    """Fold daily bhavcopies in [start, end] into monthly H/L/close per
    ISIN. Resumable: state file records processed dates; each call does
    at most the requested range. Days are fetched in parallel (the
    aggregate pacing in common.get still caps request rate). A day that
    returns no rows at all (holiday, or both archives unreachable) is
    NOT marked done, so a transient 403 does not permanently hole the
    history — it is retried on a later run. Returns days processed."""
    state = load_json(DATA / "state.json", {}) or {}
    done = set(state.get("price_days_done", []))
    days = []
    d = start
    while d <= end:
        if d.weekday() < 5 and d.isoformat() not in done:
            days.append(d)
        d += timedelta(days=1)
    monthly, processed = {}, 0
    from concurrent.futures import ThreadPoolExecutor, as_completed
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_day_rows, day, isins, bse_code_to_isin): day
                for day in days}
        for fut in as_completed(futs):
            day = futs[fut]
            try:
                by_isin = fut.result()
            except Exception:
                by_isin = {}
            if not by_isin:
                continue  # holiday or unreachable: retry another run
            month = day.strftime("%Y-%m")
            for isin, (h, l, c) in by_isin.items():
                m = monthly.setdefault(isin, {}).setdefault(
                    month, {"month": month, "high": h, "low": l, "close": c,
                            "last": day.isoformat()})
                m["high"] = max(m["high"], h)
                m["low"] = min(m["low"], l)
                if day.isoformat() >= m["last"]:
                    m["close"], m["last"] = c, day.isoformat()
            done.add(day.isoformat())
            processed += 1
            if processed % 60 == 0:
                state["price_days_done"] = sorted(done)
                save_json(DATA / "state.json", state)
                print(f"  ...{processed} days aggregated", flush=True)
    for isin, months in monthly.items():
        path = DATA / "monthly" / f"{isin}.json"
        existing = {m["month"]: m for m in (load_json(path, []) or [])}
        for month, m in months.items():
            if month in existing:
                e = existing[month]
                e["high"] = max(e["high"], m["high"])
                e["low"] = min(e["low"], m["low"])
                if m["last"] >= e.get("last", ""):
                    e["close"], e["last"] = m["close"], m["last"]
            else:
                existing[month] = m
        save_json(path, [existing[k] for k in sorted(existing)])
    state["price_days_done"] = sorted(done)
    save_json(DATA / "state.json", state)
    return processed

HISTORY_FLOOR = date(2010, 1, 1)

def aggregate_history_chunk(isins=None, bse_code_to_isin=None, max_days=126):
    """Extend monthly history BACKWARDS from the earliest processed day,
    one chunk per daily run, towards HISTORY_FLOOR. The v1 backfill
    only reached Jan 2024 (36 months), so every graph showed 3 years
    regardless of listing age — this is what closes the gap to the
    spec's 'since listing'. ~126 trading days (6 months) per run at the
    shared 0.5s pacing is a few minutes inside the 55-min job.
    Returns (days_processed, earliest_date_now_covered or None)."""
    state = load_json(DATA / "state.json", {}) or {}
    done = sorted(state.get("price_days_done", []))
    if not done:
        return 0, None
    earliest = date.fromisoformat(done[0])
    if earliest <= HISTORY_FLOOR:
        return 0, earliest
    end = earliest - timedelta(days=1)
    start, count, d = end, 0, end
    while d >= HISTORY_FLOOR and count < max_days:
        if d.weekday() < 5:
            start, count = d, count + 1
        d -= timedelta(days=1)
    n = aggregate_monthly(start, end, isins, bse_code_to_isin)
    state = load_json(DATA / "state.json", {}) or {}
    done = sorted(state.get("price_days_done", []))
    return n, (date.fromisoformat(done[0]) if done else None)

def nifty500_monthly_close(months):
    """Month-end Nifty 500 close from NSE index archive (one file/month,
    trying last days of month). {month: close}"""
    out = load_json(DATA / "nifty500_monthly.json", {}) or {}
    for month in months:
        if month in out:
            continue
        y, m = int(month[:4]), int(month[5:7])
        for day in range(31, 24, -1):
            try:
                d = date(y, m, day)
            except ValueError:
                continue
            if d.weekday() >= 5:
                continue
            url = f"https://nsearchives.nseindia.com/content/indices/ind_close_all_{d:%d%m%Y}.csv"
            body, st = get(url, cache_key=f"indices/ind_close_{d:%Y%m%d}.csv",
                           retries=1, min_gap=0.8)
            if st != 200:
                continue
            for r in csv.DictReader(io.StringIO(body.decode("utf-8", "replace"))):
                if (r.get("Index Name") or "").strip() == "Nifty 500":
                    try:
                        out[month] = float(r["Closing Index Value"])
                    except Exception:
                        pass
            if month in out:
                break
    save_json(DATA / "nifty500_monthly.json", out)
    return out

def corporate_action_factors(symbol):
    """Parse split/bonus factors from NSE CA subjects. Returns list of
    {ex_date, factor, subject}; price before ex_date divides by factor.
    Demergers/rights are returned unparsed for disclosure."""
    data, st = get_json("https://www.nseindia.com/api/corporates-corporateActions",
                        params={"index": "equities", "symbol": symbol},
                        referer="https://www.nseindia.com/",
                        cache_key=f"ca/{symbol}.json")
    out = []
    for r in (data or []):
        subject = r.get("subject") or ""
        factor = None
        m = re.search(r"[Bb]onus\s+(\d+)\s*:\s*(\d+)", subject)
        if m:
            factor = (int(m.group(1)) + int(m.group(2))) / int(m.group(2))
        m = re.search(r"[Ss]plit.*?(\d+(?:\.\d+)?)\s*(?:to|->|-)\s*(\d+(?:\.\d+)?)", subject)
        if m and float(m.group(2)):
            factor = float(m.group(1)) / float(m.group(2))
        out.append({"ex_date": r.get("exDate"), "subject": subject, "factor": factor})
    return out
