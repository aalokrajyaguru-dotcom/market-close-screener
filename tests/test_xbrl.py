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
