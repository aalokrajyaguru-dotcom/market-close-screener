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
print("sanitize ok")
