# Metric catalog — sources and choices (Q123 draft, 2026-11-30)

File: `src/filing_rag/router/metrics.json` (37 metrics, 5 groups). Status: **draft, waiting for user review.**

## Rule for building it
Definitions come from standard analyst sources (CFA Level I "Financial Analysis Techniques" and
"Working Capital and Liquidity"), not from failed FB-dev questions (Q100: fix causes). One
default definition per metric; the writer says which definition it used.

## Writer principles (always in the writer prompt)
1. If the question gives a formula, use it.
2. Say which definition you used.
3. If no definition is given, use the standard analyst definition and name it.

## Conventions taken from the sources
- Activity and return ratios (income or cash flow item / balance item) use **average** balances:
  turnovers, DIO, DSO, DPO, ROA, operating ROA, ROE, return on total capital, financial leverage.
- Liquidity and solvency ratios use **year-end** balances.
- Quick ratio = cash + short-term marketable investments + receivables (no inventory, no
  prepaid items). Cash ratio = cash + short-term marketable investments (no receivables; one IFT
  page includes receivables — treated as an error, other sources agree).
- Payables turnover uses purchases = COGS + closing inventory − opening inventory.
- Cash conversion cycle = DIO + DSO − DPO.
- Interest coverage uses EBIT.

## Choices that are not CFA text (flag for review)
- `capital_intensity` = total assets / revenue (common analyst term; CFA has its inverse, total
  asset turnover). Came up in an FB-dev question, so check it is wanted.
- `free_cash_flow` = CFO − capex (common analyst form; CFA FCFF/FCFE are different and need more
  inputs).
- `ebitda` = operating income + D&A from the cash flow statement (common analyst form).
- `effective_tax_rate`: use the rate the filing reports when it gives one.
- `gross_margin`: note that it is not meaningful for banks and insurers.
- Valuation ratios (P/E, EV/EBITDA) left out: the filings have no share prices.

## Sources
- CFA Institute, Financial Analysis Techniques (refresher reading 2026): https://www.cfainstitute.org/insights/professional-learning/refresher-readings/2026/financial-analysis-techniques
- CFA Institute, Working Capital and Liquidity (2026): https://www.cfainstitute.org/insights/professional-learning/refresher-readings/2026/working-capital-and-liquidity
- AnalystNotes, CFA liquidity ratios: https://analystnotes.com/notes/cfa-study-notes-liquidity-ratios.html
- IFT, Financial Analysis Techniques: https://ift.world/booklets/fra-financial-analysis-techniques-part3/
- Semantic-layer pattern: https://docs.getdbt.com/blog/semantic-layer-vs-text-to-sql-2026
