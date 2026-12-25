# Known data gaps (v1)

- **FY22 balance sheets** are absent from legacy XBRL, so 5y ROCE averages
  4 years and FY22/FY23 FCFE may use the proceeds−repayments fallback
  (flagged per year in fundamentals JSON). Fix: one results/annual-report
  PDF comparative per company (targeted backfill, later phase).
- **RHP pre-IPO years** for the 2022–23 IPO cohort: RHP link search is
  implemented (SEBI), financial extraction from RHP PDFs is not yet; those
  companies show 3y columns and NM 5y columns until extraction lands.
  Reported figures win on overlap by design.
- **BSE-only annual XBRL attachments**: depends on filing carrying an
  XML attachment; announcements without parseable XBRL are recorded in
  the company `notes`, never guessed. BSE-only shares come from
  paid-up capital ÷ face value (partly-paid/DVR pitfalls possible).
- **BSE-only listing dates** are not in bulk sources; the 3y rule is
  enforced from NSE dates and, for BSE-only, from first bhavcopy
  appearance once price backfill reaches them.
- **Price adjustment**: monthly bars are unadjusted in v1;
  `prices.corporate_action_factors` parses split/bonus factors for the
  adjustment phase. Demergers have no clean factor.
- **Graph history depth**: v1 monthly bars only reached Jan 2024
  (36 months) for every company, whatever its listing age. The daily
  job now extends history backwards ~126 trading days per run towards
  2010 via the legacy bhavcopy archives (NSE cmDDMMMYYYYbhav with ISIN;
  BSE EQDDMMYY without ISIN, mapped by scrip code from the universe —
  a company whose BSE code changed over the years will miss its oldest
  BSE-only bars). The chart head always states the months actually
  covered. Valuation steps and the median multiple recompute over
  whatever history exists, so both deepen as backfill proceeds; PAT
  history itself only goes back ~6 financial years, so the valuation
  line starts later than the price bars for old listings.
- **Exclusions**: 97 needs-review financials (mostly obscure BSE-only
  securities/capital/holdings names) remain in, flagged; RBI NBFC
  register XLSX is bot-walled, so register matching needs one manual
  browser download.
- **Access fragility**: NSE/BSE Akamai behaviour varies by runner IP;
  retries + caching + chunked resumable backfill are the mitigation.

- Consolidated first (2026-12-21, amended 2026-12-25): if any consolidated annual filing exists, standalone years are dropped at fetch and at build and never top up a thin consolidated series; standalone is used only as a whole flagged series when no consolidated filing exists at all. BSE PDF route requires the announcement subject to name the basis explicitly (silence is not guessed, PDFs may contain both statements), so BSE-only standalone recovery will be partial. Standalone PAT/CFO/FCFE/ROCE exclude subsidiaries, so flagged rows are not like-for-like with consolidated rows — the flag is the disclosure. PAT is continuing-operations ex-exceptional; discontinued-ops profit (demerger gains, e.g. Raymond FY25) is excluded. CFO is total operating cash flow as filed (discontinued CFO subtracted only when separately tagged — often not), so CFO/FCFE can include discontinued cash flows in demerger years; disclosed. Pre-v2 cached PAT is blanked until refetched (fundamentals_version=2, stale records refetch first in backfill).

- Regulatory deferral (2026-12-21): PAT excludes net movement in regulatory deferral account balances (Ind AS 114, after related deferred tax as tagged), Aalok's decision after Reliance Infrastructure topped the list at 0.67x on deferral gains. fundamentals_version=3; targeted invalidation blanks/refetches only suspect pre-v3 years (PAT >2x |EBIT| and >Rs100cr) rather than all PAT. Companies presenting regulatory income inside expenses above PBT with a zero movement line (some interim filings) would not be adjusted — annual filings checked present the movement after tax.
