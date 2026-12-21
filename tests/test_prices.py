import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))
from prices import _normalise_rows, _day_rows
import prices

# UDiFF (2024+) rows pass through with ISIN
udiff = [{"ISIN": "INE001B01026", "HghPric": "10", "LwPric": "8",
          "ClsPric": "9", "TckrSymb": "KRBL", "FinInstrmId": "530813",
          "SctySrs": "EQ"}]
out = _normalise_rows(udiff, "NSE")
assert out[0]["ISIN"] == "INE001B01026" and out[0]["ClsPric"] == "9", out

# NSE legacy cmDDMMMYYYYbhav rows: SYMBOL/SERIES/HIGH/LOW/CLOSE/ISIN
legacy_nse = [{"SYMBOL": "KRBL", "SERIES": "EQ", "OPEN": "8", "HIGH": "10",
               "LOW": "8", "CLOSE": "9", "ISIN": "INE001B01026"},
              {"SYMBOL": "XYZ", "SERIES": "GS", "OPEN": "1", "HIGH": "1",
               "LOW": "1", "CLOSE": "1", "ISIN": "IN0020202020"}]
out = _normalise_rows(legacy_nse, "NSE")
assert len(out) == 1 and out[0]["HghPric"] == "10", out  # GS series dropped

# BSE legacy EQDDMMYY rows: no ISIN, scrip code carried for mapping
legacy_bse = [{"SC_CODE": "530813", "SC_NAME": "KRBL", "SC_GROUP": "B ",
               "SC_TYPE": "Q", "OPEN": "8", "HIGH": "11", "LOW": "7",
               "CLOSE": "9.5"}]
out = _normalise_rows(legacy_bse, "BSE")
assert out[0]["ISIN"] == "" and out[0]["FinInstrmId"] == "530813", out

# _day_rows maps BSE legacy codes to ISIN and prefers NSE on overlap
prices.bse_bhavcopy = lambda d: _normalise_rows(legacy_bse, "BSE")
prices.nse_bhavcopy = lambda d: _normalise_rows(legacy_nse, "NSE")
from datetime import date
day = _day_rows(date(2023, 1, 2), None, {"530813": "INE001B01026"})
assert day == {"INE001B01026": (10.0, 8.0, 9.0)}, day  # NSE wins
prices.nse_bhavcopy = lambda d: []
day = _day_rows(date(2023, 1, 2), None, {"530813": "INE001B01026"})
assert day == {"INE001B01026": (11.0, 7.0, 9.5)}, day  # BSE fills gap
print("prices ok")
