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

# ---------------- BSE annual-results PDF parsing ----------------
# 2027-01-02 fix (Aalok approved, sample-first): basis is read from
# INSIDE the PDF (statement headings / combined standalone+consolidated
# column headers), never from the announcement subject line and never
# guessed from silence. A document whose statements state no basis
# stays unparsed. Consolidated wins whenever a consolidated statement
# exists in any filing for the company; standalone is used only when
# no consolidated statement exists at all, as a whole flagged series,
# never mixed and never topping up a thin consolidated series.
#
# Extraction is coordinate-based (pypdf visitor): fragments are
# grouped into visual lines, header date/period fragments map numeric
# columns to (basis, period, fy), and row values are assigned to
# columns by x position. Rotated fragments (landscape scans with
# garbled OCR layers, e.g. ASM Technologies FY25 P&L pages) are
# dropped, so such pages simply do not parse instead of producing
# reversed-glyph numbers. Parse-or-record-unparsed, never guess:
# a year is returned only when PAT and CFO both parse for that basis
# with a detected unit.

_UNIT_PATTERNS = (
    (r"(?:in|rs\.?|₹|inr)\s*(?:in\s+)?crores?\b|₹\s*crores?\b|\(crores?\)", 1e7),
    (r"(?:in|rs\.?|₹|inr)\s*(?:in\s+)?(?:lakhs?|lacs?)\b|₹\s*(?:lakhs?|lacs?)\b|\((?:lakhs?|lacs?)\)", 1e5),
    (r"(?:in|rs\.?|₹|inr)\s*(?:in\s+)?millions?\b|₹\s*millions?\b|\(millions?\)", 1e6),
    (r"(?:in|rs\.?|₹|inr)\s*(?:in\s+)?thousands?\b|₹\s*thousands?\b|\(thousands?\)", 1e3),
    (r"\(in rupees\)|amount in rupees", 1.0),
)

def _detect_unit(text):
    low = (text or "").lower()
    for pat, mult in _UNIT_PATTERNS:
        if re.search(pat, low):
            return mult
    return None

_NUM_TOKEN = re.compile(r"^\(?-?[\d,]+(?:\.\d+)?\)?$")

def _num_value(tok):
    tok = tok.strip().strip("|[]{}").rstrip(",")
    if tok in ("-", "–", "—", "nil", "Nil", "NIL"):
        return 0.0
    if not _NUM_TOKEN.match(tok):
        return None
    neg = tok.startswith("(") and tok.endswith(")")
    try:
        v = float(tok.strip("()").replace(",", ""))
    except ValueError:
        return None
    return -v if neg else v

def _pdf_pages_lines(pdf_bytes):
    """[[(y, [(x, text), ...]), ...], ...] visual lines per page.
    Rotated fragments are dropped (garbled scan OCR)."""
    from pypdf import PdfReader
    import io as _io
    reader = PdfReader(_io.BytesIO(pdf_bytes))
    pages = []
    for page in reader.pages:
        frags = []
        def visitor(text, cm, tm, font, size):
            t = text.strip()
            if not t:
                return
            if abs(tm[1]) > 0.5 or abs(tm[2]) > 0.5:
                return  # rotated text: scan OCR is reversed/garbled
            x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
            y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
            # Split multi-token fragments (whole header rows often
            # arrive as one fragment) with estimated token x.
            char_w = max(2.0, (size or 9) * 0.52)
            pos = 0
            for tok in t.split():
                idx = t.find(tok, pos)
                pos = idx + len(tok)
                frags.append((y, x + idx * char_w, tok))
        try:
            page.extract_text(visitor_text=visitor)
        except Exception:
            frags = []
        lines = []
        for y, x, t in sorted(frags, key=lambda f: (-f[0], f[1])):
            if lines and abs(lines[-1][0] - y) <= 2.5:
                lines[-1][1].append((x, t))
            else:
                lines.append([y, [(x, t)]])
        pages.append([(y, sorted(xs)) for y, xs in lines])
    return pages

def _line_text(line):
    return " ".join(t for _x, t in line[1])

def _norm_label(s):
    s = (s or "").lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()

# Row label patterns on normalised labels. Order matters: specific
# (continuing/discontinued) before generic; exclusions checked first.
_LABEL_RULES = (
    ("pat_continuing", (
        r"profit (?:loss )?from continuing operations(?: after tax)?$",
        r"profit (?:loss )?for the (?:year|period) from continuing operations",
        r"net profit (?:loss )?from continuing operations",
        r"profit (?:loss )?after tax from continuing operations",
    )),
    ("pat_discontinued", (
        r"profit (?:loss )?from discontinu(?:ed|ing) operations(?: after tax)?$",
        r"profit (?:loss )?for the (?:year|period) from discontinu(?:ed|ing) operations",
        r"net profit (?:loss )?from discontinu(?:ed|ing) operations",
    )),
    ("pat_attributable", (
        r"profit (?:loss )?for the (?:year|period) attributable to (?:owners|equity holders|shareholders)",
        r"attributable to owners of the (?:company|parent)$",
    )),
    ("pat", (
        r"profit (?:loss )?for the (?:year|period)(?: year| period)?$",
        r"profit (?:loss )?after tax$",
        r"net profit (?:loss )?(?:after tax|for the (?:year|period))$",
        r"profit (?:loss )?for the (?:year|period) after tax$",
        r"net profit (?:loss )?from ordinary activities after tax$",
    )),
    ("pbt_before_exceptional", (
        r"profit (?:loss )?(?:from ordinary activities )?before exceptional items?(?: and tax)?$",
        r"profit (?:loss )?before exceptional item and tax$",
    )),
    ("exceptional", (
        r"exceptional items?$",
        r"exceptional item (?:income|expense)$",
    )),
    ("regulatory_deferral_movement", (
        r"net movement in regulatory deferral account balances",
    )),
    ("finance_costs", (
        r"finance costs?$",
        r"finance charges?$",
    )),
    ("cfo", (
        r"net cash (?:flow )?(?:from |generated from |generated by )?(?:used in )?operating activities",
        r"net cash inflow (?:outflow )?from operating activities",
        r"cash flow from operating activities$",
        r"net cash from operating activities$",
        r"(?:net )?cash (?:flow )?from used in operating activities$",
        r"net cash used (?:in|ln) from operating activities$",
        r"cash generated from utilised in operating activities$",
        r"cash generated from used in operating activities$",
        r"net cash flow used from operating activities$",
        r"net cash flow from used operating activities$",
    )),
    ("cfo_fallback", (
        r"cash generated from (?:used in )?operations$",
        r"cash generated from operating activities$",
    )),
    ("capex", (
        r"purchase of property plant (?:and )?equipment",
        r"purchase of fixed assets",
        r"capital expenditure$",
        r"purchase of tangible assets",
    )),
    ("equity", (
        r"total equity$",
        r"total shareholders? funds?$",
        r"shareholders? funds? total$",
        r"total equity attributable to owners",
    )),
    ("debt", (
        r"borrowings$",
        r"long term borrowings$",
        r"short term borrowings$",
        r"total borrowings$",
    )),
)
_LABEL_EXCLUDE = re.compile(
    r"before tax|comprehensive|per share|eps|segment|"
    r"cash flows? from operating activities$|operating profit")

def _classify_label(norm):
    if not norm or len(norm) < 4:
        return None
    # Strip enumeration prefixes: "vii profit loss for the period",
    # "3 profit after tax", "a net cash flow ...".
    norm = re.sub(r"^(?:[ivx]{1,4}|\d{1,2}|[a-z])\s+", "", norm)
    norm = re.sub(r"^(?:[ivx]{1,4}|\d{1,2})\s+", "", norm)
    # Formula suffixes: "profit for the period 5 6" from "(5-6)".
    norm = re.sub(r"(\s+(?:\d{1,2}|[ivx]{1,4}))+$", "", norm)
    norm = re.sub(r"\s+[a-z]$", "", norm)  # "(A)" section marker
    # Section headers like "(A) Cash flows from operating activities"
    # carry no values; the cfo rule requires "net cash" or exact
    # "cash flow from operating activities" end, header excluded here.
    if norm in ("cash flows from operating activities",
                "cash flow from operating activities",
                "cash flow from operating activities a"):
        return None
    if any(w in norm for w in ("proceeds", "repayment", "increase decrease",
                               "decrease increase")):
        return None
    if "exceptional" in norm and ("before" in norm or "profit" in norm):
        # "Profit before exceptional items" is PBT, not exceptional.
        return "pbt_before_exceptional" if "before" in norm else None
    for field, pats in _LABEL_RULES:
        for pat in pats:
            if re.search(pat, norm):
                if field in ("pat", "pat_continuing") and "before tax" in norm:
                    return None
                if "comprehensive" in norm or "per share" in norm:
                    return None
                return field
    return None

_DATE_FRAG = re.compile(
    r"(?:31|30)\s*[-./ ]\s*(?:03|mar(?:ch)?|12|dec(?:ember)?|09|sep(?:tember)?|06|jun(?:e)?)"
    r"\s*[-./, ]\s*(20\d\d|\d\d)\b|"
    r"(?:march|mar)\s*31\s*,?\s*(20\d\d)|31st\s+march\s*,?\s*(20\d\d)",
    re.I)

def _date_fy(tok):
    m = _DATE_FRAG.search(tok)
    if not m:
        return None
    yr = next(g for g in m.groups() if g)
    return int(yr) if len(yr) == 4 else 2000 + int(yr)

def _statement_kind(norm):
    if "cash flow" in norm:
        return "cf"
    if "balance sheet" in norm or "statement of assets" in norm:
        return "bs"
    if ("financial results" in norm or "profit and loss" in norm
            or "statement of profit" in norm):
        return "pl"
    return None

def _basis_words(norm):
    """Bases named in text, in order of appearance (combined column
    order depends on it)."""
    found = []
    for m in re.finditer(r"non consolidated|consolidated|standalone", norm):
        b = "Standalone" if m.group(0) in ("standalone", "non consolidated") \
            else "Consolidated"
        if b not in found:
            found.append(b)
    return found

def parse_results_pdf_detailed(pdf_bytes, fy):
    """Parse one annual-results PDF.

    Returns {"bases_present": set, "years": {basis: {fy: year_dict}}}
    where a year_dict is present only when PAT and CFO both parsed
    for that basis/fy (fy and fy-1 columns). bases_present records
    every basis whose statement heading/columns appear in the PDF,
    even if its figures did not parse — consolidated existence, not
    parse success, decides the basis rule downstream.
    """
    result = {"bases_present": set(), "years": {}}
    try:
        pages = _pdf_pages_lines(pdf_bytes)
    except Exception:
        return result
    # Flatten lines with page index.
    flat = []
    for pi, lines in enumerate(pages):
        for line in lines:
            flat.append((pi, line))
    doc_units = set()
    for _pi, line in flat:
        u = _detect_unit(_line_text(line))
        if u:
            doc_units.add(u)
    doc_unit = doc_units.pop() if len(doc_units) == 1 else None

    # Walk sections: a statement heading starts a section; it runs
    # until the next statement heading (or 90 lines, whichever first).
    sections = []
    i = 0
    while i < len(flat):
        pi, line = flat[i]
        text = _line_text(line)
        norm = _norm_label(text)
        kind = _statement_kind(norm)
        bases = _basis_words(norm)
        # Heading must look like a title, not a sentence in notes:
        # short line, or contains "statement"/"results" prominently.
        # Title-like only: auditor-report sentences mentioning
        # "standalone financial results" are not statements.
        sentencey = any(w in norm for w in (
            "we have", "report on", "responsibilities", "in our opinion",
            "prepared", "include", "basis of", "enclose", "attached",
            "disclosures are", "modify our", "inadequate", "includes"))
        title_like = norm.startswith((
            "standalone", "consolidated", "statement", "balance sheet",
            "cash flow", "audited", "unaudited", "financial results",
            "results for")) or "balance sheet as at" in norm or \
            "cash flow statement for" in norm or \
            "statement of profit and loss" in norm or \
            "statement of audited" in norm
        is_heading = bool(kind) and len(text) < 140 and title_like \
            and not sentencey
        if not is_heading:
            i += 1
            continue
        # Basis may sit on the next 1-2 lines (title split across lines)
        # or in a combined column header shortly below.
        look = flat[i:i + 8]
        for _p, l2 in look[1:]:
            n2 = _norm_label(_line_text(l2))
            if _statement_kind(n2) and len(_line_text(l2)) < 140 \
                    and n2.startswith(("standalone", "consolidated",
                                       "statement", "balance sheet",
                                       "cash flow", "audited",
                                       "unaudited", "financial results")):
                break  # next statement: its basis is not ours
            for b in _basis_words(n2):
                if b not in bases:
                    bases.append(b)
        for b in bases:
            result["bases_present"].add(b)
        j = i + 1
        body = []
        while j < len(flat) and j - i <= 110:
            _p, l2 = flat[j]
            n2 = _norm_label(_line_text(l2))
            k2 = _statement_kind(n2)
            if k2 and len(_line_text(l2)) < 140 and n2.startswith((
                    "standalone", "consolidated", "statement",
                    "balance sheet", "cash flow", "audited",
                    "unaudited", "financial results")):
                break
            body.append(flat[j])
            j += 1
        unit = None
        for _p, l2 in flat[max(0, i - 2):i + 6]:
            unit = _detect_unit(_line_text(l2)) or unit
        sections.append({"kind": kind, "bases": bases, "lines": body,
                         "unit": unit or doc_unit, "page": pi,
                         "heading": text})
        i = j if j > i else i + 1

    # Basis-silent statements: assign only when the whole document
    # names exactly one basis (statement headings, combined column
    # headers, or auditor-report references to "standalone/
    # consolidated financial results"). If both bases are named
    # anywhere, a silent statement stays unparsed — never guessed.
    doc_bases = set(result["bases_present"])
    for _pi, line in flat:
        n = _norm_label(_line_text(line))
        if "financial results" in n or "financial statements" in n:
            doc_bases.update(_basis_words(n))
    if len(doc_bases) == 1:
        only = next(iter(doc_bases))
        result["bases_present"].add(only)
        for sec in sections:
            if not sec["bases"]:
                sec["bases"] = [only]
    else:
        # Statements are grouped by basis in a filing (standalone
        # PL/BS/CF, then consolidated PL/BS/CF): a basis-silent
        # statement inherits the nearest preceding titled
        # statement's basis. With no preceding titled statement it
        # stays unparsed.
        prev = None
        kept = []
        for s in sections:
            if s["bases"]:
                if len(s["bases"]) == 1:
                    prev = s["bases"][0]
                kept.append(s)
            elif prev:
                s["bases"] = [prev]
                kept.append(s)
        sections = kept
        result["bases_present"] = doc_bases & result["bases_present"] \
            if result["bases_present"] else set()
        # Bases named only in auditor text still prove existence.
        result["bases_present"].update(doc_bases)

    # Extract field values per (basis, fy) from sections.
    fields = {}  # (basis, fy) -> {field: value}
    # Inline rows beat y-paired rows for the same field, globally:
    # a label-only "Exceptional items" line can pair with the
    # PBT-before-exceptional numbers above it, while the real
    # exceptional row is inline (possibly in a duplicate section).
    work = []
    for sec in sections:
        if not sec["unit"]:
            continue
        cols = _section_columns(sec, fy)
        for label_norm, values, paired in _section_rows(sec):
            work.append((paired, sec, cols, label_norm, values))
    for _paired, sec, cols, label_norm, values in sorted(
            work, key=lambda w: w[0]):
            field = _classify_label(label_norm)
            if not field:
                continue
            # values: [(x, value)] in x order.
            assigned = _assign_columns(values, cols, sec, fy)
            for (basis, col_fy), val in assigned.items():
                slot = fields.setdefault((basis, col_fy), {})
                if field == "debt":
                    slot[field] = slot.get(field, 0.0) + val * sec["unit"]
                elif field not in slot:
                    slot[field] = val * sec["unit"]
    result["fields"] = {f"{b}|{y}": dict(f) for (b, y), f in fields.items()}
    for (basis, col_fy), f in fields.items():
        pat = f.get("pat", f.get("pat_attributable"))
        cfo = f.get("cfo", f.get("cfo_fallback"))
        if pat is None or cfo is None:
            continue
        pbt = f.get("pbt_before_exceptional")
        if (pbt is not None and pat * pbt < 0
                and abs(pat) > 1.5 * abs(pbt) + 100000):
            # OCR sign loss (Aimco "(1,208.57" read as positive):
            # PAT cannot flip sign and exceed PBT by half again
            # through tax alone in these filings; leave unparsed.
            continue
        pat_cont = f.get("pat_continuing")
        pat_disc = f.get("pat_discontinued", 0.0)
        if pat_cont is None or (not f.get("pat_discontinued")
                                and abs(pat_cont - pat)
                                > 0.002 * abs(pat) + 100000):
            # No discontinued split: continuing must equal total.
            # A mismatch means a column was misread; trust total PAT.
            pat_cont = pat - pat_disc
        exceptional = f.get("exceptional", 0.0)
        reg = f.get("regulatory_deferral_movement", 0.0)
        year = {"fy": col_fy, "fy_end": f"{col_fy}-03-31", "pat": pat,
                "exceptional": exceptional, "pat_continuing": pat_cont,
                "pat_discontinued": pat_disc,
                "regulatory_deferral_movement": reg,
                "pat_ex_exceptional": pat_cont - exceptional - reg,
                "cfo": cfo, "basis": basis,
                "source": "BSE annual-results PDF (parsed, validated PAT+CFO)"}
        if f.get("capex") is not None:
            year["capex"] = abs(f["capex"])
        for opt in ("equity", "debt"):
            if f.get(opt) is not None:
                year[opt] = f[opt]
        # OCR decimal-drop guard: debt implausible vs equity+PAT
        # (ASM standalone FY24 "38336" for 383.36) is dropped, not
        # published; ROCE/FCFE then skip that year as missing.
        if (year.get("debt") is not None and year.get("equity")
                and year["debt"] > 15 * (abs(year["equity"]) + abs(pat))):
            del year["debt"]
        if (f.get("pbt_before_exceptional") is not None
                and f.get("finance_costs") is not None
                and abs(f["finance_costs"])
                <= 10 * (abs(f["pbt_before_exceptional"]) + abs(pat))):
            year["ebit"] = f["pbt_before_exceptional"] + f["finance_costs"]
        result["years"].setdefault(basis, {})[col_fy] = year
    return result

def _section_columns(sec, fy):
    """Map numeric columns: list of (x_center, basis, fy, is_year).
    Built from header date fragments + quarter/year period fragments
    + standalone/consolidated column headers in the section head.
    Returns [] when headers cannot be mapped (caller falls back to
    standard column-count layouts)."""
    head = sec["lines"][:14]
    date_cols = []      # (x, fy)
    period_frags = []   # (x, 'year'|'quarter')
    basis_frags = []    # (x, basis)
    for _pi, line in head:
        toks = line[1]
        for k, (x, t) in enumerate(toks):
            yr = _date_fy(t)
            if yr:
                date_cols.append((x, yr))
            pair = (t + " " + (toks[k + 1][1] if k + 1 < len(toks) else "")).lower()
            trio = pair + " " + (toks[k + 2][1].lower() if k + 2 < len(toks) else "")
            if trio.startswith(("half year ended", "nine months ended",
                                "six months ended")):
                period_frags.append((x, "quarter"))
            elif pair.startswith(("year ended", "year ending")):
                period_frags.append((x, "year"))
            elif pair.startswith(("quarter ended", "quarter ending")):
                period_frags.append((x, "quarter"))
            for b in _basis_words(_norm_label(t)):
                basis_frags.append((x, b))
    # Dedupe date columns by x proximity (same column repeated in
    # two header rows).
    date_cols.sort()
    dedup = []
    for x, yr in date_cols:
        if dedup and abs(dedup[-1][0] - x) < 18:
            continue
        dedup.append((x, yr))
    if len(dedup) < 2:
        return []
    cols = []
    for idx, (x, yr) in enumerate(dedup):
        # Period: Reg-33 PL layouts are positional — 5 cols are
        # Q,Q,Q,Y,Y and 4 cols H,H,Y,Y; header fragment x positions
        # in scan OCR layers are too offset to trust. CF/BS columns
        # are all year columns.
        if sec["kind"] == "pl" and len(dedup) == 5:
            is_year = idx >= 3
        elif sec["kind"] == "pl" and len(dedup) == 4:
            is_year = idx >= 2
        elif sec["kind"] in ("cf", "bs"):
            is_year = True
        elif period_frags:
            nearest = min(period_frags, key=lambda p: abs(p[0] - x))
            is_year = nearest[1] == "year"
        else:
            is_year = True
        if len(sec["bases"]) == 1:
            basis = sec["bases"][0]
        elif len(dedup) % 2 == 0:
            # Combined statement: first half of columns is the first
            # named basis, second half the other (Reg-33 format).
            # Header fragment x is a left edge, not a centre, so
            # nearest-header assignment mislabels boundary columns.
            basis = sec["bases"][0] if idx < len(dedup) // 2 else sec["bases"][1]
        elif basis_frags:
            basis = min(basis_frags, key=lambda p: abs(p[0] - x))[1]
        else:
            return []
        cols.append((x, basis, yr, is_year))
    return cols

def _section_rows(sec):
    """[(label_norm, [(x, value), ...]), ...] for a section.
    Handles inline label+numbers rows and the split layout where
    the label column and number columns extract as separate lines
    (ASM cash-flow page): a label-only line pairs with the nearest
    unpaired number-only line a few points above it (baseline
    offset), never by block position alone."""
    parsed = []
    for _pi, line in sec["lines"]:
        label_parts, values = [], []
        for x, t in line[1]:
            v = _num_value(t)
            if v is not None and re.search(r"\d", t):
                values.append((x, v))
            elif t in ("-", "–", "—"):
                values.append((x, 0.0))
            else:
                label_parts.append(t)
        label = _norm_label(" ".join(label_parts))
        if _DATE_FRAG.search(_line_text(line)):
            continue  # header/date line, never a data row
        # Stray OCR tokens ("e871", "b") are not labels.
        if label and not re.search(r"[a-z]{3,}", label):
            label = ""
        parsed.append((line[0], label, values))
    # Merge label continuations: "Profit for the period" (values) +
    # next label-only line "from continuing operations".
    merged = []
    for y, lab, vals in parsed:
        if (lab and not vals and merged and merged[-1][2]
                and lab.split()[0] in ("from", "period", "activities",
                                       "operations", "before", "after")):
            py, plab, pvals = merged[-1]
            merged[-1] = (py, plab + " " + lab, pvals)
        else:
            merged.append((y, lab, vals))
    parsed = merged
    rows = []
    # Merged-line sub-rows: scanned tables sometimes pack several
    # rows into one extracted line ("... Deferred tax ... Profit
    # for the Period 238.79 ..."). Split at known label phrases in
    # the token stream; each segment keeps its following numbers.
    _PHRASE = re.compile(
        r"(profit (?:loss )?for the (?:period|year)|net profit (?:loss )?"
        r"(?:for the (?:period|year)|after tax)|profit (?:loss )?after tax|"
        r"net cash (?:flow )?(?:from|generated from) (?:used in )?"
        r"operating activities)")
    for y, lab, vals in parsed:
        if not lab or len(vals) < 4:
            continue
        for m in _PHRASE.finditer(lab):
            if m.start() == 0:
                continue
            # Numbers after the phrase: approximate by taking the
            # last 5 values when the segment is the final one, else
            # values whose count matches a standard layout tail.
            tail = vals[-5:] if len(vals) >= 5 else vals
            rows.append((m.group(1), tail, False))
    number_lines = [(y, vals) for y, lab, vals in parsed if vals and not lab]
    used = set()
    for y, lab, vals in parsed:
        if lab and vals:
            rows.append((lab, vals, False))
        elif lab and not vals:
            best = None
            for idx, (ny, nvals) in enumerate(number_lines):
                if idx in used:
                    continue
                dy = ny - y
                if -8 <= dy <= 8 and (best is None or abs(dy) < best[0]):
                    best = (abs(dy), idx, nvals)
            if best is not None:
                used.add(best[1])
                rows.append((lab, best[2], True))
    return rows

def _assign_columns(values, cols, sec, fy):
    """Assign row values to (basis, fy) year columns.
    With mapped header columns, assign by nearest x (year columns
    only). Without them, accept only exact standard layouts:
    PL 5 cols (Q,Q,Q,Y,Y) / 2 cols (Y,Y); CF/BS 4 cols combined
    (S fy, S fy-1, C fy, C fy-1) / 2 cols (fy, fy-1)."""
    out = {}
    vals = [v for _x, v in sorted(values)]
    if cols:
        year_cols = [c for c in cols if c[3] and c[2] in (fy, fy - 1)]
        if not year_cols:
            return out
        ordered = [v for _x, v in sorted(values)]
        if len(ordered) == len(cols) + 1:
            ordered = ordered[1:]  # row serial number token
        if len(ordered) == len(cols):
            # Exact count match: column order is reliable even when
            # estimated token x positions drift.
            for (_cx, basis, col_fy, is_year), v in zip(cols, ordered):
                if is_year and col_fy in (fy, fy - 1):
                    out.setdefault((basis, col_fy), v)
            return out
        for x, v in values:
            cx, basis, col_fy, _y = min(cols, key=lambda c: abs(c[0] - x))
            if abs(cx - x) > 45:
                continue
            if (basis, col_fy) in [(b, f) for _x2, b, f, iy in year_cols]:
                out.setdefault((basis, col_fy), v)
        return out
    bases = sec["bases"]
    if len(vals) in (3, 5, 6) and sec["kind"] == "pl":
        pass
    if sec["kind"] == "pl" and len(bases) == 1:
        if len(vals) == 6:
            vals = vals[1:]
        elif len(vals) == 3:
            vals = vals[1:]
        if len(vals) == 5:
            out[(bases[0], fy)] = vals[3]
            out[(bases[0], fy - 1)] = vals[4]
        elif len(vals) == 2:
            out[(bases[0], fy)] = vals[0]
            out[(bases[0], fy - 1)] = vals[1]
    elif sec["kind"] == "pl" and len(bases) == 2:
        if len(vals) == 11:
            vals = vals[1:]
        if len(vals) == 10:
            # Combined PL: first basis Q,Q,Q,Y,Y then second basis.
            out[(bases[0], fy)] = vals[3]
            out[(bases[0], fy - 1)] = vals[4]
            out[(bases[1], fy)] = vals[8]
            out[(bases[1], fy - 1)] = vals[9]
    elif sec["kind"] in ("cf", "bs"):
        if len(bases) == 2 and len(vals) == 4:
            # Combined order is standalone then consolidated in the
            # Reg-33 format; sec["bases"] order follows heading text.
            out[(bases[0], fy)] = vals[0]
            out[(bases[0], fy - 1)] = vals[1]
            out[(bases[1], fy)] = vals[2]
            out[(bases[1], fy - 1)] = vals[3]
        elif len(bases) == 1 and len(vals) == 2:
            out[(bases[0], fy)] = vals[0]
            out[(bases[0], fy - 1)] = vals[1]
    return out

def parse_results_pdf(pdf_bytes, fy):
    """Compat wrapper: chosen-basis year dict for fy, or None.
    Consolidated if a consolidated statement exists, else standalone."""
    det = parse_results_pdf_detailed(pdf_bytes, fy)
    for basis in ("Consolidated", "Standalone"):
        if basis in det["bases_present"]:
            return det["years"].get(basis, {}).get(fy)
    return None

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
    # Basis is read from inside the PDF, never from the
    # announcement subject (2027-01-02 fix): subjects often name
    # neither basis while the PDF contains both statements.
    # Consolidated-first, never mixed, standalone only when no
    # consolidated statement exists in any filing; basis-silent
    # documents stay unparsed (parse_results_pdf_detailed).
    candidates = []
    seen_attach = set()
    for year in range(2021, __import__('datetime').date.today().year + 1):
        try:
            rows = bse_announcements(scripcode, "Result", "-1", year)
        except Exception as e:
            notes.append(f"Result announcements {year}: {e}")
            continue
        for row in rows:
            subject = row.get("NEWSSUB") or row.get("HEADLINE") or ""
            m = re.search(
                r"year\s+end(?:ed|ing)\s+(?:31(?:st)?\s+(?:mar|march)\s*,?\s*|"
                r"(?:mar|march)\s+31(?:st)?\s*,?\s*|31[-./]03[-./])(20\d\d)",
                subject, re.I)
            if not m:
                continue
            fy = int(m.group(1))
            attach = row.get("ATTACHMENTNAME") or ""
            if fy not in fys or not attach or attach in seen_attach:
                continue
            seen_attach.add(attach)
            candidates.append((fy, row, attach))
    # Newest filings first; each gives FY and FY-1 columns.
    candidates.sort(key=lambda c: -c[0])
    bases_present = set()
    by_basis = {"Consolidated": {}, "Standalone": {}}
    direct = {"Consolidated": set(), "Standalone": set()}
    for fy, row, attach in candidates[:14]:
        url = f"https://www.bseindia.com/xml-data/corpfiling/AttachHis/{attach}"
        try:
            r = bse_get(url)
            if r.status_code != 200 or r.content[:4] != b"%PDF":
                notes.append(f"FY{fy} annual PDF HTTP {r.status_code} ({url})")
                continue
            det = parse_results_pdf_detailed(r.content, fy)
        except Exception as e:
            notes.append(f"FY{fy} annual PDF failed: {e}")
            continue
        bases_present.update(det["bases_present"])
        if not det["bases_present"]:
            notes.append(f"FY{fy} annual PDF basis-silent, unparsed ({url})")
        elif not any(det["years"].values()):
            notes.append(f"FY{fy} annual PDF statements present "
                         f"{sorted(det['bases_present'])} but figures "
                         f"unparsed ({url})")
        for basis, yrs in det["years"].items():
            for y, parsed in yrs.items():
                if y in direct[basis] and y != fy:
                    continue  # direct filing year beats prev-year column
                parsed = dict(parsed)
                parsed.update({"basis": basis, "xbrl_url": url,
                               "filing_date": row.get("DT_TM")})
                by_basis[basis][y] = parsed
                if y == fy:
                    direct[basis].add(y)
    if "Consolidated" in bases_present:
        years = by_basis["Consolidated"]
        if not years:
            notes.append("consolidated statements exist but unparsed; "
                         "standalone not used (never mixed)")
    elif "Standalone" in bases_present:
        years = by_basis["Standalone"]
    else:
        notes.append("no annual-results PDF with a named basis found")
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
