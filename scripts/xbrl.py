"""Parse annual-results XBRL (legacy in-bse-fin and integrated in-capmkt
taxonomies share tag local-names). Full-year duration context + balance
sheet instant at FY end. Segment-dimensioned facts are ignored.
Values are rupees as filed."""
import xml.etree.ElementTree as ET
from datetime import date

FLOW_TAGS = {
    "pat": ["ProfitLossForPeriod"],
    "pat_continuing": ["ProfitLossFromContinuingOperations",
                       "ProfitLossForPeriodFromContinuingOperations",
                       "ProfitLossFromContinuingOperationsAfterTax"],
    "pat_discontinued": ["ProfitLossFromDiscontinuedOperationsAfterTax",
                         "ProfitLossFromDiscontinuedOperations",
                         "ProfitLossFromDiscontinuingOperationsAfterTax",
                         "ProfitLossFromDiscontinuingOperations"],
    "cfo_discontinued": ["CashFlowsFromUsedInOperatingActivitiesDiscontinuedOperations",
                         "NetCashFlowsFromUsedInOperatingActivitiesDiscontinuedOperations"],
    "exceptional": ["ExceptionalItemsBeforeTax"],
    # Ind AS 114: net movement in regulatory deferral balances is
    # presented AFTER tax, added to (PBT - tax) to reach continuing
    # PAT (Reliance Infra FY25: PBT Rs2,058cr, movement +Rs6,426cr,
    # continuing PAT Rs8,490cr). It is non-cash future-tariff income,
    # excluded from screener PAT by Aalok's decision 2026-12-21.
    # Tag includes related deferred tax movement => after-tax.
    "regulatory_deferral_movement": [
        "NetMovementInRegulatoryDeferralAccountBalancesRelatedToProfitOrLossAndNetMovementInRelatedDeferredTax",
        "NetMovementInRegulatoryDeferralAccountBalancesRelatedToProfitOrLossAndTheRelatedDeferredTaxMovement",
        "NetMovementInRegulatoryDeferralAccountBalancesRelatedToProfitOrLoss",
        "NetMovementInRegulatoryDeferralAccountBalances",
        "MovementInRegulatoryDeferralAccountBalances",
        "ChangesInRegulatoryDeferralAccountBalances",
        "RegulatoryDeferralAccountBalancesNetMovementRelatedToProfitOrLoss"],
    "pbt_before_exceptional": ["ProfitBeforeExceptionalItemsAndTax"],
    "tax": ["TaxExpense"],
    "finance_costs": ["FinanceCosts"],
    "other_income": ["OtherIncome"],
    "depreciation": ["DepreciationDepletionAndAmortisationExpense"],
    "cfo": ["CashFlowsFromUsedInOperatingActivities"],
    "capex_ppe": ["PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"],
    "capex_intangible": ["PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities"],
    "borrow_proceeds": ["ProceedsFromBorrowingsClassifiedAsFinancingActivities"],
    "borrow_repayments": ["RepaymentsOfBorrowingsClassifiedAsFinancingActivities"],
    "paid_up_capital": ["PaidUpValueOfEquityShareCapital"],
    "face_value": ["FaceValueOfEquityShareCapital"],
}
INSTANT_TAGS = {
    "equity": ["Equity"],
    "debt_noncurrent": ["BorrowingsNoncurrent", "NoncurrentBorrowings"],
    "debt_current": ["BorrowingsCurrent", "CurrentBorrowings"],
    "debt_total_nbfc_format": ["Borrowings"],  # brokers/NBFC-format single tag
    "equity_share_capital": ["EquityShareCapital"],
}

def _local(tag):
    return tag.rsplit("}", 1)[-1]

def parse_annual_xbrl(xml_bytes, fy_end_year=None):
    """Return dict of extracted fields for one annual filing, or None.
    fy_end_year e.g. 2026 for year ended 31 Mar 2026; inferred from the
    longest duration context when omitted (non-March year-ends exist)."""
    try:
        root = ET.fromstring(xml_bytes)
    except Exception:
        return None
    contexts = {}
    for c in root.iter():
        if _local(c.tag) != "context":
            continue
        start = end = instant = None
        dimensioned = False
        for e in c.iter():
            ln = _local(e.tag)
            if ln == "startDate":
                start = (e.text or "").strip()
            elif ln == "endDate":
                end = (e.text or "").strip()
            elif ln == "instant":
                instant = (e.text or "").strip()
            elif ln in ("explicitMember", "typedMember"):
                dimensioned = True
        contexts[c.get("id")] = (start, end, instant, dimensioned, c.get("id") or "")
    facts = {}  # (tag, context tuple) -> float
    by_id = {}  # (tag, context id) -> float
    for e in root.iter():
        cref = e.get("contextRef")
        if not cref or e.text is None or not str(e.text).strip():
            continue
        ctx = contexts.get(cref)
        if ctx and ctx[3]:
            continue
        if not ctx and cref not in ("OneD", "FourD", "OneI", "TwoD", "ThreeD"):
            continue  # legacy files reference undefined OneD/FourD/OneI contexts
        try:
            val = float(str(e.text).replace(",", "").strip())
        except ValueError:
            continue
        if ctx:
            facts[(_local(e.tag), ctx[:4])] = val
        by_id[(_local(e.tag), cref)] = val
    # full-year duration: longest span ending in fy_end_year (or latest)
    durations = sorted({(k[1][0], k[1][1]) for k in facts if k[1][0] and k[1][1]},
                       key=lambda se: (se[1], se[0]))
    fy = None
    for s, e in durations:
        try:
            span = (date.fromisoformat(e) - date.fromisoformat(s)).days
        except Exception:
            continue
        if span >= 300 and (fy_end_year is None or e.startswith(str(fy_end_year))):
            fy = (s, e)  # keep latest matching
    legacy_four = any(cid == "FourD" for (_, cid) in by_id)
    if not fy and not legacy_four:
        return None
    if legacy_four and fy_end_year:
        fy = (f"{fy_end_year-1}-04-01", f"{fy_end_year}-03-31")
    elif not fy:
        return None
    fy_end = fy[1]
    out = {"fy_end": fy_end, "fy": int(fy_end[:4])}
    for field, tags in FLOW_TAGS.items():
        for tag in tags:
            v = by_id.get((tag, "FourD")) if legacy_four else None
            if v is None:
                v = facts.get((tag, (fy[0], fy[1], None, False)))
            if v is not None:
                out[field] = v
                break
    for field, tags in INSTANT_TAGS.items():
        for tag in tags:
            v = by_id.get((tag, "OneI")) if legacy_four else None
            if v is None:
                v = facts.get((tag, (None, None, fy_end, False)))
            if v is not None:
                out[field] = v
                break
    if "pat" not in out:
        return None
    out.setdefault("exceptional", 0.0)
    out.setdefault("regulatory_deferral_movement", 0.0)
    # PAT ex-exceptional = CONTINUING operations only. Demerger gains
    # sit in discontinued operations (Raymond FY25: total PAT
    # Rs7,636cr, continuing ~Rs52cr) and must never enter earnings.
    # Exceptional items are in continuing PBT, subtracted pre-tax
    # (disclosed convention; XBRL has no tax-on-exceptional tag).
    if out.get("pat_continuing") is None and out.get("pat_discontinued") is not None:
        out["pat_continuing"] = out["pat"] - out["pat_discontinued"]
    if out.get("pat_discontinued") is None and out.get("pat_continuing") is not None:
        out["pat_discontinued"] = out["pat"] - out["pat_continuing"]
    if out.get("pat_continuing") is None:
        # No discontinued split filed => all profit is continuing.
        out["pat_continuing"] = out["pat"]
        out["pat_discontinued"] = 0.0
    # Subtract regulatory-deferral movement too: it was ADDED after tax
    # to reach pat_continuing, so removing it gives underlying PAT.
    out["pat_ex_exceptional"] = (out["pat_continuing"] - out["exceptional"]
                                 - out["regulatory_deferral_movement"])
    if out.get("cfo") is not None and out.get("cfo_discontinued"):
        out["cfo_total_incl_discontinued"] = out["cfo"]
        out["cfo"] = out["cfo"] - out["cfo_discontinued"]
    if "capex_ppe" in out or "capex_intangible" in out:
        out["capex"] = abs(out.get("capex_ppe", 0.0)) + abs(out.get("capex_intangible", 0.0))
    if "debt_noncurrent" in out or "debt_current" in out:
        out["debt"] = out.get("debt_noncurrent", 0.0) + out.get("debt_current", 0.0)
    elif "debt_total_nbfc_format" in out:
        out["debt"] = out["debt_total_nbfc_format"]
        out["debt_tag"] = "Borrowings (NBFC-format)"
    if out.get("pbt_before_exceptional") is not None and out.get("finance_costs") is not None:
        # EBIT = PBT ex-exceptional + finance costs. Other income is NOT
        # subtracted (core for brokers/other financials; disclosed).
        out["ebit"] = out["pbt_before_exceptional"] + out["finance_costs"]
    if out.get("paid_up_capital") and out.get("face_value"):
        out["shares_from_paid_up"] = out["paid_up_capital"] / out["face_value"]
    return out
