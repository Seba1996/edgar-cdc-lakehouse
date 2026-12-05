# 04_ai_agent (Phase 4 Stub)

This module is intentionally kept as a design stub while Worlds 1 through 3 are built and verified.

## Design Constraints

- **Gold-only data access**: All tools query Unity Catalog `gold` tables (`dim_companies`, `fct_financial_statements`, `mart_valuation_ratios`) exclusively. The agent never reads raw SEC JSON or `bronze`/`silver` tables.
- **No free-form LLM SQL**: Every tool runs a parameterized query with explicit columns and Pydantic v2 input/output validation. Numerical aggregation, ratio math, Q4 derivation, and restatement resolution live in dbt, not in LLM prompts.
- **Mandatory provenance**: Every numeric response returned by a tool includes `(cik, ticker, fiscal_year, fiscal_period, accession_number, filed_date)` so answers can be traced directly back to an SEC filing.

## Planned Tool Contract (MCP / Pydantic v2)

| Tool | Target Gold Relation | Purpose |
| --- | --- | --- |
| `get_company_profile` | `gold.dim_companies` | Fetch current company metadata (CIK, sector, SIC, fiscal year end) and SCD2 validity window |
| `get_financial_statements` | `gold.fct_financial_statements` | Retrieve normalized income statement, balance sheet, and cash flow metrics for a company and period |
| `get_valuation_ratios` | `gold.mart_valuation_ratios` | Retrieve precomputed FCF, operating margin, ROIC, and debt-to-equity across fiscal years |
| `compare_peers` | `gold.mart_valuation_ratios` | Compare a fixed metric across a bounded list of tickers for a given fiscal year and period |

## Deterministic Evaluation Harness

`evals/questions_template.json` defines the structure for automated regression checks:

1. Each test case binds a natural-language financial question to its expected tool call(s) and a deterministic `reference_sql` query executed live against `gold.*`.
2. Ground-truth numeric values are fetched at eval runtime rather than hardcoded, so test cases remain valid after new filings or restatements land via CDC.
3. Assertions verify tool selection, numerical equality within explicit absolute/relative tolerances (`abs_tol` / `rel_tol`), and presence of filing provenance fields.
