import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))
from metrics import compute_metrics

def yr(pat, cfo=50e7, capex=10e7, debt=100e7, equity=500e7, ebit=80e7):
    return {"pat_ex_exceptional": pat, "cfo": cfo, "capex": capex, "debt": debt,
            "equity": equity, "ebit": ebit, "borrow_proceeds": 0, "borrow_repayments": 0}

# Aalok's example: PAT 100/150/200 cr, mcap 750 cr -> 5.0x (average first)
years = {2021: yr(50e7), 2022: yr(60e7), 2023: yr(70e7),
         2024: yr(100e7), 2025: yr(150e7), 2026: yr(200e7)}
m = compute_metrics(years, 750e7)
assert abs(m["mcap_pat_3y"] - 5.0) < 1e-9, m
assert m["mcap_pat_5y"] is not None and m["roce_3y"] is not None
# negative average PAT -> NM in that column only
years2 = dict(years); years2[2026] = yr(-900e7)
m2 = compute_metrics(years2, 750e7)
assert m2["mcap_pat_3y"] is None and m2["mcap_cfo_3y"] is not None
print("metrics ok", {k: m[k] for k in ("mcap_pat_3y", "mcap_pat_5y", "roce_3y", "pat_cagr_3y")})

# Valuation line steps when a new annual PAT is reported (not flat)
from metrics import valuation_line
monthly = [{"month": f"{y}-{m:02d}", "close": 100.0}
           for y in (2024, 2025, 2026) for m in range(1, 13)]
vyears = {2023: yr(100e7), 2024: yr(120e7), 2025: yr(150e7), 2026: yr(200e7)}
median, line = valuation_line(monthly, vyears, 10e7)
vals = [p["value"] for p in line]
assert median and len(set(round(v, 6) for v in vals)) == 4, (median, vals)
assert [p["pat_fy"] for p in line[::12]] == [2023, 2024, 2025], line[::12]
# step up each May (FY PAT known end-May), flat within the year
by_month = {p["month"]: p["value"] for p in line}
assert by_month["2024-04"] == by_month["2024-01"] < by_month["2024-05"]
print("valuation_line ok", round(median, 2))

# Monthly market-cap series: close x current shares, in ₹ crore
from metrics import market_cap_monthly
mc = market_cap_monthly([{"month": "2026-02", "close": 200.0},
                         {"month": "2026-01", "close": 100.0},
                         {"month": "2026-03", "close": 0}], 10e7)
assert mc == [{"month": "2026-01", "market_cap_cr": 1000.0},
              {"month": "2026-02", "market_cap_cr": 2000.0}], mc
assert market_cap_monthly([], 10e7) == [] and market_cap_monthly(monthly, None) == []
print("market_cap_monthly ok")
