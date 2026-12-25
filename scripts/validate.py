"""Automatic daily data recheck — the 2026-12-18 manual audit, automated.

Runs inside the pipeline (build_site_data) on every daily/backfill run,
before anything is published. Hard failures block publication (previous
good screener.json stays live, pipeline exits non-zero); warnings are
recorded in data/validation.json but do not block.

Deliberately independent of scripts/metrics.py: metrics are recomputed
here from the fundamentals JSON with separate code, so a bug in
metrics.py shows up as a mismatch instead of being rubber-stamped.

What this cannot do: verify raw inputs against the original filings
(that was the manual spot-check). It catches arithmetic, consistency,
staleness, universe and coverage errors — the failure modes that
actually bit on 2026-12-18.
"""
import csv
import json
import pathlib
from collections import Counter
from datetime import date, datetime, timezone

METRIC_KEYS = [
    "avg_pat_3y", "avg_pat_5y", "mcap_pat_3y", "mcap_pat_5y",
    "avg_cfo_3y", "avg_cfo_5y", "mcap_cfo_3y", "mcap_cfo_5y",
    "avg_fcfe_3y", "avg_fcfe_5y", "mcap_fcfe_3y", "mcap_fcfe_5y",
    "roce_3y", "roce_5y", "pat_cagr_3y", "pat_cagr_5y",
]
REL_TOL = 0.001          # 0.1% — rounding only (mcap_cr is rounded to 0.1cr)
MCAP_DIVERGENCE = 0.01   # published vs NSE official mcap: >1% is a failure
SME_GROUPS = {"M", "MT", "MS", "TS"}


# ---------- independent metric recomputation ----------

def _fcfe(years):
    out = {}
    for fy in sorted(years):
        y = years[fy]
        if y.get("cfo") is None or y.get("capex") is None:
            continue
        prev = years.get(fy - 1) or {}
        if y.get("debt") is not None and prev.get("debt") is not None:
            nb, method = y["debt"] - prev["debt"], "bs-delta"
        elif y.get("borrow_proceeds") is not None or y.get("borrow_repayments") is not None:
            nb = (y.get("borrow_proceeds") or 0.0) - abs(y.get("borrow_repayments") or 0.0)
            method = "flows-fallback"
        else:
            continue
        out[fy] = (y["cfo"] - y["capex"] + nb, method)
    return out


def _roce(years):
    out = {}
    for fy in sorted(years):
        y = years[fy]
        # Missing debt/equity/ebit tag != zero: the year must be skipped
        # (SMC Global FY24, 2026-12-18 audit).
        if y.get("ebit") is None or y.get("equity") is None or y.get("debt") is None:
            continue
        ce = y["equity"] + y["debt"]
        prev = years.get(fy - 1) or {}
        if prev.get("equity") is not None and prev.get("debt") is not None:
            ce = (ce + prev["equity"] + prev["debt"]) / 2
        if ce > 0:
            out[fy] = y["ebit"] / ce
    return out


def recompute_metrics(years, market_cap):
    """Mirror of the published definitions, written independently."""
    if not years or not market_cap:
        return {}
    latest = max(years)
    fcfe, roce = _fcfe(years), _roce(years)
    series = {
        "pat": {fy: y.get("pat_ex_exceptional") for fy, y in years.items()},
        "cfo": {fy: y.get("cfo") for fy, y in years.items()},
        "fcfe": {fy: v[0] for fy, v in fcfe.items()},
    }
    m = {"latest_fy": latest, "coverage": {}}
    for name, s in series.items():
        for w in (3, 5):
            vals = [s.get(fy) for fy in range(latest - w + 1, latest + 1)]
            present = [v for v in vals if v is not None]
            m["coverage"][f"{name}{w}"] = len(present)
            need = w if name != "fcfe" else w - 1
            avg = sum(present) / len(present) if len(present) >= need else None
            m[f"avg_{name}_{w}y"] = avg
            m[f"mcap_{name}_{w}y"] = market_cap / avg if avg and avg > 0 else None
    for w in (3, 5):
        vals = [roce.get(fy) for fy in range(latest - w + 1, latest + 1)]
        present = [v for v in vals if v is not None]
        m["coverage"][f"roce{w}"] = len(present)
        m[f"roce_{w}y"] = sum(present) / len(present) if len(present) >= w - 1 else None
        base = (years.get(latest - w) or {}).get("pat_ex_exceptional")
        cur = (years.get(latest) or {}).get("pat_ex_exceptional")
        m[f"pat_cagr_{w}y"] = ((cur / base) ** (1 / w) - 1
                               if base and cur and base > 0 and cur > 0 else None)
    m["fcfe_methods"] = {str(fy): v[1] for fy, v in fcfe.items()}
    return m


def _close(a, b, tol=REL_TOL):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= tol * max(abs(a), abs(b), 1e-9)


def coverage_of(rows):
    """Companies with at least one non-NM published metric."""
    return sum(1 for r in rows
               if any((r.get("metrics") or {}).get(k) is not None for k in METRIC_KEYS))


# ---------- main validation ----------

def validate(payload, fundamentals, universe=None, exclusions=None,
             daily=None, nse_mcap=None, nse_mcap_stats=None,
             index_isins=None, index_bse_codes=None,
             corporate_actions=None, today=None):
    """Validate a candidate screener payload before publication.

    payload: screener.json dict. fundamentals: {isin: record}.
    universe: {isin: company}. exclusions: {isin: classification}.
    daily: {isin: {close, exchange}} latest bhavcopy. nse_mcap:
    {symbol: {shares, market_cap, close}} official PR bundle.
    corporate_actions: {isin: [{ex_date, factor, subject}]}.
    Returns report dict; report["ok"] False means do not publish.
    """
    failures, warnings, checks = [], [], []

    def fail(check, msg, isin=None):
        entry = {"check": check, "message": msg}
        if isin:
            entry["isin"] = isin
        failures.append(entry)

    def warn(check, msg):
        warnings.append({"check": check, "message": msg})

    rows = payload.get("companies") or []
    today = today or date.today()
    as_of = payload.get("as_of")

    # 1. NSE mcap file actually parsed (the 2026-12-18 silent failure)
    checks.append("nse_mcap_parsed")
    if nse_mcap_stats is not None:
        if not nse_mcap_stats.get("file_found"):
            fail("nse_mcap_parsed",
                 "NSE PR-bundle mcap file not found/downloaded; market caps "
                 "would fall back to stale paid-up share counts")
        elif nse_mcap_stats.get("rows_parsed", 0) == 0:
            fail("nse_mcap_parsed",
                 "NSE PR-bundle mcap file downloaded but 0 rows parsed "
                 "(header format change?); refusing to publish fallback mcaps")
    nse_rows = [r for r in rows if r.get("symbol")]
    if nse_mcap is not None and nse_rows and not nse_mcap:
        fail("nse_mcap_parsed", "NSE official mcap dict is empty while "
                                f"{len(nse_rows)} NSE-listed rows are published")

    # 2. Duplicate ISINs (dual-listed must appear once)
    checks.append("duplicate_isin")
    for isin, n in Counter(r.get("isin") for r in rows).items():
        if n > 1:
            fail("duplicate_isin", f"{isin} appears {n} times")

    # 3. Price freshness
    checks.append("price_freshness")
    if as_of:
        try:
            age = (today - date.fromisoformat(as_of)).days
            if age > 10:
                fail("price_freshness", f"as_of {as_of} is {age} days old")
            elif age > 4:
                warn("price_freshness", f"as_of {as_of} is {age} days old "
                                        "(long holiday or stale bhavcopy?)")
        except ValueError:
            fail("price_freshness", f"unparseable as_of {as_of!r}")
    else:
        fail("price_freshness", "payload has no as_of date")

    # 4. Coverage honesty
    checks.append("coverage_count")
    actual_coverage = coverage_of(rows)
    if payload.get("coverage_count") != actual_coverage:
        fail("coverage_count",
             f"coverage_count={payload.get('coverage_count')} but "
             f"{actual_coverage} companies have a non-NM metric "
             f"({len(rows)} rows published)")

    universe = universe or {}
    exclusions = exclusions or {}
    daily = daily or {}
    nse_mcap = nse_mcap or {}
    corporate_actions = corporate_actions or {}
    index_isins = index_isins or set()
    index_bse_codes = index_bse_codes or set()

    _base_fail = fail
    for r in rows:
        isin, name = r.get("isin"), r.get("name") or r.get("isin")
        def fail(check, msg, _isin=isin):  # noqa: F811
            _base_fail(check, msg, isin=_isin)
        rec = fundamentals.get(isin) or {}
        years = {int(fy): y for fy, y in (rec.get("years") or {}).items()}
        price, shares = r.get("price"), r.get("shares")
        mcap_cr = r.get("market_cap_cr")
        mcap = mcap_cr * 1e7 if mcap_cr else None

        # 5. Universe rules
        checks.append("universe_rules") if "universe_rules" not in checks else None
        if isin in index_isins:
            fail("universe_rules", f"{name} ({isin}) is a Nifty 500 constituent")
        if r.get("bse_code") and str(r["bse_code"]) in index_bse_codes:
            fail("universe_rules", f"{name} ({isin}) is a BSE 500 constituent")
        cls = exclusions.get(isin)
        if cls and cls.startswith("exclude"):
            fail("universe_rules", f"{name} ({isin}) is excluded ({cls}) but published")
        uni = universe.get(isin)
        if universe and uni is None:
            fail("universe_rules", f"{name} ({isin}) is not in the universe")
        elif uni and (uni.get("bse_group") or "") in SME_GROUPS:
            fail("universe_rules", f"{name} ({isin}) is SME group {uni['bse_group']}")

        # 6. Price matches latest bhavcopy
        if daily and isin in daily and price is not None:
            if not _close(price, daily[isin]["close"], tol=0.0001):
                fail("price_bhavcopy",
                     f"{name}: published price {price} != bhavcopy close "
                     f"{daily[isin]['close']} ({daily[isin].get('exchange')})")
        elif daily and price is not None and isin not in daily:
            warn("price_bhavcopy", f"{name}: price {price} has no bhavcopy row "
                                   "for the session (not traded / suspended?)")

        # 7. Market cap consistency: mcap = price x shares
        if price and shares and mcap:
            implied = price * shares
            # mcap_cr is rounded to 0.1cr; allow that rounding for
            # small caps (0.05cr on a Rs10cr mcap is already 0.5%).
            if not _close(implied, mcap, tol=max(0.002, 0.06 / mcap_cr)):
                fail("mcap_consistency",
                     f"{name}: price x shares = Rs{implied/1e7:,.1f}cr but "
                     f"published mcap Rs{mcap_cr:,.1f}cr")
        elif years and not mcap:
            warn("mcap_consistency", f"{name}: fundamentals present but no "
                                     "market cap (metrics will be blank)")

        # 8. Published mcap vs NSE official mcap
        sym = r.get("symbol")
        if sym and sym in nse_mcap and mcap:
            official = nse_mcap[sym]["market_cap"]
            if official and abs(mcap - official) / official > MCAP_DIVERGENCE:
                fail("mcap_vs_nse_official",
                     f"{name}: published mcap Rs{mcap_cr:,.1f}cr diverges "
                     f"{abs(mcap-official)/official:.1%} from NSE official "
                     f"Rs{official/1e7:,.1f}cr (stale share count?)")
            if shares and nse_mcap[sym].get("shares") and \
                    not _close(shares, nse_mcap[sym]["shares"], tol=MCAP_DIVERGENCE):
                fail("mcap_vs_nse_official",
                     f"{name}: published shares {shares:,.0f} vs NSE official "
                     f"{nse_mcap[sym]['shares']:,.0f}")

        # 9. Share-count staleness vs corporate actions / SHP age
        shares_as_of = r.get("shares_as_of")
        for ca in corporate_actions.get(isin, []):
            ex = (ca.get("ex_date") or "")[:10]
            factor = ca.get("factor")
            if factor and factor != 1 and shares_as_of and ex and ex > shares_as_of:
                fail("share_count_stale",
                     f"{name}: split/bonus factor {factor:g} ex-date {ex} "
                     f"postdates share-count source {shares_as_of} "
                     f"({ca.get('subject','')[:80]}) — mcap likely wrong")
        if r.get("listed_on") == "BSE-only" and shares_as_of:
            try:
                age = (date.fromisoformat(as_of) - date.fromisoformat(shares_as_of)).days \
                    if as_of else None
            except ValueError:
                age = None
            if age is not None and age > 100:
                warn("share_count_stale",
                     f"{name}: BSE-only share count source is {age} days old "
                     f"({shares_as_of}); a split/bonus since then would be missed")

        # 10. Missing-input traps + units sanity + basis mix
        bases = set()
        for fy in sorted(years):
            y = years[fy]
            if y.get("basis"):
                b = y["basis"].lower()
                # "Non-Consolidated" and "Standalone" are the same basis
                bases.add("standalone" if b.startswith(("standalone", "non-consol"))
                          else "consolidated" if b.startswith("consol") else b)
            if y.get("equity") is not None and y.get("debt") is None:
                warn("missing_inputs",
                     f"{name} FY{fy}: equity present but debt tag missing — "
                     "ROCE year must be skipped, not treated as zero debt")
            if y.get("face_value") in (0, 0.0):
                warn("missing_inputs",
                     f"{name} FY{fy}: face value 0 in filing; share count "
                     "must come from another year/source")
            if y.get("paid_up_capital") and y.get("face_value") and \
                    y.get("shares_from_paid_up"):
                implied = y["paid_up_capital"] / y["face_value"]
                if not _close(implied, y["shares_from_paid_up"], tol=0.01):
                    warn("missing_inputs",
                         f"{name} FY{fy}: shares_from_paid_up "
                         f"{y['shares_from_paid_up']:,.0f} != paid-up/face "
                         f"{implied:,.0f}")
            prev = years.get(fy - 1) or {}
            for field in ("pat_ex_exceptional", "cfo", "equity", "debt"):
                a, b = prev.get(field), y.get(field)
                if a and b and abs(a) > 1e7 and abs(b / a) > 50:
                    warn("units_sanity",
                         f"{name} FY{fy}: {field} jumped {b/a:.0f}x YoY "
                         f"({a/1e7:,.1f}cr -> {b/1e7:,.1f}cr) — unit error?")
        # 2026-12-25: standalone allowed ONLY as a whole flagged
        # series (no consolidated filing exists); mixed always fails,
        # unflagged standalone fails, flag/basis mismatch fails.
        flagged = bool(r.get("standalone_only") or rec.get("standalone_only"))
        if len(bases) > 1:
            fail("basis_mix", f"{name}: mixed filing bases {sorted(bases)} "
                              "inside one series — never mixed")
        elif bases == {"standalone"} and not flagged:
            fail("consolidated_only",
                 f"{name}: standalone series published without "
                 "standalone_only flag")
        elif flagged and bases and bases != {"standalone"}:
            fail("consolidated_only",
                 f"{name}: flagged standalone_only but series basis "
                 f"is {sorted(bases)}")
        for fy in sorted(years):
            y = years[fy]
            cont, pat_ex = y.get("pat_continuing"), y.get("pat_ex_exceptional")
            if cont is not None and pat_ex is not None:
                expected = cont - (y.get("exceptional") or 0.0) - (y.get("regulatory_deferral_movement") or 0.0)
                if not _close(pat_ex, expected, tol=0.01):
                    fail("continuing_pat",
                         f"{name} FY{fy}: pat_ex_exceptional "
                         f"Rs{pat_ex/1e7:,.1f}cr != continuing PAT "
                         f"Rs{cont/1e7:,.1f}cr - exceptional "
                         f"(discontinued gain included?)")
            ebit = y.get("ebit")
            if pat_ex and ebit and pat_ex > 3 * abs(ebit) and pat_ex > 5e8:
                warn("pat_ebit_sanity",
                     f"{name} FY{fy}: PAT ex-exceptional Rs{pat_ex/1e7:,.0f}cr "
                     f"is >3x EBIT Rs{ebit/1e7:,.0f}cr — discontinued/"
                     "regulatory-deferral/other-income pollution?")

        # 11. Independent recomputation of every published metric
        published = r.get("metrics") or {}
        if years and mcap:
            expected = recompute_metrics(years, price * shares if price and shares else mcap)
            if published.get("latest_fy") != expected.get("latest_fy"):
                fail("recompute", f"{name}: latest_fy {published.get('latest_fy')} "
                                  f"!= {expected.get('latest_fy')}")
            for k in METRIC_KEYS:
                if not _close(published.get(k), expected.get(k)):
                    fail("recompute",
                         f"{name}: {k} published {published.get(k)} != "
                         f"recomputed {expected.get(k)}")
            if (published.get("coverage") or {}) != (expected.get("coverage") or {}):
                fail("recompute",
                     f"{name}: coverage {published.get('coverage')} != "
                     f"recomputed {expected.get('coverage')}")
            if (published.get("fcfe_methods") or {}) != (expected.get("fcfe_methods") or {}):
                fail("recompute",
                     f"{name}: fcfe_methods {published.get('fcfe_methods')} != "
                     f"recomputed {expected.get('fcfe_methods')}")
        elif published:
            fail("recompute", f"{name}: metrics published but no fundamentals/mcap "
                              "to recompute from")
        if not years:
            warn("no_fundamentals", f"{name}: no fundamentals yet (all NM)")

    for extra in ("price_bhavcopy", "mcap_consistency", "mcap_vs_nse_official",
                  "share_count_stale", "missing_inputs", "units_sanity",
                  "basis_mix", "consolidated_only", "continuing_pat",
                  "pat_ebit_sanity", "recompute", "no_fundamentals"):
        if extra not in checks:
            checks.append(extra)

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of": as_of,
        "ok": not failures,
        "rows": len(rows),
        "coverage_count": actual_coverage,
        "standalone_only_count": sum(1 for r in rows
                                     if r.get("standalone_only")),
        "checks_run": checks,
        "failure_count": len(failures),
        "warning_count": len(warnings),
        "failures": failures,
        "warnings": warnings,
    }


# ---------- loaders for pipeline / CLI ----------

def load_context(data_dir):
    """Load fundamentals/universe/exclusions/index lists from data dir."""
    data = pathlib.Path(data_dir)
    fundamentals = {}
    for p in sorted((data / "fundamentals").glob("*.json")):
        try:
            rec = json.loads(p.read_text())
            fundamentals[rec["isin"]] = rec
        except Exception:
            continue
    universe = {}
    uni_path = data / "universe.json"
    if uni_path.exists():
        uni = json.loads(uni_path.read_text())
        universe = {c["isin"]: c for c in uni.get("companies", [])}
    exclusions = {}
    excl_path = data / "exclusions.csv"
    if excl_path.exists():
        for r in csv.DictReader(open(excl_path)):
            exclusions[r["isin"]] = (r.get("classification") or "").strip()
    index_isins, index_bse_codes = set(), set()
    n500 = data / "cache" / "universe" / "ind_nifty500list.csv"
    if n500.exists():
        for r in csv.DictReader(open(n500)):
            isin = (r.get("ISIN Code") or "").strip()
            if isin:
                index_isins.add(isin)
    b500 = data / "cache" / "universe" / "bse500.json"
    if b500.exists():
        try:
            raw = json.loads(b500.read_text())
            rows = raw if isinstance(raw, list) else raw.get("Table", [])
            for r in rows or []:
                code = str(r.get("SCRIP_CODE") or r.get("ScripCode") or
                           r.get("scrip_code") or r.get("Code") or "").strip()
                if code:
                    index_bse_codes.add(code)
        except Exception:
            pass
    corporate_actions = {}
    ca_dir = data / "cache" / "ca"
    if ca_dir.exists():
        import re
        for p in ca_dir.glob("*.json"):
            try:
                rows = json.loads(p.read_text())
            except Exception:
                continue
            for r in rows or []:
                subject = r.get("subject") or ""
                factor = None
                m = re.search(r"[Bb]onus\s+(\d+)\s*:\s*(\d+)", subject)
                if m:
                    factor = (int(m.group(1)) + int(m.group(2))) / int(m.group(2))
                m = re.search(r"[Ss]plit.*?(\d+(?:\.\d+)?)\s*(?:to|->|-)\s*(\d+(?:\.\d+)?)",
                              subject)
                if m and float(m.group(2)):
                    factor = float(m.group(1)) / float(m.group(2))
                ex = r.get("exDate") or ""
                try:
                    ex_iso = datetime.strptime(ex, "%d-%b-%Y").date().isoformat()
                except Exception:
                    ex_iso = ex[:10]
                corporate_actions.setdefault(p.stem, []).append(
                    {"ex_date": ex_iso, "factor": factor, "subject": subject})
    return {"fundamentals": fundamentals, "universe": universe,
            "exclusions": exclusions, "index_isins": index_isins,
            "index_bse_codes": index_bse_codes,
            "corporate_actions_by_symbol": corporate_actions}


def print_report(report):
    status = "PASS" if report["ok"] else "FAIL"
    print(f"validation {status}: {report['rows']} rows, coverage "
          f"{report['coverage_count']}, {report['failure_count']} failures, "
          f"{report['warning_count']} warnings")
    for f in report["failures"]:
        print(f"  FAIL [{f['check']}] {f['message']}")
    for w in report["warnings"][:40]:
        print(f"  warn [{w['check']}] {w['message']}")
    if report["warning_count"] > 40:
        print(f"  ... and {report['warning_count'] - 40} more warnings "
              "(see data/validation.json)")
