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
- **Exclusions**: 97 needs-review financials (mostly obscure BSE-only
  securities/capital/holdings names) remain in, flagged; RBI NBFC
  register XLSX is bot-walled, so register matching needs one manual
  browser download.
- **Access fragility**: NSE/BSE Akamai behaviour varies by runner IP;
  retries + caching + chunked resumable backfill are the mitigation.
