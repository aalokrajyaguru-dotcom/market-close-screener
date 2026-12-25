import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))
from pipeline import sanitize_years, FUNDAMENTALS_VERSION

years = {
    2024: {"basis": "Non-Consolidated", "pat_ex_exceptional": 10e7, "pat_continuing": 10e7},
    2025: {"basis": "Consolidated", "pat_ex_exceptional": 7636e7},  # pre-v2 cache
    2026: {"basis": "Consolidated", "pat_ex_exceptional": 52e7, "pat_continuing": 52e7},
}
out = sanitize_years(years, version=1)
assert 2024 not in out, out                      # standalone dropped
assert out[2025]["pat_ex_exceptional"] is None   # untrusted old PAT blanked
assert out[2026]["pat_ex_exceptional"] is None   # version < current
out = sanitize_years(years, version=FUNDAMENTALS_VERSION)
assert out[2026]["pat_ex_exceptional"] == 52e7
assert out[2025]["pat_ex_exceptional"] is None   # no continuing split recorded
# 2026-12-25: standalone-only series kept whole; mixed never
sa = {2024: {"basis": "Non-Consolidated", "pat_ex_exceptional": 10e7, "pat_continuing": 10e7},
      2025: {"basis": "Standalone", "pat_ex_exceptional": 12e7, "pat_continuing": 12e7},
      2026: {"basis": "Standalone", "pat_ex_exceptional": 15e7, "pat_continuing": 15e7}}
out = sanitize_years(sa, version=FUNDAMENTALS_VERSION)
assert sorted(out) == [2024, 2025, 2026] and out[2026]["pat_ex_exceptional"] == 15e7, out
thin_cons = dict(sa); thin_cons[2026] = {"basis": "Consolidated",
    "pat_ex_exceptional": 99e7, "pat_continuing": 99e7}
out = sanitize_years(thin_cons, version=FUNDAMENTALS_VERSION)
assert sorted(out) == [2026], out  # thin consolidated never topped up
print("sanitize ok")
