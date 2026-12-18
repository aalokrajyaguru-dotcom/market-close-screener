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
  sample                   fetch the named sample set (see SAMPLE below)

Daily Actions job runs: universe (weekly ok) + backfill chunk + daily.
Fundamentals refresh quarterly/on filing via backfill --refresh-stale.
"""
import argparse, json, pathlib, sys
from datetime import date, timedelta
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import DATA, load_json, save_json
from metrics import compute_metrics, valuation_line
import fetchers, prices as prices_mod
from universe import build_universe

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
    if (not years or c.get("listed_on") == "BSE-only") and c.get("bse_code"):
        byears, meta, bar, bnotes = fetchers.bse_company(c["bse_code"])
        notes += bnotes
        for fy, y in byears.items():
            years.setdefault(fy, y)  # reported NSE figure wins on overlap
        ar_links = ar_links or bar
    standalone_only = bool(years) and all(
        (y.get("basis") or "").lower().startswith(("standalone", "non-consol"))
        for y in years.values())
    rec = {"isin": isin, "name": c.get("name"), "nse_symbol": c.get("nse_symbol"),
           "bse_code": c.get("bse_code"), "listed_on": c.get("listed_on"),
           "listing_date": c.get("listing_date_iso") or c.get("listing_date"),
           "industry": (meta or {}).get("Industry") or c.get("industry"),
           "standalone_only": standalone_only, "shares": (meta or {}).get("shares"),
           "years": {str(fy): years[fy] for fy in sorted(years)},
           "annual_reports": ar_links, "rhp_url": c.get("rhp_url"),
           "notes": notes, "fetched_on": date.today().isoformat()}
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
    todo = [c for c in companies
            if not (DATA / "fundamentals" / f"{c['isin']}.json").exists()
            and failed.get(c["isin"], {}).get("attempts", 0) < 3]
    # liquid first: NSE-listed before BSE-only within a chunk
    todo.sort(key=lambda c: c.get("listed_on") == "BSE-only")
    done = 0
    for c in todo[:args.chunk]:
        try:
            rec = fetch_company(c)
            ok = len(rec["years"]) >= 3
            print(c["isin"], c.get("name"), "years", sorted(rec["years"]), "OK" if ok else "THIN")
            if not ok:
                raise RuntimeError(f"only {len(rec['years'])} years")
            done += 1
        except Exception as e:
            f = failed.setdefault(c["isin"], {"attempts": 0})
            f["attempts"] += 1
            f["error"] = str(e)[:200]
            print(c["isin"], c.get("name"), "FAILED", e)
    state["fundamentals_failed"] = failed
    save_json(DATA / "state.json", state)
    remaining = len(todo) - min(args.chunk, len(todo))
    print(f"backfilled {done}; remaining todo ~{remaining}; failed tracked {len(failed)}")

def cmd_prices(args):
    start = date.fromisoformat(args.from_date)
    end = date.fromisoformat(args.to_date)
    isins = set(args.isins.split(",")) if args.isins else None
    if isins is None:
        uni = load_json(DATA / "universe.json", {}) or {}
        isins = {c["isin"] for c in uni.get("companies", [])} or None
    n = prices_mod.aggregate_monthly(start, end, isins)
    print(f"processed {n} trading days {start}..{end}")

def build_site_data(session=None):
    session = session or prices_mod.latest_session()
    daily = prices_mod.daily_prices(session) if session else {}
    mcap = prices_mod.nse_mcap(session) if session else {}
    uni = load_json(DATA / "universe.json", {}) or {}
    uni_by_isin = {c["isin"]: c for c in uni.get("companies", [])}
    rhp_links = load_json(DATA / "rhp_links.json", {}) or {}
    rows, detail_count = [], 0
    for path in sorted((DATA / "fundamentals").glob("*.json")):
        rec = load_json(path)
        if not rec:
            continue  # companies with no fundamentals yet still list (NM)
        isin = rec["isin"]
        years = {int(fy): y for fy, y in (rec.get("years") or {}).items()}
        price_row = daily.get(isin, {})
        price = price_row.get("close")
        shares = market_cap = None
        sym = rec.get("nse_symbol")
        if sym and sym in mcap:
            shares, market_cap = mcap[sym]["shares"], mcap[sym]["market_cap"]
            price = price or mcap[sym]["close"]
        if not shares:
            shares = rec.get("shares")
            if not shares:
                # latest year may carry face_value 0 in XBRL (KNR FY26);
                # walk back to the newest year with a usable share count
                for fy in sorted(years, reverse=True):
                    shares = years[fy].get("shares_from_paid_up")
                    if shares:
                        break
            if shares and price:
                market_cap = shares * price  # BSE-only: stored shares x close
        metrics = compute_metrics(years, market_cap) if market_cap else {}
        monthly = load_json(DATA / "monthly" / f"{isin}.json", []) or []
        median_mult, vline = valuation_line(monthly, years, shares)
        row = {"isin": isin, "name": rec.get("name"), "symbol": sym,
               "bse_code": rec.get("bse_code"), "listed_on": rec.get("listed_on"),
               "industry": rec.get("industry"), "standalone_only": rec.get("standalone_only"),
               "price": price, "price_exchange": price_row.get("exchange"),
               "market_cap_cr": round(market_cap / 1e7, 1) if market_cap else None,
               "shares": shares, "metrics": metrics,
               "years_available": sorted(years)}
        rows.append(row)
        detail = dict(row)
        detail.update({
            "listing_date": rec.get("listing_date"),
            "years": {str(fy): {k: y.get(k) for k in
                                ("pat", "exceptional", "pat_ex_exceptional", "cfo", "capex",
                                 "equity", "debt", "ebit", "basis", "source", "xbrl_url")}
                      for fy, y in sorted(years.items())},
            "monthly": monthly, "valuation_line": vline,
            "median_multiple": median_mult,
            "annual_reports": rec.get("annual_reports", []),
            "rhp_url": rec.get("rhp_url") or rhp_links.get(isin),
            "notes": rec.get("notes", [])})
        save_json(DATA / "company" / f"{isin}.json", detail)
        detail_count += 1
    months = sorted({m["month"] for r in rows
                     for m in (load_json(DATA / "monthly" / f"{r['isin']}.json", []) or [])})
    index_monthly = prices_mod.nifty500_monthly_close(months[-72:]) if months else {}
    payload = {"as_of": session.isoformat() if session else None,
               "generated_on": date.today().isoformat(),
               "universe_count": len(uni_by_isin) or None,
               "coverage_count": sum(1 for r in rows if r["metrics"].get("latest_fy")),
               "coverage_note": ("Sample coverage while backfill runs; universe "
                                 "fills in chunk by chunk." if uni_by_isin and len(rows) < len(uni_by_isin)
                                 else "Full universe coverage."),
               "nifty500_monthly": index_monthly,
               "companies": rows}
    save_json(DATA / "screener.json", payload)
    print(f"site data: {len(rows)} companies, as_of {payload['as_of']}, "
          f"universe {payload['universe_count']}")
    return payload

def cmd_daily(_):
    build_site_data()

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
    p.set_defaults(fn=cmd_backfill)
    p = sub.add_parser("prices"); p.add_argument("--from", dest="from_date", required=True)
    p.add_argument("--to", dest="to_date", required=True); p.add_argument("--isins", default="")
    p.set_defaults(fn=cmd_prices)
    sub.add_parser("daily").set_defaults(fn=cmd_daily)
    sub.add_parser("build-data").set_defaults(fn=cmd_build_data)
    p = sub.add_parser("sample"); p.add_argument("--extra-file", default="")
    p.set_defaults(fn=cmd_sample)
    args = ap.parse_args()
    args.fn(args)
