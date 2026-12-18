# Bank / NBFC / Insurance Exclusions — v1 (auto-v1, 2026-12-18)

Universe rule: exclude banks, NBFCs, insurance; **include** AMCs, brokers and
other financials. Source universe:
`hidden_files/data-audit/universe/candidate_universe_ge3y_pre_financial_exclusion.csv`
(2,801 rows). Output: `exclusions.csv` in this folder — **all** flagged rows
with a classification (not only exclusions), so every call is reviewable.
Pushed with v1 for review.

## Counts

Flagged for review: **354** = 289 with `fin_name_flag=True` in the candidate
file + **65 added by an independent keyword scan** (finvest/finsec/fincap/
fintech/nivesh/investmart/stockbrokers/creditcare/merchant banking/portfolio
management/custodian fund/… plus known names with no finance keyword).

| Classification | Count |
|---|---:|
| exclude-bank | 13 |
| exclude-nbfc | 186 |
| exclude-insurance | 0 |
| keep-amc | 3 |
| keep-broker | 21 |
| keep-other-financial | 15 |
| keep-nonfinancial (false flag) | 19 |
| needs-review | 97 |
| **Total flagged** | **354** |
| **Total excluded (bank+NBFC+insurance)** | **199** |

Confidence: high 92, medium 168, low 94 (94 of the 97 needs-review rows are
low). Applying only the confident exclusions: 2,801 − 199 = **2,602**
companies before resolving needs-review (audit estimate was ~2,500–2,650;
resolving most needs-review as NBFCs would land near the low end).

Banks (13): CSB, DCB, Dhanlaxmi, Equitas SFB, ESAF SFB, Fino Payments Bank,
Punjab & Sind, Suryoday SFB, Tamilnad Mercantile, Karnataka Bank, South
Indian Bank, Ujjivan SFB, Utkarsh SFB.
Insurance: **none** — no company in the candidate universe has
insurance/assurance in its name (listed insurers are all in Nifty 500/BSE 500,
already removed). IRDAI register was not directly matched (see Method).

## Method

1. Took `fin_name_flag=True` rows, then re-scanned all 2,801 names with a
   wider keyword set. The original flag missed, among others: Paisalo Digital
   (RBI-registered NBFC, no finance keyword), Satin Creditcare (NBFC-MFI),
   DB (International) Stock Brokers, Aditya Birla Money, Swastika Investmart,
   Prudent Corporate Advisory, Indbank Merchant Banking, ~25
   "Investments/Finvest/Finsec/Fincap" companies, and Banka BioLoo (false
   positive on "bank").
2. Banks verified against RBI's scheduled commercial banks list (web search,
   2026-12-18): all 13 appear there (private / SFB / payments bank / public).
3. **RBI NBFC register could not be matched directly**: the register page
   (rbi.org.in/Scripts/BS_NBFCList.aspx, list as on 30 Sep 2026) links to an
   XLSX on rbidocs.rbi.org.in that returned a bot-check page. IRDAI insurer
   lists were likewise only reachable via secondary summaries. So NBFC calls
   are **name + known business, marked unverified** in the `evidence` column —
   register membership was never asserted without a source. A handful of rows
   were spot-verified by web search (Paisalo, Pilani/Kalyani/BF Investment and
   Jindal Poly as CICs, Summit Securities, Palash Securities as CIC,
   Trustedge Capital and KIFS Financial in the RBI list via mirrors,
   CP Capital's fresh RBI licence, Avonmore/AMPL/Vintage as NBFC-classified).
4. Rules applied: housing finance companies = NBFC (exclude); gold-loan and
   microfinance = NBFC (exclude); core investment companies (CICs) = NBFC
   category (exclude); "Finance/Finserv/Finvest/Leasing" in the name =
   exclude-nbfc, medium confidence; obscure "Financial Services" =
   exclude-nbfc, medium (broker/advisory exceptions possible); "Investment
   (Company)" = exclude-nbfc, medium (NBFC-ICC/CIC usually; group-holding
   exception possible).
5. **"Securities / Capital / Capital Markets / Holdings / Ventures" names
   were NOT guessed**: an obscure "X Securities Ltd" is as often an NBFC-ICC
   (Summit, Palash) as a broker (SMC, Steel City), and filing format does not
   separate them (brokers file NBFC-format XBRL, per the data audit). Unless
   the business is known, these are `needs-review`, low confidence. That is
   most of the 97.

## Needs-review (97) — what to do

Resolve against the RBI NBFC register (download the XLSX from a normal
browser) + SEBI broker/merchant-banker registration, matched by name/CIN.
Priority (NSE-listed, so liquid and certainly in v1): Edelweiss Financial
Services, Centrum Capital, Abans Financial Services, Bajaj Nivesh, Crest
Ventures, GeeCee Ventures, HB Stockholdings, Heads UP Ventures, Nagreeka
Capital & Infrastructure, Stel Holdings. The other 87 are mostly BSE-only
"Securities/Capital/Holdings/Ventures" micro-caps (e.g. NDA Securities,
Daulat Securities, Arihants Securities, Global Capital Markets, Quest
Capital Markets, Madala Holdings, Tilak Ventures, CMX Holdings).

Until resolved, the safe v1 default is to **hold needs-review rows out** of
the published universe (or include with a flag) — Aalok's call.

## Judgement calls for Aalok to confirm

1. **Diversified financial groups** — Edelweiss (NBFC/HFC + insurance + AMC
   subsidiaries; listed co is merchant banker/holding co), Centrum (Unity
   SFB + NBFC/microfinance subsidiaries + wealth/broking), Abans Financial
   (NBFC subsidiary + broking/AMC): all `needs-review`. Exclude as
   bank/NBFC-like, or keep as other-financial?
2. **Core investment companies / group holding cos** — treated as NBFCs and
   excluded (Pilani, Kalyani Investment, BF Investment, Jindal Poly
   Investment, Vardhman Holdings; ~25 obscure "Investments" cos at medium
   confidence). Pure group holdings with no RBI licence (Rane Holdings,
   RPSG Ventures) kept as other-financial; Stel Holdings / HB Stockholdings /
   Bajaj Nivesh left needs-review. Confirm CICs are out.
3. **Vertex Securities** kept as broker (business is broking) although some
   industry tags classify it NBFC — confirm no NBFC licence.
4. **Merchant bankers / distributors / PMS / forex** kept as other-financial
   (Keynote, Prime Securities, Almondz, Khandwala, Aryaman, Indbank Merchant
   Banking, Corporate Merchant Bankers, Prudent, Wealth First, Prithvi
   Exchange, Delphi World Money). Confirm merchant bankers stay in.
5. **Obscure "Financial Services"** excluded as NBFC at medium confidence —
   a few may be brokers/advisors wrongly excluded; register check will tell.

## Known false-negative risks (NBFCs/banks/insurers possibly still in the 2,602)

- **No-keyword names**: Paisalo Digital and Satin Creditcare prove these
  exist. Other renamed lenders (former finance cos rebranded as
  "Digital/Technologies/Industries") will not be caught by any name scan.
  Only a full RBI-register match by CIN/name catches them.
- **Truncated BSE names** (30-char cap) can hide the finance keyword
  (e.g. "Polo Queen Industrial and Fint…" was caught only via the flag).
- **Shell/trading names**: small BSE "Trading / Commercial / Mercantile /
  Commodities / Consultants" companies were deliberately not scanned; some
  are NBFC-ICCs in substance. Examples left in: Trio Mercantile & Trading,
  Kalpa Commercial, Vani Commercials, Consecutive Commodities,
  G.K. Consultants.
- **Operating cos with NBFC subsidiaries** (vehicle/equipment makers with
  captive finance arms) stay in by design — the listed entity is not the
  NBFC. Confirm that's intended.
- **Insurance**: zero found by name; an insurer without "insurance" in its
  name is unlikely, but only an IRDAI-register match proves it.
- Register status changes (licence surrenders/cancellations, CIC
  conversions like Pilani's in May 2025) — refresh quarterly per audit §7.

## Next step to firm this up

Download RBI's NBFC/ARC register XLSX (30 Sep 2026) and the cancelled-CoR
list in a normal browser, match all 354 flagged + ideally all 2,801 names
against it, and re-issue as reviewed-v1. That single match resolves most of
the 97 needs-review and the medium-confidence exclusions.
