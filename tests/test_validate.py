import copy
import pathlib
import sys
from datetime import date

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))
from prices import parse_mcap_csv
from validate import coverage_of, recompute_metrics, validate

TODAY = date(2026, 12, 18)


def yr(pat, cfo=50e7, capex=10e7, debt=100e7, equity=500e7, ebit=80e7, basis="Consolidated"):
    return {"pat_ex_exceptional": pat, "cfo": cfo, "capex": capex, "debt": debt,
            "equity": equity, "ebit": ebit, "borrow_proceeds": 0,
            "borrow_repayments": 0, "basis": basis, "face_value": 1.0}


YEARS = {2021: yr(50e7), 2022: yr(60e7), 2023: yr(70e7),
         2024: yr(100e7), 2025: yr(150e7), 2026: yr(200e7)}


def make_payload(metrics=None, **row_over):
    row = {"isin": "INE000000001", "name": "Test Co", "symbol": "TEST",
           "bse_code": "500001", "listed_on": "NSE+BSE", "price": 100.0,
           "price_exchange": "NSE", "market_cap_cr": 750.0,
           "shares": 75_000_000.0, "shares_source": "nse_pr_bundle",
           "shares_as_of": "2026-12-17",
           "metrics": metrics if metrics is not None
           else recompute_metrics(YEARS, 750e7),
           "years_available": sorted(YEARS)}
    row.update(row_over)
    return {"as_of": "2026-12-17", "generated_on": "2026-12-18",
            "universe_count": 1, "coverage_count": coverage_of([row]),
            "companies": [row]}


FUND = {"INE000000001": {"isin": "INE000000001", "years":
                         {str(fy): y for fy, y in YEARS.items()}}}
UNI = {"INE000000001": {"isin": "INE000000001", "bse_group": "A"}}
DAILY = {"INE000000001": {"close": 100.0, "exchange": "NSE"}}
MCAP = {"TEST": {"shares": 75_000_000.0, "market_cap": 750e7, "close": 100.0}}
STATS = {"file_found": True, "rows_parsed": 3000}


def run(payload, **kw):
    args = dict(fundamentals=FUND, universe=UNI, daily=DAILY,
                nse_mcap=MCAP, nse_mcap_stats=STATS, today=TODAY)
    args.update(kw)
    return validate(payload, **args)


# 1. Trailing-space mcap header (the 2026-12-18 silent-parse failure)
csv_text = ("Symbol,Issue Size,Close Price/Paid up value(Rs.),Market Cap(Rs.)              \n"
            "TEST,75000000,100,7500000000\n")
parsed = parse_mcap_csv(csv_text)
assert parsed["TEST"]["market_cap"] == 750e7 and parsed["TEST"]["shares"] == 75e6, parsed
assert parse_mcap_csv("Symbol,Issue Size\nTEST,1\n") == {}
print("trailing-space mcap header ok")

# Clean payload passes
report = run(make_payload())
assert report["ok"], report["failures"]
print("clean payload ok")

# 2. Missing-debt ROCE year is skipped, not zero debt (SMC FY24)
years = copy.deepcopy(YEARS)
years[2024]["debt"] = None
m = recompute_metrics(years, 750e7)
assert m["coverage"]["roce3"] == 2, m["coverage"]
# publishing the zero-debt (overstated) ROCE must fail recomputation
bad = copy.deepcopy(m)
bad["roce_3y"] = 0.204
payload = make_payload(metrics=bad)
fund = {"INE000000001": {"isin": "INE000000001",
                         "years": {str(fy): y for fy, y in years.items()}}}
report = run(payload, fundamentals=fund)
assert not report["ok"] and any(f["check"] == "recompute" for f in report["failures"]), report
assert any(w["check"] == "missing_inputs" for w in report["warnings"])
print("missing-debt ROCE skip ok")

# 3. Stale share count after a split (Jojo Dec-2026 pattern)
payload = make_payload(shares_source="bse_shp_or_meta", shares_as_of="2026-10-31",
                       listed_on="BSE-only", symbol=None)
report = run(payload, corporate_actions={"INE000000001": [
    {"ex_date": "2026-12-11", "factor": 5.0, "subject": "Split Rs5 to Rs1"}]})
assert not report["ok"] and any(f["check"] == "share_count_stale"
                                for f in report["failures"]), report
# same split before the share-count source date is fine
payload2 = make_payload(shares_as_of="2026-12-17")
report2 = run(payload2, corporate_actions={"INE000000001": [
    {"ex_date": "2026-12-11", "factor": 5.0, "subject": "Split"}]})
assert report2["ok"], report2["failures"]
print("stale share count ok")

# 4. Coverage counting: rows with all-NM metrics don't count
empty = {"isin": "INE000000002", "name": "Empty Co", "metrics": {}}
nm = {"isin": "INE000000003", "name": "NM Co",
      "metrics": {"latest_fy": 2026, "mcap_pat_3y": None, "roce_3y": None}}
assert coverage_of([make_payload()["companies"][0], empty, nm]) == 1
payload = make_payload()
payload["companies"] += [dict(empty, price=None, shares=None, market_cap_cr=None,
                              symbol=None, bse_code="500002", listed_on="BSE-only")]
payload["coverage_count"] = 2  # the old row-count bug
report = run(payload, universe={**UNI, "INE000000002": {"bse_group": "B"}},
             fundamentals={**FUND, "INE000000002": {"isin": "INE000000002", "years": {}}})
assert not report["ok"] and any(f["check"] == "coverage_count"
                                for f in report["failures"]), report
print("coverage counting ok")

# 5. Recomputation mismatch detection (tampered multiple)
payload = make_payload()
payload["companies"][0]["metrics"] = copy.deepcopy(payload["companies"][0]["metrics"])
payload["companies"][0]["metrics"]["mcap_pat_3y"] = 6.4  # SP Apparels-style wrong rank
report = run(payload)
assert not report["ok"] and any("mcap_pat_3y" in f["message"]
                                for f in report["failures"]), report
print("recomputation mismatch ok")

# 6. Unparsed mcap file blocks publication
report = run(make_payload(), nse_mcap={},
             nse_mcap_stats={"file_found": True, "rows_parsed": 0})
assert not report["ok"] and any(f["check"] == "nse_mcap_parsed"
                                for f in report["failures"]), report
print("unparsed mcap file ok")

# 7. Mcap divergence vs NSE official (>1%) blocks; universe violations block
report = run(make_payload(market_cap_cr=609.7, shares=15_242_500.0))
assert not report["ok"], report["failures"]
report = run(make_payload(), index_isins={"INE000000001"})
assert not report["ok"] and any(f["check"] == "universe_rules"
                                for f in report["failures"]), report
report = run(make_payload(), exclusions={"INE000000001": "exclude-nbfc"})
assert not report["ok"], report["failures"]
print("mcap divergence + universe rules ok")

print("validate ok")

# Consolidated-only + continuing PAT gate
def _payload(years):
    rec = {"isin": "INE000000001", "years": {str(fy): y for fy, y in years.items()}}
    row = {"isin": "INE000000001", "name": "Test Ltd", "symbol": None,
           "price": 100.0, "shares": 1e7, "market_cap_cr": 100.0,
           "metrics": {}}
    return {"as_of": "2026-12-18", "coverage_count": 0, "companies": [row]}, \
           {"INE000000001": rec}

y = {2026: {"basis": "Standalone", "pat_ex_exceptional": 1e8, "cfo": 1e8,
            "capex": 1e7, "debt": 0.0, "equity": 1e9, "ebit": 1e8}}
payload, funds = _payload(y)
rep = validate(payload, funds, today=date(2026, 12, 19))
assert any(f["check"] == "consolidated_only" for f in rep["failures"]), rep
# flagged standalone-only passes the basis gate; mixed fails
payload["companies"][0]["standalone_only"] = True
rep = validate(payload, funds, today=date(2026, 12, 19))
assert not any(f["check"] in ("consolidated_only", "basis_mix")
               for f in rep["failures"]), rep
assert rep["standalone_only_count"] == 1, rep
y2 = dict(y); y2[2025] = dict(y[2026], basis="Consolidated")
payload, funds = _payload(y2)
payload["companies"][0]["standalone_only"] = True
rep = validate(payload, funds, today=date(2026, 12, 19))
assert any(f["check"] == "basis_mix" for f in rep["failures"]), rep

y = {2026: {"basis": "Consolidated", "pat": 7636e7, "pat_continuing": 52e7,
            "pat_discontinued": 7584e7, "exceptional": 0.0,
            "pat_ex_exceptional": 7636e7, "cfo": 1e8, "capex": 1e7,
            "debt": 0.0, "equity": 1e9, "ebit": 189e7}}
payload, funds = _payload(y)
rep = validate(payload, funds, today=date(2026, 12, 19))
assert any(f["check"] == "continuing_pat" for f in rep["failures"]), rep
print("validate consolidated/continuing ok")
