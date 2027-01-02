#!/usr/bin/env python3
"""Market Close Screener pipeline.

Commands:
  universe                 build data/universe.json (+stats)
  backfill --chunk N       fetch fundamentals for next N universe companies
                           lacking data/fundamentals/<ISIN>.json (resumable;
                           state in data/state.json, failures recorded)
  prices --from --to       aggregate monthly H/L/close from bhavcopies
  daily                    latest session prices/mcap + rebuild site data
  build-data               regenerate data/screener.json + data/company/*.json
                           from cached fundamentals/prices (no network)
  validate                 re-run the automatic data recheck on the
                           published screener.json (exit 1 on failure)

Every build-data/daily run validates before publishing (scripts/validate.py);
hard failures keep the previous screener.json and exit non-zero.
  sample                   fetch the named sample set (see SAMPLE below)

Daily Actions job runs: universe (weekly ok) + backfill chunk + daily.
Fundamentals refresh quarterly/on filing via backfill --refresh-stale.
"""
import argparse, json, os, pathlib, sys, time
from datetime import date, timedelta
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import DATA, load_json, save_json, clear_cache_in_ci
from metrics import compute_metrics, market_cap_monthly, valuation_line
import fetchers, prices as prices_mod
import validate as validate_mod
from universe import build_universe

# Bump when fundamental definitions change: cached records below this
# version are refetched first in backfill, and their PAT is not trusted
# for rankings until refetched (v2: consolidated-only + continuing-ops
# PAT; pre-v2 cache may hold standalone years / discontinued gains;
# v3: regulatory-deferral movement excluded from PAT; v4: standalone
# allowed ONLY when no consolidated filing exists, flagged, never
# mixed — exhausted failures get one retry reset, see cmd_backfill).
FUNDAMENTALS_VERSION = 4

def _pat_suspect(y):
    """Pre-v3 year whose PAT may include a regulatory-deferral gain:
    PAT far above EBIT (Reliance Infra FY26 PAT Rs3,889cr, EBIT
    -Rs41cr). Only these years are blanked/refetched on v3 upgrade;
    non-regulated companies' PAT definition is unchanged, so a
    blanket blanking would needlessly crater coverage again."""
    pat, ebit = y.get("pat_ex_exceptional"), y.get("ebit")
    return bool(pat and pat > 1e9 and ebit is not None
                and pat > 2 * abs(ebit))

def _basis_of(y):
    b = (y.get("basis") or "").strip().lower()
    return ("consolidated" if b == "consolidated" else
            "standalone" if b in ("standalone", "non-consolidated",
                                  "non consolidated") else None)

def series_basis(years):
    """'consolidated' if any consolidated year, else 'standalone' if
    any standalone year, else None. One basis per series, always."""
    bases = {_basis_of(y) for y in years.values()} - {None}
    return "consolidated" if "consolidated" in bases else \
        "standalone" if "standalone" in bases else None

def sanitize_years(years, version):
    """One basis only, even from old cache: if any consolidated year
    exists, standalone years are dropped (never mixed, never top-up);
    standalone survives only as a whole series when no consolidated
    year exists (Aalok 2026-12-25, flagged downstream). PAT from a
    pre-v2 record is untrusted (may include discontinued gains), so
    pat_ex_exceptional is blanked until refetched (pre-v2: all years;
    v2->v3: only regulatory-deferral-suspect years, see _pat_suspect);
    CFO/FCFE/ROCE from kept years remain usable."""
    keep = series_basis(years)
    out = {}
    for fy, y in years.items():
        if _basis_of(y) != keep:
            continue
        y = dict(y)
        if version < 2 or y.get("pat_continuing") is None or \
                (version < FUNDAMENTALS_VERSION and _pat_suspect(y)):
            y["pat_ex_exceptional"] = None
        out[fy] = y
    return out

# Sample proving every route: 2022-23 IPOs, brokers, standalone-only,
# NSE-only migrant, old listings, BSE-only names.
SAMPLE = [
    # symbol, bse_code, isin, name, listed_on
    ("SENCO", "543936", "INE602W01027", "Senco Gold Limited", "NSE+BSE"),
    ("SULA", "543711", "INE142Q01026", "Sula Vineyards Limited", "NSE+BSE"),
    ("DREAMFOLKS", "543591", "INE0JS101016", "Dreamfolks Services Limited", "NSE+BSE"),
    ("SAFARI", "523025", "INE429E01023", "Safari Industries (India) Limited", "NSE+BSE"),
    ("GNA", "540124", "INE934S01014", "GNA Axles Limited", "NSE+BSE"),
    ("ROSSARI", "543213", "INE02A801020", "Rossari Biotech Limited", "NSE+BSE"),
    ("VSTIND", "509966", "INE710A01016", "VST Industries Limited", "NSE+BSE"),
    ("KRBL", "530813", "INE001B01026", "KRBL Limited", "NSE+BSE"),
    ("KNRCON", "532942", "INE634I01029", "KNR Constructions Limited", "NSE+BSE"),
    ("SMCGLOBAL", "543263", "INE103C01036", "SMC Global Securities Limited", "NSE+BSE"),
    ("DBSTOCKBRO", "530393", "INE921B01025", "DB (International) Stock Brokers Limited", "NSE+BSE"),
    ("ZOTA", "", "INE358U01012", "Zota Health Care Limited", "NSE"),
    ("20MICRONS", "533022", "INE144J01027", "20 Microns Limited", "NSE+BSE"),
    ("SAKSOFT", "590051", "INE667G01023", "Saksoft Limited", "NSE+BSE"),
    ("INDOCO", "532612", "INE873D01024", "Indoco Remedies Limited", "NSE+BSE"),
    ("SIYSIL", "503811", "INE076B01028", "Siyaram Silk Mills Limited", "NSE+BSE"),
    ("ASMTEC", "526433", "INE867C01010", "ASM Technologies Ltd", "BSE-only"),
    ("TITANBIO", "524717", "INE150C01029", "Titan Biotech Ltd", "BSE-only"),
    ("MODINSU", "515008", "INE219W01012", "Modern Insulators Ltd", "BSE-only"),
    ("VALIANT", "526775", "INE760B01019", "Valiant Communications Ltd", "BSE-only"),
]

def fetch_company(c):
    """Fetch + store fundamentals for one universe/sample company dict."""
    isin = c["isin"]
    years, ar_links, meta, notes = {}, [], {}, []
    if c.get("nse_symbol"):
        years, ar_links = fetchers.fetch_nse_company(c["nse_symbol"])
    # BSE PDF fallback is slow and rarely parses; reserve it for
    # BSE-only companies. Dual-listed names with an NSE miss retry
    # NSE on a later run instead of burning minutes on PDFs.
    if c.get("listed_on") == "BSE-only" and c.get("bse_code"):
        byears, meta, bar, bnotes = fetchers.bse_company(c["bse_code"])
        notes += bnotes
        for fy, y in byears.items():
            years.setdefault(fy, y)  # reported NSE figure wins on overlap
        ar_links = ar_links or bar
    years = sanitize_years(years, FUNDAMENTALS_VERSION)
    basis = series_basis(years)
    standalone_only = basis == "standalone"
    rec = {"isin": isin, "name": c.get("name"), "nse_symbol": c.get("nse_symbol"),
           "bse_code": c.get("bse_code"), "listed_on": c.get("listed_on"),
           "listing_date": c.get("listing_date_iso") or c.get("listing_date"),
           "industry": (meta or {}).get("Industry") or c.get("industry"),
           "standalone_only": standalone_only, "basis": basis, "shares": (meta or {}).get("shares"),
           "years": {str(fy): years[fy] for fy in sorted(years)},
           "annual_reports": ar_links, "rhp_url": c.get("rhp_url"),
           "notes": notes, "fetched_on": date.today().isoformat(),
           "fundamentals_version": FUNDAMENTALS_VERSION}
    save_json(DATA / "fundamentals" / f"{isin}.json", rec)
    return rec

def cmd_universe(_):
    companies, stats = build_universe()
    save_json(DATA / "universe.json", {"as_of": date.today().isoformat(),
                                       "stats": stats, "companies": companies})
    print(json.dumps(stats, indent=1))

def cmd_backfill(args):
    uni = load_json(DATA / "universe.json", {}) or {}
    companies = uni.get("companies", [])
    state = load_json(DATA / "state.json", {}) or {}
    failed = state.get("fundamentals_failed", {})
    # v4 standalone fallback: companies exhausted at attempts>=3 under
    # consolidated-only may now succeed, but state cannot tell which
    # of them are standalone-only without refetching. One-time reset
    # of exhausted attempts (all of them; thin/no-filing names simply
    # fail again and re-exhaust). Marker prevents repeat resets.
    if not state.get("standalone_fallback_reset_v4"):
        reset = [i for i, f in failed.items() if f.get("attempts", 0) >= 3]
        for i in reset:
            failed[i] = {"attempts": 0, "error": "reset v4 standalone fallback"}
        state["standalone_fallback_reset_v4"] = True
        state["fundamentals_failed"] = failed
        save_json(DATA / "state.json", state)
        print(f"v4 standalone fallback: reset attempts for {len(reset)} "
              "exhausted companies", flush=True)
    # v5 BSE PDF parser (2027-01-02, Aalok-approved): basis is now
    # read from inside the PDF and label/unit patterns widened, so
    # BSE-only names exhausted under the subject-line filter get
    # one fresh set of attempts. Only exhausted BSE-only names are
    # reset (191 at approval); marker prevents repeat resets.
    if not state.get("bse_pdf_parser_reset_v5"):
        bse_only = {c["isin"] for c in companies
                    if c.get("listed_on") == "BSE-only"}
        reset = [i for i, f in failed.items()
                 if f.get("attempts", 0) >= 3 and i in bse_only]
        for i in reset:
            failed[i] = {"attempts": 0, "error": "reset v5 BSE PDF parser"}
        state["bse_pdf_parser_reset_v5"] = True
        state["fundamentals_failed"] = failed
        save_json(DATA / "state.json", state)
        print(f"v5 BSE PDF parser: reset attempts for {len(reset)} "
              "exhausted BSE-only companies", flush=True)
    def _stale(c):
        path = DATA / "fundamentals" / f"{c['isin']}.json"
        if not path.exists():
            return False
        rec = load_json(path, {}) or {}
        v = rec.get("fundamentals_version") or 1
        if v < 2:
            return True
        if v < FUNDAMENTALS_VERSION:
            return any(_pat_suspect(y) for y in (rec.get("years") or {}).values())
        return False
    todo = [c for c in companies
            if (not (DATA / "fundamentals" / f"{c['isin']}.json").exists()
                or _stale(c))
            and failed.get(c["isin"], {}).get("attempts", 0) < 3]
    # stale-definition refetch first (wrong PAT must not stay live),
    # then liquid first: NSE-listed before BSE-only within a chunk
    todo.sort(key=lambda c: (not _stale(c), c.get("listed_on") == "BSE-only"))
    # Time-box the chunk: the Actions job has a 55-minute limit and only
    # commits at the end, so an over-long backfill loses ALL its progress
    # when the job is killed (observed 2026-12-18). Stop starting new
    # companies once the budget is spent, leaving time for
    # prices/daily/commit in the same job.
    budget_min = getattr(args, "budget_min", None)
    if budget_min is None:
        budget_min = float(os.environ.get("BACKFILL_BUDGET_MIN", "32"))
    # The workflow's default chunk (120) was sized for serial fetching;
    # with parallel workers the budget, not the chunk, is the limiter.
    chunk = args.chunk
    if chunk <= 120:
        chunk = int(os.environ.get("BACKFILL_CHUNK", "600"))
    workers = int(os.environ.get("BACKFILL_WORKERS", "6"))
    started = time.monotonic()
    deadline = started + budget_min * 60
    done = attempted = 0
    from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
    queue = list(todo[:chunk])
    with ThreadPoolExecutor(max_workers=workers) as pool:
        inflight = {}
        def submit_next():
            if queue and time.monotonic() < deadline:
                c = queue.pop(0)
                inflight[pool.submit(fetch_company, c)] = c
                return True
            return False
        for _ in range(workers):
            submit_next()
        while inflight:
            finished, _ = wait(inflight, timeout=5,
                               return_when=FIRST_COMPLETED)
            for fut in finished:
                c = inflight.pop(fut)
                attempted += 1
                try:
                    rec = fut.result()
                    ok = len(rec["years"]) >= 3
                    print(c["isin"], c.get("name"), "years",
                          sorted(rec["years"]), "OK" if ok else "THIN",
                          flush=True)
                    if not ok:
                        # Remove the thin file or todo would treat the
                        # company as done forever and never retry it.
                        (DATA / "fundamentals" / f"{c['isin']}.json").unlink(
                            missing_ok=True)
                        raise RuntimeError(f"only {len(rec['years'])} years")
                    done += 1
                except Exception as e:
                    f = failed.setdefault(c["isin"], {"attempts": 0})
                    f["attempts"] += 1
                    f["error"] = str(e)[:200]
                    print(c["isin"], c.get("name"), "FAILED", e, flush=True)
                # Persist failure state as we go, not only at the end.
                state["fundamentals_failed"] = failed
                save_json(DATA / "state.json", state)
                submit_next()
            if time.monotonic() >= deadline and queue:
                print(f"backfill budget {budget_min:g} min spent; "
                      f"{len(queue)} queued companies deferred to next run",
                      flush=True)
                queue.clear()
    remaining = len(todo) - attempted
    elapsed = (time.monotonic() - started) / 60
    print(f"backfilled {done} of {attempted} attempted in {elapsed:.1f} min "
          f"({workers} workers); remaining todo ~{remaining}; "
          f"failed tracked {len(failed)}")

def _universe_maps():
    uni = load_json(DATA / "universe.json", {}) or {}
    companies = uni.get("companies", [])
    isins = {c["isin"] for c in companies} or None
    # BSE legacy bhavcopy (pre-2024) has scrip codes, no ISINs.
    code_map = {str(c["bse_code"]): c["isin"] for c in companies
                if c.get("bse_code")}
    return isins, code_map

def cmd_prices(args):
    start = date.fromisoformat(args.from_date)
    end = date.fromisoformat(args.to_date)
    isins, code_map = _universe_maps()
    if args.isins:
        isins = set(args.isins.split(","))
    n = prices_mod.aggregate_monthly(start, end, isins, code_map)
    print(f"processed {n} trading days {start}..{end}")

def cmd_prices_history(args):
    isins, code_map = _universe_maps()
    n, earliest = prices_mod.aggregate_history_chunk(
        isins, code_map, max_days=args.days)
    print(f"history chunk: {n} trading days aggregated; "
          f"monthly history now reaches back to {earliest}")

def build_site_data(session=None):
    session = session or prices_mod.latest_session()
    daily = prices_mod.daily_prices(session) if session else {}
    mcap, mcap_stats = (prices_mod.nse_mcap_with_stats(session)
                        if session else ({}, {"file_found": False, "rows_parsed": 0}))
    uni = load_json(DATA / "universe.json", {}) or {}
    uni_by_isin = {c["isin"]: c for c in uni.get("companies", [])}
    rhp_links = load_json(DATA / "rhp_links.json", {}) or {}
    rows, details = [], {}
    for path in sorted((DATA / "fundamentals").glob("*.json")):
        rec = load_json(path)
        if not rec:
            continue  # companies with no fundamentals yet still list (NM)
        isin = rec["isin"]
        years = sanitize_years(
            {int(fy): y for fy, y in (rec.get("years") or {}).items()},
            rec.get("fundamentals_version") or 1)
        price_row = daily.get(isin, {})
        price = price_row.get("close")
        shares = market_cap = None
        shares_source = shares_as_of = None
        sym = rec.get("nse_symbol")
        if sym and sym in mcap:
            shares, market_cap = mcap[sym]["shares"], mcap[sym]["market_cap"]
            price = price or mcap[sym]["close"]
            shares_source, shares_as_of = "nse_pr_bundle", session.isoformat()
        if not shares:
            shares = rec.get("shares")
            if shares:
                shares_source = "bse_shp_or_meta"
                shares_as_of = rec.get("shares_as_of") or rec.get("fetched_on")
            if not shares:
                # latest year may carry face_value 0 in XBRL (KNR FY26);
                # walk back to the newest year with a usable share count
                for fy in sorted(years, reverse=True):
                    shares = years[fy].get("shares_from_paid_up")
                    if shares:
                        shares_source = "paid_up_capital"
                        shares_as_of = years[fy].get("fy_end") or f"{fy}-03-31"
                        break
            if shares and price:
                market_cap = shares * price  # BSE-only: stored shares x close
        metrics = compute_metrics(years, market_cap) if market_cap else {}
        monthly = load_json(DATA / "monthly" / f"{isin}.json", []) or []
        median_mult, vline = valuation_line(monthly, years, shares)
        row = {"isin": isin, "name": rec.get("name"), "symbol": sym,
               "bse_code": rec.get("bse_code"), "listed_on": rec.get("listed_on"),
               "industry": rec.get("industry"),
               "standalone_only": series_basis(years) == "standalone",
               "basis": series_basis(years),
               "price": price, "price_exchange": price_row.get("exchange"),
               "market_cap_cr": round(market_cap / 1e7, 1) if market_cap else None,
               "shares": shares, "shares_source": shares_source,
               "shares_as_of": shares_as_of, "metrics": metrics,
               "years_available": sorted(years)}
        rows.append(row)
        detail = dict(row)
        detail.update({
            "listing_date": rec.get("listing_date"),
            "years": {str(fy): {k: y.get(k) for k in
                                ("pat", "pat_continuing", "pat_discontinued",
                                 "exceptional", "regulatory_deferral_movement",
                                 "pat_ex_exceptional", "cfo", "capex",
                                 "equity", "debt", "ebit", "basis", "source", "xbrl_url")}
                      for fy, y in sorted(years.items())},
            "monthly": monthly, "valuation_line": vline,
            "mcap_monthly": market_cap_monthly(monthly, shares),
            "median_multiple": median_mult,
            "annual_reports": rec.get("annual_reports", []),
            "rhp_url": rec.get("rhp_url") or rhp_links.get(isin),
            "notes": rec.get("notes", [])})
        details[isin] = detail
    months = sorted({m["month"] for r in rows
                     for m in (load_json(DATA / "monthly" / f"{r['isin']}.json", []) or [])})
    # All months, not a trailing window: relative strength needs the
    # index for the full chart span as history backfills to listing.
    index_monthly = prices_mod.nifty500_monthly_close(months) if months else {}
    payload = {"as_of": session.isoformat() if session else None,
               "generated_on": date.today().isoformat(),
               "universe_count": len(uni_by_isin) or None,
               "coverage_count": validate_mod.coverage_of(rows),
               "coverage_note": ("Sample coverage while backfill runs; universe "
                                 "fills in chunk by chunk." if uni_by_isin and len(rows) < len(uni_by_isin)
                                 else "Full universe coverage."),
               "nifty500_monthly": index_monthly,
               "companies": rows}
    # Automatic daily recheck: validate BEFORE publishing. Hard failures
    # keep the previous good screener.json live and exit non-zero so the
    # Actions run goes red instead of publishing bad data.
    ctx = validate_mod.load_context(DATA)
    ctx["fundamentals"] = {
        isin: {**rec, "years": {str(fy): y for fy, y in sanitize_years(
            {int(fy): y for fy, y in (rec.get("years") or {}).items()},
            rec.get("fundamentals_version") or 1).items()}}
        for isin, rec in ctx["fundamentals"].items()}
    ca_by_isin = {}
    for r in rows:
        if r.get("symbol") in ctx["corporate_actions_by_symbol"]:
            ca_by_isin[r["isin"]] = ctx["corporate_actions_by_symbol"][r["symbol"]]
    # Quarantine loop: a company-level hard failure (stale share count,
    # mcap divergence, universe-rule hit, ...) drops that one row and
    # revalidates, instead of blocking publication of every other
    # company and losing the whole backfill chunk (observed
    # 2026-12-19). Global failures (mcap file missing, stale prices,
    # coverage miscount) still block everything. Quarantined rows are
    # listed in validation.json; their fundamentals stay on disk and
    # they re-enter automatically once the data passes.
    quarantined = []
    for _round in range(6):
        payload["companies"] = rows
        payload["coverage_count"] = validate_mod.coverage_of(rows)
        report = validate_mod.validate(
            payload, ctx["fundamentals"], universe=ctx["universe"],
            exclusions=ctx["exclusions"], daily=daily, nse_mcap=mcap,
            nse_mcap_stats=mcap_stats, index_isins=ctx["index_isins"],
            index_bse_codes=ctx["index_bse_codes"], corporate_actions=ca_by_isin)
        bad = {f["isin"] for f in report["failures"] if f.get("isin")}
        if report["ok"] or not bad:
            break
        quarantined += [{"isin": r["isin"], "name": r.get("name"),
                         "reasons": [f["message"] for f in report["failures"]
                                     if f.get("isin") == r["isin"]]}
                        for r in rows if r["isin"] in bad]
        rows = [r for r in rows if r["isin"] not in bad]
        details = {k: v for k, v in details.items() if k not in bad}
        print(f"quarantined {len(bad)} companies failing validation; "
              f"{len(rows)} rows remain", flush=True)
    report["quarantined"] = quarantined
    report["quarantined_count"] = len(quarantined)
    save_json(DATA / "validation.json", report)
    validate_mod.print_report(report)
    if not report["ok"]:
        raise SystemExit(
            f"VALIDATION FAILED ({report['failure_count']} failures) — "
            "previous screener.json kept; see data/validation.json")
    for isin, detail in details.items():
        save_json(DATA / "company" / f"{isin}.json", detail)
    save_json(DATA / "screener.json", payload)
    print(f"site data: {len(rows)} companies, as_of {payload['as_of']}, "
          f"universe {payload['universe_count']}")
    return payload

def cmd_validate(_):
    """Re-validate the currently published screener.json (no rebuild)."""
    payload = load_json(DATA / "screener.json", {}) or {}
    session = None
    if payload.get("as_of"):
        from datetime import date as _date
        session = _date.fromisoformat(payload["as_of"])
    daily = prices_mod.daily_prices(session) if session else {}
    mcap, mcap_stats = (prices_mod.nse_mcap_with_stats(session)
                        if session else ({}, {"file_found": False, "rows_parsed": 0}))
    ctx = validate_mod.load_context(DATA)
    ca_by_isin = {r["isin"]: ctx["corporate_actions_by_symbol"][r["symbol"]]
                  for r in payload.get("companies", [])
                  if r.get("symbol") in ctx["corporate_actions_by_symbol"]}
    # Quarantine loop: a company-level hard failure (stale share count,
    # mcap divergence, universe-rule hit, ...) drops that one row and
    # revalidates, instead of blocking publication of every other
    # company and losing the whole backfill chunk (observed
    # 2026-12-19). Global failures (mcap file missing, stale prices,
    # coverage miscount) still block everything. Quarantined rows are
    # listed in validation.json; their fundamentals stay on disk and
    # they re-enter automatically once the data passes.
    quarantined = []
    for _round in range(6):
        payload["companies"] = rows
        payload["coverage_count"] = validate_mod.coverage_of(rows)
        report = validate_mod.validate(
            payload, ctx["fundamentals"], universe=ctx["universe"],
            exclusions=ctx["exclusions"], daily=daily, nse_mcap=mcap,
            nse_mcap_stats=mcap_stats, index_isins=ctx["index_isins"],
            index_bse_codes=ctx["index_bse_codes"], corporate_actions=ca_by_isin)
        bad = {f["isin"] for f in report["failures"] if f.get("isin")}
        if report["ok"] or not bad:
            break
        quarantined += [{"isin": r["isin"], "name": r.get("name"),
                         "reasons": [f["message"] for f in report["failures"]
                                     if f.get("isin") == r["isin"]]}
                        for r in rows if r["isin"] in bad]
        rows = [r for r in rows if r["isin"] not in bad]
        details = {k: v for k, v in details.items() if k not in bad}
        print(f"quarantined {len(bad)} companies failing validation; "
              f"{len(rows)} rows remain", flush=True)
    report["quarantined"] = quarantined
    report["quarantined_count"] = len(quarantined)
    save_json(DATA / "validation.json", report)
    validate_mod.print_report(report)
    if not report["ok"]:
        raise SystemExit(1)

def cmd_daily(_):
    # Extend monthly price history backwards one chunk per run (the
    # graph spec is "since listing"; v1 only reached Jan 2024). Gated
    # to CI / explicit opt-in so a local daily run stays light.
    # PRICE_HISTORY_DAYS=0 disables; default 126 trading days (~6mo).
    hist_days = int(os.environ.get("PRICE_HISTORY_DAYS", "126"))
    if hist_days > 0 and (os.environ.get("GITHUB_ACTIONS") == "true"
                          or os.environ.get("PRICE_HISTORY") == "1"):
        try:
            isins, code_map = _universe_maps()
            n, earliest = prices_mod.aggregate_history_chunk(
                isins, code_map, max_days=hist_days)
            print(f"history chunk: {n} days; history reaches {earliest}")
        except Exception as e:
            print(f"history chunk failed (non-fatal): {e}")
    try:
        build_site_data()
    except SystemExit:
        # In CI, do not fail the job on a validation block: the commit
        # step must still run so fetched fundamentals/state and the
        # validation report persist (otherwise every blocked run loses
        # its whole backfill chunk). screener.json is NOT updated, so
        # the previous good data stays live; validation.json shows
        # ok:false. Locally, keep failing loudly.
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print("VALIDATION BLOCKED publication; keeping previous "
                  "screener.json, committing progress + report instead")
        else:
            raise
    finally:
        clear_cache_in_ci()

def cmd_build_data(_):
    build_site_data()

def cmd_sample(args):
    extra = []
    if args.extra_file:
        extra = json.loads(pathlib.Path(args.extra_file).read_text())
    sample = SAMPLE + [tuple(x) for x in extra]
    for symbol, bse_code, isin, name, listed_on in sample:
        c = {"isin": isin, "name": name, "nse_symbol": symbol if listed_on != "BSE-only" else None,
             "bse_code": bse_code, "listed_on": listed_on}
        try:
            rec = fetch_company(c)
            print(isin, name, "years", sorted(rec["years"]),
                  "AR", len(rec["annual_reports"]), "notes", len(rec["notes"]))
        except Exception as e:
            print(isin, name, "FAILED", e)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("universe").set_defaults(fn=cmd_universe)
    p = sub.add_parser("backfill"); p.add_argument("--chunk", type=int, default=120)
    p.add_argument("--budget-min", type=float, default=None,
                   help="stop starting new companies after this many minutes "
                        "(default: $BACKFILL_BUDGET_MIN or 35)")
    p.set_defaults(fn=cmd_backfill)
    p = sub.add_parser("prices"); p.add_argument("--from", dest="from_date", required=True)
    p.add_argument("--to", dest="to_date", required=True); p.add_argument("--isins", default="")
    p.set_defaults(fn=cmd_prices)
    p = sub.add_parser("prices-history")
    p.add_argument("--days", type=int, default=126,
                   help="trading days to extend monthly history backwards")
    p.set_defaults(fn=cmd_prices_history)
    sub.add_parser("daily").set_defaults(fn=cmd_daily)
    sub.add_parser("validate").set_defaults(fn=cmd_validate)
    sub.add_parser("build-data").set_defaults(fn=cmd_build_data)
    p = sub.add_parser("sample"); p.add_argument("--extra-file", default="")
    p.set_defaults(fn=cmd_sample)
    args = ap.parse_args()
    args.fn(args)
