import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))
from fetchers import parse_results_pdf_detailed, _classify_label, _norm_label

def make_pdf(pages):
    """Minimal text-layer PDF: pages = list of [(x, y, text), ...]."""
    objs, contents = [], []
    for lines in pages:
        stream = ""
        for x, y, text in lines:
            esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream += f"BT /F1 10 Tf {x} {y} Td ({esc}) Tj ET\n"
        contents.append(stream.encode())
    n = len(pages)
    # 1 catalog, 2 pages, 3 font, then per page: page obj + content obj
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, stream in enumerate(contents):
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    f"/Contents {5 + 2 * i} 0 R /Resources << /Font << /F1 3 0 R >> >> >>".encode())
        objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n"
                    + stream + b"endstream")
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return out

def statement(basis, pat25, pat24, cfo25, cfo24, unit="Rs. in lakhs"):
    pl = [(40, 760, f"Audited {basis} Financial Results for the Quarter and Year Ended 31st March 2025"),
          (40, 740, f"({unit})"),
          (40, 720, "Particulars 31.03.2025 31.12.2024 31.03.2024 31.03.2025 31.03.2024"),
          (40, 700, f"7 Profit / (Loss) for the period (5-6) 10.00 20.00 5.00 {pat25} {pat24}")]
    cf = [(40, 760, f"{basis} Statement of Cash Flows for the year ended 31st March 2025"),
          (40, 740, f"({unit})"),
          (40, 720, "Particulars 31st March 2025 31st March 2024"),
          (40, 700, f"Net cash flow from / (used in) operating activities {cfo25} {cfo24}")]
    return [pl, cf]

# Consolidated + standalone in one PDF: both bases read from inside
# the document; consolidated series is the one used downstream.
pdf = make_pdf(statement("Standalone", "900.00", "800.00", "500.00", "400.00")
               + statement("Consolidated", "1,000.00", "850.00", "(600.00)", "450.00"))
det = parse_results_pdf_detailed(pdf, 2025)
assert det["bases_present"] == {"Standalone", "Consolidated"}, det["bases_present"]
assert det["years"]["Consolidated"][2025]["pat_ex_exceptional"] == 1000 * 1e5
assert det["years"]["Consolidated"][2025]["cfo"] == -600 * 1e5
assert det["years"]["Standalone"][2024]["pat_ex_exceptional"] == 800 * 1e5
print("bse pdf combined bases ok")

# Standalone only: flagged series, no consolidated invented.
det = parse_results_pdf_detailed(
    make_pdf(statement("Standalone", "900.00", "800.00", "500.00", "400.00")), 2025)
assert det["bases_present"] == {"Standalone"}, det["bases_present"]
assert det["years"]["Standalone"][2025]["basis"] == "Standalone"
print("bse pdf standalone-only ok")

# Basis-silent statements with no basis named anywhere: unparsed,
# never guessed.
silent = [[(40, 760, "Audited Financial Results for the Quarter and Year Ended 31st March 2025"),
           (40, 740, "(Rs. in lakhs)"),
           (40, 720, "Particulars 31.03.2025 31.12.2024 31.03.2024 31.03.2025 31.03.2024"),
           (40, 700, "7 Profit / (Loss) for the period (5-6) 10.00 20.00 5.00 900.00 800.00")],
          [(40, 760, "Statement of Cash Flows for the year ended 31st March 2025"),
           (40, 740, "(Rs. in lakhs)"),
           (40, 720, "Particulars 31st March 2025 31st March 2024"),
           (40, 700, "Net cash from operating activities 500.00 400.00")]]
det = parse_results_pdf_detailed(make_pdf(silent), 2025)
assert det["bases_present"] == set() and not any(det["years"].values()), det
print("bse pdf basis-silent unparsed ok")

# Units: millions (ASM Technologies style) scale correctly.
det = parse_results_pdf_detailed(
    make_pdf(statement("Consolidated", "251.60", "10.00", "(234.91)", "5.00",
                       unit="Rs. in million")), 2025)
assert det["years"]["Consolidated"][2025]["pat_ex_exceptional"] == 251.60 * 1e6
assert det["years"]["Consolidated"][2025]["cfo"] == -234.91 * 1e6
print("bse pdf million unit ok")

# Label widening: variants seen in real BSE filings.
for label, field in [
    ("Net Profit / Loss from continuing operations (5-6)", "pat_continuing"),
    ("IX Profit/(loss) for the period (VII-VIII)", "pat"),
    ("Profit for the year/ period (VII-VIII)", "pat"),
    ("Net cash (used in)/from operating activities", "cfo"),
    ("Cash flow from (used in) operating activities (A)", "cfo"),
    ("Cash Generated from / (utilised in) Operating Activities (A)", "cfo"),
    ("Purchase of property, plant and equipment", "capex"),
    ("Profit / (Loss) before exceptional items and tax", "pbt_before_exceptional"),
    ("Exceptional Items", "exceptional"),
]:
    got = _classify_label(_norm_label(label))
    assert got == field, (label, got, field)
print("bse pdf labels ok")
