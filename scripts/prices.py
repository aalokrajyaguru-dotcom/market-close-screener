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

def nse_bhavcopy(d):
    url = f"https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
    body, st = get(url, cache_key=f"bhav/nse_{d:%Y%m%d}.zip", retries=2, min_gap=0.8)
    return _rows_from_zip(body) if st == 200 else []

def bse_bhavcopy(d):
    url = f"https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{d:%Y%m%d}_F_0000.CSV"
    body, st = get(url, cache_key=f"bhav/bse_{d:%Y%m%d}.csv", retries=2, min_gap=0.8)
    if st != 200:
        return []
    return list(csv.DictReader(io.StringIO(body.decode("utf-8", "replace"))))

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

def aggregate_monthly(start, end, isins=None):
    """Fold daily bhavcopies in [start, end] into monthly H/L/close per
    ISIN. Resumable: state file records processed dates; each call does
    at most the requested range. Returns days processed."""
    state = load_json(DATA / "state.json", {}) or {}
    done = set(state.get("price_days_done", []))
    monthly = {}
    d, processed = start, 0
    while d <= end:
        if d.weekday() < 5 and d.isoformat() not in done:
            rows = []
            for src, fn in (("NSE", nse_bhavcopy), ("BSE", bse_bhavcopy)):
                for r in fn(d):
                    isin = (r.get("ISIN") or "").strip()
                    if not isin.startswith("INE") or (isins and isin not in isins):
                        continue
                    try:
                        rows.append((isin, src, float(r["HghPric"]),
                                     float(r["LwPric"]), float(r["ClsPric"])))
                    except Exception:
                        continue
            # NSE preferred per ISIN per day
            by_isin = {}
            for isin, src, h, l, c in rows:
                if isin not in by_isin or src == "NSE":
                    by_isin[isin] = (h, l, c)
            month = d.strftime("%Y-%m")
            for isin, (h, l, c) in by_isin.items():
                m = monthly.setdefault(isin, {}).setdefault(
                    month, {"month": month, "high": h, "low": l, "close": c, "last": d.isoformat()})
                m["high"] = max(m["high"], h)
                m["low"] = min(m["low"], l)
                if d.isoformat() >= m["last"]:
                    m["close"], m["last"] = c, d.isoformat()
            done.add(d.isoformat())
            processed += 1
            if processed % 60 == 0:
                state["price_days_done"] = sorted(done)
                save_json(DATA / "state.json", state)
                print(f"  ...{processed} days, at {d}", flush=True)
        d += timedelta(days=1)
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
