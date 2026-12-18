# Market Close Screener

Static screener of main-board BSE & NSE companies **below** the Nifty 500
and BSE 500 — no SME, minimum 3 years listed, banks/NBFCs/insurance
excluded (AMCs and brokers included), dual-listed companies once with the
NSE price preferred. Updated weekdays ~17:00 IST by GitHub Actions.

**Created by Aalok Rajyaguru.**

## Rankings

Cheapness columns are **market cap ÷ average** PAT (consolidated,
ex-exceptional items), operating cash flow (CFO) and FCFE over 3 and 5
years — earnings/cash flows are averaged first, then compared with
today's market cap (not an average of yearly P/Es). Plus 3y/5y average
ROCE and PAT CAGR. Every column is clickable to re-rank (cheapest first;
ROCE/growth highest first). A zero/negative average shows **NM** and is
unranked in that column only.

Each company opens a Value Line-style graph since listing: monthly
high–low bars on a log grid, 12-month moving average, dotted relative
strength vs Nifty 500, and a valuation line (total PAT ex-exceptional ×
the company's own median market-cap/PAT multiple since listing, per
share), with RHP and last-3-annual-report links below.

Dark mode is the default (toggle in the header, choice remembered).
**Get the App** explains home-screen install (native prompt where
available; iPhone/iPad Safari Share → Add to Home Screen; Android/Desktop
Chrome/Edge menu → Install app).

## Data & honesty notes

- Sources: BSE, NSE and SEBI public filings only. NSE annual XBRL
  (legacy + integrated filing); BSE-only companies via the PyPI `bse`
  package session in Actions (announcements/attachments, equityMetaInfo).
- PAT ex-exceptional subtracts the exceptional item pre-tax.
  FCFE = CFO − capex + net borrowing (balance-sheet debt change; flows
  fallback flagged where the prior balance sheet is missing, e.g. FY22).
  ROCE = EBIT ÷ (equity + debt), leases excluded (no XBRL tag), other
  income not subtracted. Standalone-only filers included and flagged.
- Coverage fills in chunk by chunk: the site banner shows companies with
  data vs universe size. Monthly price history backfills by date range;
  prices are unadjusted in v1 (split/bonus adjustment planned), so old
  graph bars may cliff at corporate actions.
- `data/exclusions.csv` is the curated, reviewable bank/NBFC/insurance
  exclusion list (see `data/exclusions-summary.md`); `needs-review` rows
  stay in, flagged, until reviewed.
- Exchange endpoints intermittently 403 from datacenter IPs; the pipeline
  paces requests, retries with backoff, caches immutable filings, and
  records failures in `data/state.json` instead of fabricating numbers.

## Layout

- `index.html` + `manifest.webmanifest` + `sw.js` — static site (Pages, repo root)
- `data/screener.json`, `data/company/<ISIN>.json` — generated site data
- `data/fundamentals/<ISIN>.json`, `data/monthly/<ISIN>.json` — cached extracts
- `scripts/pipeline.py` — universe / backfill / prices / daily / build-data / validate
- `scripts/validate.py` — automatic daily data recheck, run inside every
  daily/build-data run before publishing: independently recomputes all
  metrics from fundamentals, checks market cap = price x shares and vs
  NSE's official mcap file (which must parse to >0 rows), share-count
  staleness vs split/bonus actions, missing-tag traps (missing debt is
  never zero), universe rules (index constituents, excluded financials,
  SME, duplicate ISINs), price vs bhavcopy, and coverage honesty.
  Hard failures keep the previous `data/screener.json` live and exit
  non-zero; warnings are recorded in `data/validation.json`.
- `docs/daily-update-workflow.yml` — production workflow (copy to
  `.github/workflows/daily-update.yml` to activate; see note in file)
- `SPEC.md` — agreed specification

Not investment advice. Verify official exchange filings before trading.
