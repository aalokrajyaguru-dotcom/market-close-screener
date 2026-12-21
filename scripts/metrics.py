"""Screener metrics. Earnings are averaged FIRST, then market cap is
divided by the average (Shiller-CAPE style; never an average of P/Es).
Negative/zero average -> None (NM, unranked in that column only)."""
import statistics

def _avg(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None

def fcfe_by_year(years):
    """FCFE = CFO - capex + net borrowing. Net borrowing is the change in
    balance-sheet debt; where the prior-year balance sheet is unavailable
    (FY22 legacy XBRL has none) fall back to proceeds - repayments and
    flag the year. Returns {fy: (value, method)}."""
    out = {}
    for fy in sorted(years):
        y = years[fy]
        if y.get("cfo") is None or y.get("capex") is None:
            continue
        prev = years.get(fy - 1, {})
        if y.get("debt") is not None and prev.get("debt") is not None:
            net_borrowing, method = y["debt"] - prev["debt"], "bs-delta"
        elif y.get("borrow_proceeds") is not None or y.get("borrow_repayments") is not None:
            net_borrowing = (y.get("borrow_proceeds") or 0.0) - abs(y.get("borrow_repayments") or 0.0)
            method = "flows-fallback"
        else:
            continue
        out[fy] = (y["cfo"] - y["capex"] + net_borrowing, method)
    return out

def roce_by_year(years):
    """ROCE = EBIT / capital employed (equity + debt; leases excluded —
    no XBRL lease tag, disclosed on site). Average of opening/closing
    capital employed when prior year exists, else closing."""
    out = {}
    for fy in sorted(years):
        y = years[fy]
        if y.get("ebit") is None or y.get("equity") is None or y.get("debt") is None:
            continue  # missing debt tag != zero debt; skip year (SMC FY24)
        ce = y["equity"] + y["debt"]
        prev = years.get(fy - 1, {})
        if prev.get("equity") is not None and prev.get("debt") is not None:
            ce = (ce + prev["equity"] + prev["debt"]) / 2
        if ce > 0:
            out[fy] = y["ebit"] / ce
    return out

def compute_metrics(years, market_cap, latest_fy=None):
    """years: {fy:int -> field dict}. Returns metric dict with coverage."""
    if not years or not market_cap:
        return {}
    latest_fy = latest_fy or max(years)
    fcfe = fcfe_by_year(years)
    roce = roce_by_year(years)
    m = {"latest_fy": latest_fy, "coverage": {}}
    series = {
        "pat": {fy: y.get("pat_ex_exceptional") for fy, y in years.items()},
        "cfo": {fy: y.get("cfo") for fy, y in years.items()},
        "fcfe": {fy: v[0] for fy, v in fcfe.items()},
    }
    for name, s in series.items():
        for window in (3, 5):
            fys = list(range(latest_fy - window + 1, latest_fy + 1))
            vals = [s.get(fy) for fy in fys]
            n = sum(1 for v in vals if v is not None)
            m["coverage"][f"{name}{window}"] = n
            # require the full window for PAT/CFO; FCFE may miss the
            # earliest year when no prior balance sheet/flows exist
            need = window if name != "fcfe" else window - 1
            avg = _avg(vals) if n >= need else None
            m[f"avg_{name}_{window}y"] = avg
            m[f"mcap_{name}_{window}y"] = (market_cap / avg) if avg and avg > 0 else None
    for window in (3, 5):
        fys = list(range(latest_fy - window + 1, latest_fy + 1))
        vals = [roce.get(fy) for fy in fys]
        n = sum(1 for v in vals if v is not None)
        m["coverage"][f"roce{window}"] = n
        m[f"roce_{window}y"] = _avg(vals) if n >= window - 1 else None
        base = years.get(latest_fy - window, {}).get("pat_ex_exceptional")
        cur = years.get(latest_fy, {}).get("pat_ex_exceptional")
        m[f"pat_cagr_{window}y"] = ((cur / base) ** (1 / window) - 1
                                    if base and cur and base > 0 and cur > 0 else None)
    m["fcfe_methods"] = {str(fy): v[1] for fy, v in fcfe.items()}
    return m

def valuation_line(monthly, years, shares):
    """Value Line-style valuation line. monthly: [{month, close}...].
    Median multiple = median of monthly market cap / latest reported
    annual total PAT ex-exceptional (PAT treated as known 2 months after
    FY end, or on filing_date when recorded; months with PAT<=0 or not
    yet reported excluded). Line per share = PAT * median / shares.
    Returns (median_multiple, [{month, value_per_share}])."""
    if not monthly or not years or not shares:
        return None, []
    def pat_known_at(month):  # month = 'YYYY-MM' -> (fy, pat) or (None, None)
        best_fy, best = None, None
        for fy, y in sorted(years.items()):
            known = y.get("filing_date") or f"{fy}-05-31"
            if known[:7] <= month and y.get("pat_ex_exceptional"):
                best_fy, best = fy, y["pat_ex_exceptional"]
        return best_fy, best
    multiples = []
    for row in monthly:
        _fy, pat = pat_known_at(row["month"])
        if pat and pat > 0 and row.get("close"):
            multiples.append(row["close"] * shares / pat)
    if len(multiples) < 6:
        return None, []
    median = statistics.median(multiples)
    line = []
    for row in monthly:
        fy, pat = pat_known_at(row["month"])
        if pat and pat > 0:
            # pat_fy records which reported year drives each step, so a
            # flat stretch is auditable (same PAT) vs a bug (stale PAT).
            line.append({"month": row["month"], "value": pat * median / shares,
                         "pat_fy": fy})
    return median, line


def market_cap_monthly(monthly, shares):
    """Monthly market cap series (₹ crore) for the growth chart:
    month-end close x CURRENT share count. Historical share-count
    changes (buybacks, dilution, splits/bonus) are not reflected in
    old points — disclosed on the chart. Returns [{month,
    market_cap_cr}] sorted by month; [] without shares/prices."""
    if not monthly or not shares:
        return []
    out = [{"month": row["month"],
            "market_cap_cr": round(row["close"] * shares / 1e7, 1)}
           for row in monthly if row.get("close") and row["close"] > 0]
    return sorted(out, key=lambda p: p["month"])
