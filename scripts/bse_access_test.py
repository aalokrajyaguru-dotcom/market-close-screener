#!/usr/bin/env python3
"""Probe BSE/NSE/SEBI endpoints from wherever this runs (GitHub Actions)."""
import json, time, urllib.request, urllib.error
from datetime import datetime, timezone

UA = "MarketCloseScreener-AccessTest/0.1 (personal research)"
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
TESTS = [
    ("BSE scrip master (ListofScripData)",
     "https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w?segment=Equity&status=Active",
     "https://www.bseindia.com/"),
    ("BSE announcements/results (AnnSubCategoryGetData, ASM Technologies 526433)",
     "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w?pageno=1&strCat=Result&strPrevDate=20260401&strScrip=526433&strSearch=P&strToDate=20260731&strType=C&subcategory=-1",
     "https://www.bseindia.com/corporates/ann.html"),
    ("BSE scrip header (getScripHeaderData, 526433)",
     "https://api.bseindia.com/BseIndiaAPI/api/getScripHeaderData/w?Debtflag=&scripcode=526433&seriesid=",
     "https://www.bseindia.com/stock-share-price/equity/scripcode/526433/"),
    ("BSE bhavcopy 17 Dec 2026 (known-good control)",
     "https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_20261217_F_0000.CSV",
     None),
    ("NSE equity master (control)",
     "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv",
     None),
    ("NSE annual reports API, SENCO (control)",
     "https://www.nseindia.com/api/annual-reports?index=equities&symbol=SENCO",
     "https://www.nseindia.com/"),
    ("SEBI public issues page (control)",
     "https://www.sebi.gov.in/filings/public-issues.html",
     None),
    ("BSE announcements, browser UA",
     "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w?pageno=1&strCat=Result&strPrevDate=20260401&strScrip=526433&strSearch=P&strToDate=20260731&strType=C&subcategory=-1",
     "https://www.bseindia.com/corporates/ann.html", BROWSER_UA),
    ("NSE equity master, browser UA",
     "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv",
     "https://www.nseindia.com/", BROWSER_UA),
    ("NSE annual reports API SENCO, browser UA",
     "https://www.nseindia.com/api/annual-reports?index=equities&symbol=SENCO",
     "https://www.nseindia.com/", BROWSER_UA),
    ("NSE bhavcopy 17 Dec 2026 (archives)",
     "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_20261217_F_0000.csv.zip",
     None),
    ("NSE bhavcopy 17 Dec 2026, browser UA",
     "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_20261217_F_0000.csv.zip",
     "https://www.nseindia.com/", BROWSER_UA),
    ("NSE PR bundle mcap 17 Dec 2026",
     "https://nsearchives.nseindia.in/archives/equities/bhavcopy/pr/PR171226.zip",
     None),
    ("BSE scrip master, browser UA (control)",
     "https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w?segment=Equity&status=Active",
     "https://www.bseindia.com/", BROWSER_UA),
]
results = []
for name, url, referer, *ua in TESTS:
    headers = {"User-Agent": ua[0] if ua else UA, "Accept": "*/*", "Accept-Language": "en-IN,en;q=0.9"}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read(200000)
            results.append({
                "test": name, "url": url, "status": resp.status,
                "bytes_read": len(body),
                "content_type": resp.headers.get("Content-Type"),
                "seconds": round(time.time() - started, 2),
                "preview": body[:300].decode("utf-8", "replace").replace("\n", " "),
            })
    except urllib.error.HTTPError as e:
        body = e.read(5000)
        results.append({
            "test": name, "url": url, "status": e.code,
            "bytes_read": len(body),
            "content_type": e.headers.get("Content-Type") if e.headers else None,
            "seconds": round(time.time() - started, 2),
            "preview": body[:300].decode("utf-8", "replace").replace("\n", " "),
        })
    except Exception as e:
        results.append({
            "test": name, "url": url, "status": None,
            "error": f"{type(e).__name__}: {e}",
            "seconds": round(time.time() - started, 2),
        })
    time.sleep(2)

# --- Round 3: the `bse` package route used by corpaction-pulse ---
import subprocess, sys
try:
    r = subprocess.run([sys.executable, "-m", "pip", "install", "--target", "/tmp/pylibs", "bse"],
                       capture_output=True, text=True, timeout=180)
    sys.path.insert(0, "/tmp/pylibs")
    if r.returncode != 0:
        raise RuntimeError("pip failed: " + (r.stderr or r.stdout)[-400:])
    from bse import BSE
    from datetime import datetime as _dt
    with BSE(download_folder="./") as bse:
        for name, fn in [
            ("bse pkg announcements ASMTEC Result 2026", lambda: bse.announcements(
                page_no=1, from_date=_dt(2026,1,1), to_date=_dt(2026,12,18),
                scripcode="526433", category="Result")),
            ("bse pkg announcements market-wide page 1", lambda: bse.announcements(page_no=1)),
            ("bse pkg resultsSnapshot ASMTEC", lambda: bse.resultsSnapshot("526433")),
            ("bse pkg equityMetaInfo ASMTEC", lambda: bse.equityMetaInfo("526433")),
        ]:
            started = time.time()
            try:
                res = fn()
                table = res.get("Table") if isinstance(res, dict) else None
                preview = json.dumps(res)[:300] if res is not None else ""
                results.append({"test": name, "url": "via bse package", "status": 200,
                                "bytes_read": len(json.dumps(res)) if res is not None else 0,
                                "content_type": f"rows={len(table) if table is not None else 'n/a'}",
                                "seconds": round(time.time()-started, 2), "preview": preview})
            except Exception as e:
                results.append({"test": name, "url": "via bse package", "status": None,
                                "error": f"{type(e).__name__}: {e}",
                                "seconds": round(time.time()-started, 2)})
            time.sleep(2)
except Exception as e:
    results.append({"test": "bse package install/import", "url": "pip", "status": None,
                    "error": f"{type(e).__name__}: {e}", "seconds": 0})

stamp = datetime.now(timezone.utc).isoformat()
lines = [f"# BSE access test from GitHub Actions", "",
         f"Run at {stamp} UTC on a GitHub-hosted ubuntu-latest runner.", "",
         "| Test | Status | Bytes read | Seconds |", "|---|---|---|---|"]
for r in results:
    lines.append(f"| {r['test']} | {r.get('status') or r.get('error')} | {r.get('bytes_read','')} | {r['seconds']} |")
lines += ["", "## Previews", ""]
for r in results:
    lines.append(f"### {r['test']}")
    lines.append(f"- URL: {r['url']}")
    lines.append(f"- Status: {r.get('status')}  Content-Type: {r.get('content_type')}")
    if r.get("preview"):
        lines.append(f"- Preview: `{r['preview'][:300]}`")
    if r.get("error"):
        lines.append(f"- Error: {r['error']}")
    lines.append("")
open("bse-access-test-result.md", "w").write("\n".join(lines))
open("bse-access-test-result.json", "w").write(json.dumps(
    {"run_at_utc": stamp, "results": results}, indent=2))
print("\n".join(lines))
