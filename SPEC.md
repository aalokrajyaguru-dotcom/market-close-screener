# Market Close Screener — Spec v1 (for Aalok's approval)

Repo: `aalokrajyaguru-dotcom/market-close-screener` (public). Static site on
GitHub Pages, refreshed by GitHub Actions on weekdays at 4:00 pm IST
(10:30 UTC) after market close. No code to be written until this spec is approved.

## Universe

- Main-board NSE + BSE companies only. No NSE SME, no BSE SME.
- Exclude any company that is a constituent of the Nifty 500 **or** the BSE 500.
  The universe is only the remainder below those indices.
- Companies listed on both exchanges appear once (NSE price preferred).
- Minimum 3 years of listing history.
- Exclude banks, NBFCs and insurance companies entirely. Other financials
  (AMCs, brokers, etc.) stay in.
- Negative averages: company stays in the universe but is removed from
  the ranking of the affected column (shown as NM / unranked there).

## History: using the RHP to reach 5 years

A company listed for 3 years has at least ~2 years of post-listing reported
numbers, and its RHP contains a minimum of 3 years of pre-IPO financials.
Combining RHP years with post-listing reported years gives a minimum of
5 years of financial history, so both 3-year and 5-year averages can be
computed for every company in the universe. Where a reported year and an
RHP year overlap, the reported (audited, post-listing) figure wins.

## Metrics (consolidated first; standalone ONLY when no consolidated filing exists at all, flagged “standalone only”, never mixed and never topping up a thin consolidated series — Aalok 2026-12-25, superseding 2026-12-21 consolidated-only; PAT = continuing operations ex-exceptional, discontinued operations and regulatory-deferral movements excluded entirely)

For each company, using completed financial years:

- **Cheapness vs earnings:** Market cap ÷ average PAT (ex-exceptional items)
  over the last 3 years, and over the last 5 years.
  This is *not* an average of yearly P/Es: earnings are averaged first,
  then compared with today's market cap.
  Example: PAT ₹100 cr, ₹150 cr, ₹200 cr → average ₹150 cr;
  market cap ₹750 cr → 5.0× 3-year average earnings.
- **Cheapness vs operating cash flow:** Market cap ÷ average cash flow from
  operating activities (CFO) over 3 years and over 5 years.
- **Cheapness vs FCFE:** Market cap ÷ average FCFE over 3 years and 5 years,
  where **FCFE = CFO − capex + net borrowing** (debt raised minus debt
  repaid; capex = purchase of property, plant & equipment plus intangible assets).
- **ROCE:** EBIT ÷ capital employed (equity + debt), averaged over 3 years
  and over 5 years.
- **Earnings growth:** PAT (ex-exceptional) CAGR over 3 years and over 5 years.
- No 7-year columns anywhere.

## Main table

Columns: Rank | Company | Price | Market cap |
MCap ÷ 3y avg PAT | MCap ÷ 5y avg PAT |
MCap ÷ 3y avg CFO | MCap ÷ 5y avg CFO |
MCap ÷ 3y avg FCFE | MCap ÷ 5y avg FCFE |
3y avg ROCE | 5y avg ROCE | 3y PAT growth | 5y PAT growth.

- Every metric column is clickable and re-ranks the full list
  (cheapness columns ascending = cheapest first; ROCE/growth descending).
- Default ranking: MCap ÷ 3y avg PAT, cheapest first.
- Search box to jump to a company; company name links to its detail page.

## Exclusions

- Banks, NBFCs and insurance: excluded entirely. AMCs, brokers and other
  financials are included.
- Negative numbers: if a 3-year or 5-year average PAT, CFO or FCFE is zero
  or negative, the company is removed from that column's ranking only
  (shown NM/unranked in that column); it remains in the universe and in
  other columns' rankings. Confirmed by Aalok 2026-12-18.

## Company detail page

- Value Line-style graph **since listing**, modelled on the old Value Line
  Investment Survey page (researched 2026-12-18): monthly high–low price
  ranges as vertical bars on a ratio (logarithmic) grid, a 12-month moving
  average line, a dotted relative-price-strength line, and a valuation
  line in the spirit of Value Line's "cash flow" line (earnings plus
  depreciation, times a stated multiple) — here adapted to Aalok's total
  PAT (ex-exceptional) so it is visible whether price/market-cap growth
  has tracked earnings growth. Valuation line multiple: each company's
  own median multiple since listing (confirmed by Aalok 2026-12-18),
  computed as the median of monthly market cap ÷ latest reported annual
  total PAT (ex-exceptional) over the listed period, excluding months
  where PAT was not yet reported or was negative. The line itself is
  total PAT × that median multiple, expressed per share using shares
  outstanding at the time, so it sits on the same price axis as the
  monthly high-low bars: line above price = cheap vs own history,
  line below price = expensive vs own history.
- Below the graph: link to the company's **RHP** document, and download
  links for the **last 3 annual reports**.

## Data sources (no premium accounts)

- Primary, and only where possible: **BSE, NSE and SEBI** public sources —
  index constituent lists, daily bhavcopy for prices, exchange financial
  filings/results, shareholding/paid-up capital for market cap, SEBI/exchange
  RHP documents, annual reports filed with the exchanges.
- Only where those do not have the data: company websites, then Screener
  (Aalok has a free, non-premium account; access to be given via secure
  sign-in if needed — never a password in chat).
- Prices/market cap refresh daily at 4:00 pm IST. Fundamentals refresh when
  new filings appear; the daily job re-ranks with the latest price against
  the latest available financials.

## Build order (after approval)

1. **Data audit first:** prove the pipeline on a sample of ~20 companies
   across sizes/ages (universe construction, PAT ex-exceptional, CFO, capex,
   borrowings, ROCE inputs, RHP years, annual-report links) and report
   coverage/gaps before scaling to thousands of companies.
2. Full data pipeline + generated static site (main table + one detail page
   per company) pushed to the repo.
3. GitHub Actions daily 4:00 pm IST update + GitHub Pages deployment
   (one manual setting: repo Settings → Pages → Source: GitHub Actions).
4. Verify the live site and the first scheduled run.

## Decisions confirmed by Aalok (2026-12-18)

1. Negatives: remove from the affected column's ranking only.
2. Graph: like the old Value Line figures (see detail page section).
3. Financials: exclude insurance (in addition to banks/NBFCs);
   AMCs, brokers and other financials stay in.

4. Valuation line: each company's own median multiple since listing.

## Addendum 2026-12-18 (Aalok's decisions)

- BSE access: use the route from Aalok's corpaction-pulse site — PyPI `bse`
  package session inside GitHub Actions. Verified 2026-12-18: per-scrip
  Result announcements, market-wide announcements, resultsSnapshot and
  equityMetaInfo (incl. Industry) all return 200 from Actions. BSE-only
  companies are therefore in scope for v1.
- Dark mode is the default theme, with a toggle to light mode; the choice is
  remembered. (House style from corpaction-pulse.)
- "Get the App" install guide like his other websites: native install prompt
  where available, plus iPhone/iPad Safari (Share -> Add to Home Screen) and
  Android/Desktop Chrome/Edge (menu -> Install app) instructions, with a web
  app manifest and icons.
- Daily update run ~17:00 IST on weekdays (same-day bhavcopies publish
  ~16:30-16:40 IST).
