"""Universe construction from official sources:
NSE equity master + BSE scrip master (ListofScripData, works from Actions
with honest UA; bhavcopy union fallback) - Nifty 500 - BSE 500 - SME -
listed <3y - banks/NBFCs/insurance (data/exclusions.csv, curated).
Dual-listed deduped by ISIN, NSE price preferred."""
import csv, io, json
from datetime import date, timedelta
from common import get, get_json, DATA, load_json

BSE_MAIN_GROUPS = {"A", "B", "T", "X", "XT", "Z", "P"}
BSE_SME_GROUPS = {"M", "MT", "MS", "TS"}

def _csv_rows(body):
    rows = csv.DictReader(io.StringIO(body.decode("utf-8", "replace")))
    return [{(k or "").strip(): (v.strip() if isinstance(v, str) else v)
             for k, v in r.items()} for r in rows]

def nse_master():
    body, st = get("https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv",
                   cache_key="universe/EQUITY_L.csv")
    out = {}
    if st != 200:
        return out
    for r in _csv_rows(body):
        isin = (r.get("ISIN NUMBER") or "").strip()
        if isin.startswith("INE") and (r.get("SERIES") or "").strip() in ("EQ", "BE", "BZ"):
            out[isin] = {"isin": isin, "name": (r.get("NAME OF COMPANY") or "").title(),
                         "nse_symbol": (r.get("SYMBOL") or "").strip(),
                         "listing_date": (r.get("DATE OF LISTING") or "").strip(),
                         "face_value": r.get("FACE VALUE")}
    return out

def nifty500_isins():
    body, st = get("https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
                   cache_key="universe/ind_nifty500list.csv")
    if st != 200:
        return set()
    return {(r.get("ISIN Code") or "").strip() for r in _csv_rows(body)}

def bse500_scrip_codes():
    data, st = get_json("https://www.bseindices.com/AsiaIndexAPI/api/Codewise_Indices/w",
                        params={"code": 17}, cache_key="universe/bse500.json")
    codes = set()
    rows = data if isinstance(data, list) else (data or {}).get("Table", [])
    for r in rows or []:
        code = str(r.get("SCRIP_CODE") or r.get("ScripCode") or r.get("scrip_code") or r.get("Code") or "").strip()
        if code:
            codes.add(code)
    return codes

def bse_master():
    """ListofScripData via honest UA (200 from Actions round 1/2; 403 with
    browser UA). Falls back to {} locally; caller then uses bhavcopy."""
    body, st = get("https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w",
                   params={"segment": "Equity", "status": "Active"},
                   referer="https://www.bseindia.com/",
                   cache_key="universe/bse_listofscrip.json")
    out = {}
    if st != 200:
        return out
    try:
        rows = json.loads(body)
    except Exception:
        return out
    for r in rows:
        isin = (r.get("ISIN_NUMBER") or "").strip()
        group = (r.get("GROUP") or "").strip()
        if isin.startswith("INE") and group in BSE_MAIN_GROUPS:
            out[isin] = {"isin": isin, "name": (r.get("Scrip_Name") or "").title(),
                         "bse_code": str(r.get("SCRIP_CD") or "").strip(),
                         "bse_symbol": (r.get("scrip_id") or "").strip(),
                         "bse_group": group, "industry": r.get("INDUSTRY"),
                         "face_value": r.get("FACE_VALUE")}
    return out

def load_exclusions():
    """Curated reviewable list; exclude-* classifications are removed,
    needs-review stays in but flagged until Aalok reviews."""
    path = DATA / "exclusions.csv"
    excluded, flagged = {}, {}
    if path.exists():
        for r in csv.DictReader(open(path)):
            cls = (r.get("classification") or "").strip()
            if cls.startswith("exclude"):
                excluded[r["isin"]] = cls
            elif cls == "needs-review":
                flagged[r["isin"]] = cls
    return excluded, flagged

def build_universe(as_of=None, min_years=3):
    as_of = as_of or date.today()
    cutoff = as_of - timedelta(days=int(min_years * 365.25))
    nse, bse = nse_master(), bse_master()
    n500, b500codes = nifty500_isins(), bse500_scrip_codes()
    # Fail loudly rather than publish a wrong universe: Akamai blocks
    # vary by runner, so a missing master means retry next run.
    if len(nse) < 2000 or len(bse) < 3000 or len(n500) < 450 or len(b500codes) < 450:
        raise RuntimeError(f"incomplete universe sources: nse={len(nse)} bse={len(bse)} "
                           f"nifty500={len(n500)} bse500={len(b500codes)}")
    excluded, flagged = load_exclusions()
    companies, stats = [], {"nse_master": len(nse), "bse_master": len(bse),
                            "nifty500": len(n500), "bse500_codes": len(b500codes)}
    for isin in sorted(set(nse) | set(bse)):
        c = dict(bse.get(isin, {}))
        c.update({k: v for k, v in nse.get(isin, {}).items() if v})
        c["listed_on"] = ("NSE+BSE" if isin in nse and isin in bse else
                          "NSE" if isin in nse else "BSE-only")
        if isin in n500 or c.get("bse_code") in b500codes:
            stats["index_excluded"] = stats.get("index_excluded", 0) + 1
            continue
        # 3y rule: NSE listing date when known; BSE-only listing dates are
        # not in bulk sources, so BSE-only names are kept and flagged
        # until price-history backfill proves first appearance.
        ld = c.get("listing_date")
        if ld and c["listed_on"] != "BSE-only":
            try:
                listed = date.fromisoformat(ld) if "-" in ld[:5] else \
                    __import__("datetime").datetime.strptime(ld, "%d-%b-%Y").date()
                if listed > cutoff and isin not in bse:
                    stats["too_young"] = stats.get("too_young", 0) + 1
                    continue
                c["listing_date_iso"] = listed.isoformat()
            except Exception:
                pass
        if isin in excluded:
            stats["financial_excluded"] = stats.get("financial_excluded", 0) + 1
            continue
        if isin in flagged:
            c["exclusion_review"] = True
        companies.append(c)
    stats["universe"] = len(companies)
    stats["bse_only"] = sum(1 for c in companies if c["listed_on"] == "BSE-only")
    return companies, stats
