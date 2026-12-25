"""Per-company fundamental fetchers: NSE (legacy + integrated filing XBRL),
BSE (PyPI `bse` package session — the corpaction-pulse route; works in
GitHub Actions), SEBI RHP search. All polite-paced and cached."""
import re
from datetime import datetime
from common import get, get_json, cache_name, pace
from xbrl import parse_annual_xbrl

NSE_REF = "https://www.nseindia.com/companies-listing/corporate-filings-financial-results"

def _fy_from_todate(s):
    # '31-Mar-2024' or '31-MAR-2026'
    m = re.search(r"(20\d\d)$", s or "")
    return int(m.group(1)) if m else None

def _is_consolidated(basis):
    return (basis or "").strip().lower() == "consolidated"

def _is_standalone(basis):
    return (basis or "").strip().lower() in ("standalone", "non-consolidated",
                                             "non consolidated")

def select_filing_basis(rows):
    """Aalok 2026-12-25: consolidated wins whenever ANY consolidated
    annual filing exists; standalone years are used only when no
    consolidated filing exists at all, as a whole flagged series.
    Never mix bases, and never top up a thin consolidated series
    (1-2 years) with standalone years."""
    cons = [r for r in rows if _is_consolidated(r.get("basis"))]
    chosen = cons if cons else [r for r in rows if _is_standalone(r.get("basis"))]
    best = {}
    for r in chosen:
        if not r.get("fy"):
            continue
        cur = best.get(r["fy"])
        if cur is None or (r.get("filing_date") or "") > (cur.get("filing_date") or ""):
            best[r["fy"]] = r
    return best

def nse_annual_filings(symbol):
    """Return {fy: {basis, xbrl_url, filing_date}} on ONE basis:
    consolidated if any consolidated annual filing exists, else
    standalone-only (flagged downstream). See select_filing_basis."""
    rows = []
    legacy, st = get_json("https://www.nseindia.com/api/corporates-financial-results",
                          params={"index": "equities", "symbol": symbol, "period": "Annual"},
                          referer=NSE_REF, cache_key=f"nse/legacy_{symbol}.json")
    for r in (legacy or []):
        fy = _fy_from_todate(r.get("toDate"))
        if fy and r.get("xbrl") and "31-Mar" in (r.get("toDate") or ""):
            rows.append({"fy": fy, "basis": r.get("consolidated"),
                         "xbrl_url": r["xbrl"], "filing_date": r.get("filingDate"),
                         "source": "NSE legacy results"})
    # Integrated filing is only needed when legacy lacks recent years
    # (it carries the newest annual filing first); skip it otherwise
    # to save a request per company during backfill.
    # Keyed on CONSOLIDATED legacy years: a standalone FY26 in legacy
    # must not suppress the integrated check, or a consolidated FY26
    # there would be missed and standalone wrongly used.
    legacy_cons = {r["fy"] for r in rows if r["fy"] and _is_consolidated(r["basis"])}
    pages = (1, 2, 3) if not legacy_cons or max(legacy_cons) < 2026 else ()
    for page in pages:
        data, st = get_json("https://www.nseindia.com/api/integrated-filing-results",
                            params={"index": "equities", "symbol": symbol, "page": page, "size": 50},
                            referer="https://www.nseindia.com/companies-listing/corporate-filings-integrated-filing",
                            cache_key=f"nse/integrated_{symbol}_p{page}.json")
        batch = (data or {}).get("data", [])
        annual = [r for r in batch if (r.get("qe_Date") or "").upper().startswith("31-MAR")
                  and "Financials" in (r.get("type") or "") and r.get("xbrl")]
        for r in annual:
            rows.append({"fy": _fy_from_todate(r["qe_Date"]), "basis": r.get("consolidated"),
                         "xbrl_url": r["xbrl"], "filing_date": r.get("creation_Date"),
                         "source": "NSE integrated filing"})
        if page == 1 and any(r["fy"] and r["fy"] <= 2025
                             and _is_consolidated(r["basis"]) for r in rows):
            break
        if not batch:
            break
    return select_filing_basis(rows)

def nse_annual_reports(symbol, limit=3):
    data, st = get_json("https://www.nseindia.com/api/annual-reports",
                        params={"index": "equities", "symbol": symbol},
                        referer="https://www.nseindia.com/companies-listing/corporate-filings-annual-reports",
                        cache_key=f"nse/annualreports_{symbol}.json")
    rows = (data or {}).get("data", [])
    out = []
    for r in sorted(rows, key=lambda r: r.get("toYr") or "", reverse=True):
        if r.get("fileName"):
            out.append({"fy": r.get("toYr"), "url": r["fileName"]})
        if len(out) >= limit:
            break
    return out

def fetch_nse_company(symbol, fys=range(2021, 2027)):
    filings = nse_annual_filings(symbol)
    years = {}
    for fy in fys:
        f = filings.get(fy)
        if not f:
            continue
        body, st = get(f["xbrl_url"], referer=NSE_REF,
                       cache_key=cache_name("xbrl", f["xbrl_url"]) + ".xml")
        if st != 200:
            continue
        parsed = parse_annual_xbrl(body, fy)
        if parsed:
            parsed.update({"basis": "Consolidated" if _is_consolidated(f["basis"])
                           else "Standalone", "source": f["source"],
                           "xbrl_url": f["xbrl_url"], "filing_date": f["filing_date"]})
            years[fy] = parsed
    return years, nse_annual_reports(symbol)

# ---------------- BSE (own session, full browser headers) ----------------
# Probe 2026-12-18: PyPI `bse` package session 403s from some IPs; a
# requests session with the full browser header set (sec-ch-ua*,
# Sec-Fetch-Mode/Dest) gets 200 locally and the package route gets 200
# in GitHub Actions. Announcement rows carry PDF attachments only (no
# XBRL link); historical BSE-only fundamentals therefore come from
# annual-results PDFs (best-effort parse, validated) until/unless the
# integrated-filing archive endpoint is found. Shares come from the
# shareholding-pattern iXBRL; industry from equityMetaInfo/SHP index.
BSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "*/*", "Accept-Language": "en-US,en;q=0.5",
    "Accept-Encoding": "gzip, deflate, br",
    "Referer": "https://www.bseindia.com/",
    "Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Dest": "empty",
    "sec-ch-ua": '"Chromium";v="131", "Not-A.Brand";v="24"',
    "sec-ch-ua-mobile": "?0", "sec-ch-ua-platform": '"Windows"',
}
import threading as _threading
_bse_local = _threading.local()
def bse_get(url, params=None):
    import requests
    sess = getattr(_bse_local, "session", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update(BSE_HEADERS)
        _bse_local.session = sess
    import time as _time
    r = None
    for attempt in range(3):
        pace(0.7)
        try:
            r = sess.get(url, params=params, timeout=30)
        except requests.RequestException:
            r = None
        if r is not None and r.status_code == 200:
            return r
        if attempt < 2:
            _time.sleep(2 * (attempt + 1))
    if r is None:
        raise RuntimeError("BSE request failed (network)")
    return r

def bse_announcements(scripcode, category, subcategory, year):
    rows = []
    for page in range(1, 6):
        r = bse_get("https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w",
                    params={"pageno": page, "strCat": category, "subcategory": subcategory,
                            "strPrevDate": f"{year}0101",
                            "strToDate": min(f"{year}1231",
                                             __import__("datetime").date.today().strftime("%Y%m%d")),
                            "strSearch": "P", "strScrip": scripcode, "strType": "C"})
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        data = r.json()
        batch = data.get("Table") or []
        rows += batch
        try:
            total = int(data["Table1"][0]["ROWCNT"])
        except Exception:
            total = len(rows)
        if not batch or len(rows) >= total:
            break
    return rows

def bse_shares_and_industry(scripcode):
    """Latest shareholding-pattern iXBRL -> total shares; SHP index also
    carries industry_name. Returns (shares, industry, notes)."""
    notes = []
    r = bse_get("https://api.bseindia.com/BseIndiaAPI/api/Corp_Shareholding_ng/w",
                params={"scripcode": scripcode, "flag": 0, "indtype": ""})
    if r.status_code != 200:
        return None, None, [f"SHP index HTTP {r.status_code}"]
    rows = (r.json() or {}).get("Table") or []
    if not rows:
        return None, None, ["SHP index empty"]
    industry = rows[0].get("industry_name")
    attach = rows[0].get("XBRLAttachment")
    if not attach:
        return None, industry, ["SHP iXBRL attachment missing"]
    r = bse_get("https://www.bseindia.com" + attach)
    if r.status_code != 200:
        return None, industry, [f"SHP iXBRL HTTP {r.status_code}"]
    m = re.search(r"NumberOfShares['\"]\s+contextRef=['\"]ShareholdingPattern_ContextI['\"]"
                  r"[^>]*unitRef=['\"]shares['\"][^>]*>([\d,]+)<", r.text)
    shares = float(m.group(1).replace(",", "")) if m else None
    if not shares:
        notes.append("SHP total shares tag not found")
    return shares, industry, notes

def parse_results_pdf(pdf_bytes, fy):
    """Best-effort extraction from an annual-results PDF. Only returns a
    year dict when PAT and CFO both parse with a detected unit; scanned/
    garbled filings return None and are recorded, never guessed."""
    try:
        from pypdf import PdfReader
        import io as _io
        reader = PdfReader(_io.BytesIO(pdf_bytes))
        text = "\n".join((pg.extract_text() or "") for pg in reader.pages)
    except Exception:
        return None
    unit = None
    for pat, mult in ((r"in\s+crores?", 1e7), (r"in\s+lakhs?", 1e5),
                      (r"in\s+millions?", 1e6), (r"in\s+thousands?", 1e3)):
        if re.search(pat, text, re.I):
            unit = mult
            break
    if not unit:
        return None
    def first_number(label_patterns):
        for lp in label_patterns:
            m = re.search(lp + r"[^\d()\-]{0,40}\(?([\d,]+(?:\.\d+)?)\)?", text, re.I)
            if m:
                return float(m.group(1).replace(",", "")) * unit
        return None
    pat_cont = first_number([r"profit\s+(?:for\s+the\s+)?(?:year|period)\s+from\s+continuing\s+operations",
                             r"profit\s+from\s+continuing\s+operations\s+after\s+tax"])
    pat_disc = first_number([r"profit\s+from\s+discontinued\s+operations\s+after\s+tax",
                             r"profit\s+from\s+discontinuing\s+operations\s+after\s+tax"]) or 0.0
    pat = first_number([r"profit\s+(?:for\s+the\s+)?(?:year|period)\s+after\s+tax",
                        r"profit\s+after\s+tax", r"net\s+profit\s+for\s+the\s+year"])
    if pat_cont is not None:
        pat = pat_cont + pat_disc
    cfo = first_number([r"net\s+cash\s+(?:flow\s+)?(?:from|generated\s+from)\s+operating\s+activities",
                        r"cash\s+flow\s+from\s+operating\s+activities"])
    if pat is None or cfo is None:
        return None
    capex = first_number([r"purchase\s+of\s+property,?\s+plant\s+(?:and|&)\s+equipment"])
    exceptional = first_number([r"exceptional\s+items?"]) or 0.0
    reg_deferral = first_number(
        [r"net\s+movement\s+in\s+regulatory\s+deferral\s+account\s+balances"]) or 0.0
    equity = first_number([r"total\s+equity"])
    continuing = pat_cont if pat_cont is not None else pat - pat_disc
    out = {"fy": fy, "fy_end": f"{fy}-03-31", "pat": pat, "exceptional": exceptional,
           "pat_continuing": continuing, "pat_discontinued": pat_disc,
           "regulatory_deferral_movement": reg_deferral,
           "pat_ex_exceptional": continuing - exceptional - reg_deferral, "cfo": cfo,
           "source": "BSE annual-results PDF (parsed, validated PAT+CFO)"}
    if capex is not None:
        out["capex"] = abs(capex)
    if equity is not None:
        out["equity"] = equity
    return out

def bse_company(scripcode, fys=range(2021, 2027), include_ar=False):
    """Returns (years, meta, annual_report_links, notes). meta may carry
    Industry/shares. Annual PDF links are recorded in notes/meta even
    when parsing fails, so backfill QA can revisit them."""
    notes, meta, years, ar_links = [], {}, {}, []
    try:
        r = bse_get("https://api.bseindia.com/BseIndiaAPI/api/ComHeadernew/w",
                    params={"quotetype": "EQ", "scripcode": scripcode, "seriesid": ""})
        if r.status_code == 200:
            meta = r.json() or {}
            if meta.get("Industry"):
                meta["Industry"] = meta["Industry"]
        else:
            notes.append(f"equityMetaInfo HTTP {r.status_code}")
    except Exception as e:
        notes.append(f"equityMetaInfo failed: {e}")
    try:
        shares, industry, sn = bse_shares_and_industry(scripcode)
        notes += sn
        if shares:
            meta["shares"] = shares
        if industry and not meta.get("Industry"):
            meta["Industry"] = industry
    except Exception as e:
        notes.append(f"SHP failed: {e}")
    # Collect candidates first, parse consolidated subjects first.
    # Explicit standalone subjects are parsed ONLY if no consolidated
    # year parsed at all (2026-12-25 rule; never mixed, never top-up).
    # Subjects naming neither basis stay unparsed: a PDF may contain
    # both statements, so basis must not be guessed from silence.
    candidates = {"Consolidated": [], "Standalone": []}
    for year in range(2021, __import__('datetime').date.today().year + 1):
        try:
            rows = bse_announcements(scripcode, "Result", "-1", year)
        except Exception as e:
            notes.append(f"Result announcements {year}: {e}")
            continue
        for row in rows:
            subject = row.get("NEWSSUB") or row.get("HEADLINE") or ""
            m = re.search(r"year\s+end(?:ed|ing)\s+31(?:st)?\s+(?:mar|march)\s*,?\s*(20\d\d)",
                          subject, re.I)
            if not m:
                continue
            fy = int(m.group(1))
            attach = row.get("ATTACHMENTNAME") or ""
            if fy not in fys or not attach:
                continue
            low = subject.lower()
            basis = ("Consolidated" if "consolidat" in low and "non" not in low.split("consolidat")[0][-4:]
                     else "Standalone" if ("standalone" in low or "non-consolidat" in low
                                           or "non consolidat" in low) else None)
            if basis:
                candidates[basis].append((fy, row, attach))
    for basis in ("Consolidated", "Standalone"):
        if basis == "Standalone" and years:
            break  # consolidated exists: standalone never used
        for fy, row, attach in candidates[basis]:
            if fy in years:
                continue
            url = f"https://www.bseindia.com/xml-data/corpfiling/AttachHis/{attach}"
            try:
                r = bse_get(url)
                if r.status_code == 200 and r.content[:4] == b"%PDF":
                    parsed = parse_results_pdf(r.content, fy)
                    if parsed:
                        parsed.update({"basis": basis,
                                       "xbrl_url": url, "filing_date": row.get("DT_TM")})
                        years[fy] = parsed
                        continue
                notes.append(f"FY{fy} annual PDF unparsed ({url})")
            except Exception as e:
                notes.append(f"FY{fy} annual PDF failed: {e}")
    # Annual-report link search costs one announcement query per year;
    # deferred during backfill (include_ar=False) so fundamentals land
    # first. Links can be filled by a later refresh pass.
    for year in (range(2024, __import__('datetime').date.today().year + 1)
                 if include_ar else ()):
        try:
            rows = bse_announcements(scripcode, "Others", "Reg. 34 (1) Annual Report", year)
        except Exception as e:
            notes.append(f"Annual report announcements {year}: {e}")
            continue
        for row in rows:
            attach = row.get("ATTACHMENTNAME") or ""
            if attach:
                ar_links.append({"fy": str(year),
                                 "url": f"https://www.bseindia.com/xml-data/corpfiling/AttachHis/{attach}"})
    ar_links = sorted({a["url"]: a for a in ar_links}.values(),
                      key=lambda a: a["fy"], reverse=True)[:3]
    return years, meta, ar_links, notes

# ---------------- SEBI RHP ----------------
def sebi_rhp_link(company_name):
    """Search SEBI RHP (smid=11) then final prospectus (smid=12) listings.
    Link-when-found; returns detail-page URL or None. Session cookie +
    Referer required; burst POSTs get HTTP 530, so pace >=3s."""
    from common import session
    list_url = "https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=15&smid=11"
    get(list_url, min_gap=3, cache_key="sebi/rhp_listing.html")
    for smid in ("11", "12"):
        pace(3)
        fields = {"nextValue": "1", "next": "s", "search": company_name, "fromDate": "",
                  "toDate": "", "fromYear": "", "toYear": "", "deptId": "-1", "sid": "3",
                  "ssid": "15", "smid": smid, "ssidhidden": "15", "intmid": "-1",
                  "sText": "Filings", "ssText": "Public Issues",
                  "smText": "Red Herring Documents filed with ROC" if smid == "11"
                            else "Final Offer Documents filed with ROC",
                  "doDirect": "-1"}
        try:
            r = session().post("https://www.sebi.gov.in/sebiweb/ajax/home/getnewslistinfo.jsp",
                               data=fields, timeout=45,
                               headers={"Referer": list_url,
                                        "X-Requested-With": "XMLHttpRequest"})
        except Exception:
            continue
        if r.status_code != 200:
            continue
        # detail links look like /sebiweb/home/HomeAction.do?doListing=yes&...&ssmid=.. 
        # or /filings/public-issues/<slug>.html ; take first plausible filing link
        links = re.findall(r'href="([^"]*(?:public-issues|HomeAction)[^"]*)"', r.text)
        for link in links:
            if "doListing" in link and "smid" in link:
                continue
            return link if link.startswith("http") else "https://www.sebi.gov.in" + link
    return None
