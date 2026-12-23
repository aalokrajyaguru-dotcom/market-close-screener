import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))
from xbrl import parse_annual_xbrl
# minimal legacy-style filing: undefined FourD/OneI contexts, wrong FourD dates
xml = b'''<xbrl xmlns:in="urn:x">
<in:ProfitLossForPeriod contextRef="FourD">1000</in:ProfitLossForPeriod>
<in:ExceptionalItemsBeforeTax contextRef="FourD">200</in:ExceptionalItemsBeforeTax>
<in:CashFlowsFromUsedInOperatingActivities contextRef="FourD">500</in:CashFlowsFromUsedInOperatingActivities>
<in:Equity contextRef="OneI">5000</in:Equity>
</xbrl>'''
out = parse_annual_xbrl(xml, 2026)
assert out["pat_ex_exceptional"] == 800 and out["equity"] == 5000, out
print("xbrl ok")

# Raymond FY25-like: total PAT 7636cr incl. discontinued demerger gain
# 7584cr; continuing PAT only 52cr. PAT ex-exceptional must be 52cr.
xml = b'''<xbrl xmlns:in="urn:x">
<in:ProfitLossForPeriod contextRef="FourD">76360000000</in:ProfitLossForPeriod>
<in:ProfitLossFromContinuingOperations contextRef="FourD">520000000</in:ProfitLossFromContinuingOperations>
<in:ProfitLossFromDiscontinuedOperationsAfterTax contextRef="FourD">75840000000</in:ProfitLossFromDiscontinuedOperationsAfterTax>
<in:ExceptionalItemsBeforeTax contextRef="FourD">0</in:ExceptionalItemsBeforeTax>
<in:CashFlowsFromUsedInOperatingActivities contextRef="FourD">500</in:CashFlowsFromUsedInOperatingActivities>
<in:Equity contextRef="OneI">5000</in:Equity>
</xbrl>'''
out = parse_annual_xbrl(xml, 2025)
assert out["pat_continuing"] == 520000000, out
assert out["pat_ex_exceptional"] == 520000000, out
print("xbrl continuing-ops ok")

# Reliance Infra FY25-like: continuing PAT Rs8,490cr includes
# +Rs6,426cr regulatory deferral movement (added after tax) and
# Rs1,100cr exceptional. Screener PAT must exclude both:
# 8490 - 1100 - 6426 = Rs964cr.
xml = b'''<xbrl xmlns:in="urn:x">
<in:ProfitLossForPeriod contextRef="FourD">91772000000</in:ProfitLossForPeriod>
<in:ProfitLossFromContinuingOperations contextRef="FourD">84901000000</in:ProfitLossFromContinuingOperations>
<in:ExceptionalItemsBeforeTax contextRef="FourD">10997000000</in:ExceptionalItemsBeforeTax>
<in:NetMovementInRegulatoryDeferralAccountBalancesRelatedToProfitOrLossAndNetMovementInRelatedDeferredTax contextRef="FourD">64257500000</in:NetMovementInRegulatoryDeferralAccountBalancesRelatedToProfitOrLossAndNetMovementInRelatedDeferredTax>
<in:CashFlowsFromUsedInOperatingActivities contextRef="FourD">500</in:CashFlowsFromUsedInOperatingActivities>
<in:Equity contextRef="OneI">5000</in:Equity>
</xbrl>'''
out = parse_annual_xbrl(xml, 2025)
assert out["regulatory_deferral_movement"] == 64257500000, out
assert abs(out["pat_ex_exceptional"] - 9646500000) < 1, out
print("xbrl regulatory-deferral ok")
