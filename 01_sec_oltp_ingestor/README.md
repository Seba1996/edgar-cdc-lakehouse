# 01_sec_oltp_ingestor (World 1 — Operational OLTP)

Ingests real SEC EDGAR XBRL filings (`10-K`, `10-Q`, `10-K/A`, `10-Q/A`) into Neon PostgreSQL under the dedicated `sec_raw` schema, with SIC-based industry awareness, accounting-rule validation, and CDC replay modes (`INSERT` replay and `10-K/A` `UPDATE` restatements) feeding World 2 (`02_cdc_bridge`).

---

## End-to-End Ingestion Walkthrough

```mermaid
flowchart TD
    ENV[".env / CLI flags"] --> CFG["config.py: load_settings()"]
    CFG --> COHORT["industries.py: resolve_cohort_tickers()"]
    COHORT --> CIK["sec_client.py: resolve_ticker_ciks()"]
    CIK -->|"GET company_tickers.json"| SEC1["SEC EDGAR API"]
    CIK --> LOOP["Per Ticker / CIK"]
    LOOP -->|"GET submissions/CIK*.json"| SUB["parse_submissions() + classify_sic()"]
    SUB -->|"CompanyRecord (industry_group, sub_industry)"| TAGS["taxonomy.py: tags_for_industry()"]
    LOOP -->|"GET companyfacts/CIK*.json"| FACTS["extract_filings_and_facts()"]
    TAGS --> FACTS
    FACTS -->|"duration_matches_period() + resolve_fact_fiscal_year()"| VAL["models.py: Pydantic FactRecord / FilingRecord"]
    VAL -->|"--dry-run"| LOG["Log statement_type & tag_scope counts (no DB write)"]
    VAL -->|"Normal sync"| DB["db.py: upsert_company_bundle()"]
    DB -->|"Single transaction + IS DISTINCT FROM guards"| PG[("Neon PostgreSQL: sec_raw.*")]
    PG -->|"REPLICA IDENTITY FULL + edgar_cdc_pub"| CDC["World 2: Debezium WAL Stream"]
```

### Step-by-Step Execution Flow

1. **CLI parsing & settings resolution (`cli.py` → `config.py`)**
   - Loads `.env` from the repository root (`override=False` so shell/Makefile overrides win).
   - Resolves the target ticker list in priority order: `--tickers` → `--industry` → `SEC_TICKERS` → `SEC_INDUSTRY` (default: `medical`).
   - Validates `SEC_USER_AGENT` (must contain a real contact email, or SEC returns HTTP 403), `DB_SCHEMA` (default: `sec_raw`), and Neon connection credentials (`DATABASE_URL` or `NEON_*`).
2. **Ticker → CIK lookup (`sec_client.py:resolve_ticker_ciks`)**
   - Fetches `https://www.sec.gov/files/company_tickers.json` via the rate-limited `SecEdgarClient` (≤ `SEC_RATE_LIMIT_RPS` req/s, well under SEC's 10 req/s ceiling, with exponential backoff on `429`/`5xx`).
   - Maps each ticker symbol (e.g., `JNJ`) to its zero-padded 10-digit SEC CIK (`0000200406`).
3. **Company metadata & SIC industry classification (`sec_client.py:parse_submissions` → `industries.py:classify_sic`)**
   - Fetches `https://data.sec.gov/submissions/CIK{cik}.json`.
   - Extracts `entity_name`, `sic` code, `sicDescription`, and `fiscalYearEnd`.
   - Maps the 4-digit SIC code deterministically to `(industry_group, sub_industry)` (e.g., `2834` → `medical_healthcare / pharma_biotech`, `3845` → `medical_healthcare / medical_devices`, `6324` → `medical_healthcare / managed_healthcare`).
   - Indexes all recent `10-K`, `10-Q`, `10-K/A`, and `10-Q/A` filings by `accession_number`.
4. **Industry-aware XBRL tag selection (`taxonomy.py:tags_for_industry`)**
   - Merges the 44 cross-industry `CORE_TAG_SPECS` with the company's industry-specific tag specs (for example, `medical_healthcare` adds R&D, SG&A, Goodwill, Intangibles, Inventory, Managed Care premiums/claims, and capital-return cash flow tags).
   - Every `TagSpec` carries its `statement_type` (`income_statement`, `balance_sheet`, `cash_flow`), `period_type` (`instant` vs. `duration`), and `tag_scope` (`core` vs. industry name).
5. **Fact filtering, fiscal-year alignment, and deduplication (`sec_client.py:extract_filings_and_facts`)**
   - Fetches `https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json` and scans USD observations for every active tag.
   - **Duration filtering (`duration_matches_period`)**:
     - `balance_sheet` (`instant`): requires `period_start is None`.
     - `income_statement` (`duration`): 345–385 days for `10-K`/`FY`; 75–105 days for standalone `10-Q` quarters (handles 52/53-week calendars).
     - `cash_flow` (`duration`): 345–385 days for `FY`; cumulative YTD bands for `10-Q` (`Q1` 75–105d, `Q2` 155–200d, `Q3` 240–295d), matching SEC reporting conventions.
   - **Comparative fiscal-year alignment (`resolve_fact_fiscal_year`)**: SEC stamps the filing's `fy` onto prior-year comparative rows too. Comparing `period_end` against the filing's `report_date` shifts comparative rows to their true fiscal year (`0`, `-1`, `-2`) and drops prior-FYE balance sheets embedded in `10-Q`s.
   - **Deduplication**: Builds a deterministic `fact_key` (`{cik}|{accn}|us-gaap|{tag}|USD|{start_or_INSTANT}|{end}`), preferring observations that include an SEC `frame` token.
   - **Validation (`models.py:FactRecord`)**: Pydantic verifies that `instant` rows always have `period_start=None` and `duration` rows always have a non-null `period_start`.
6. **Transactional upsert into Neon (`db.py:upsert_company_bundle`)**
   - Unless `--dry-run` is active, writes `companies`, `filings`, and `xbrl_facts` for each company in a single atomic transaction.
   - Every `ON CONFLICT DO UPDATE` uses `IS DISTINCT FROM` guards so re-running the ingestor emits **zero no-op WAL updates** to Debezium unless an actual value changed.

---

## Directory & File Reference

```text
01_sec_oltp_ingestor/
├── README.md                  # This walkthrough and module contract
├── pyproject.toml             # Python 3.11+ project metadata and runtime dependencies
├── uv.lock                    # Locked dependency versions for reproducible uv runs
├── ingest.py                  # Thin CLI entrypoint (keeps `uv run python ingest.py` working)
├── sec_ingestor/
│   ├── __init__.py            # Package exports for programmatic/notebook imports
│   ├── __main__.py            # Enables `python -m sec_ingestor`
│   ├── config.py              # .env loader, Settings validation, Neon URL builder
│   ├── industries.py          # Curated industry cohorts + SEC SIC classifier
│   ├── taxonomy.py            # Core + industry-specific XBRL TagSpecs & duration/FY rules
│   ├── models.py              # Pydantic v2 models enforcing accounting invariants
│   ├── sec_client.py          # Rate-limited SEC HTTP client & JSON parsers
│   ├── db.py                  # Schema-qualified SQL upserts & restatement replay
│   └── cli.py                 # Argument parser, sync loop, dry-run & restatement orchestration
└── sql/
    ├── 01_schema.sql          # Creates `sec_raw` schema, tables, constraints, indexes, publication
    └── 99_cleanup_slot.sql    # Drops idle Debezium replication slot to prevent Neon WAL bloat
└── tests/
    ├── test_industries.py           # Cohort resolution and SEC SIC classification tests
    ├── test_taxonomy_and_models.py  # Tag specs, accounting invariants, duration & FY alignment tests
    └── test_sec_client_and_config.py # Offline SEC extraction & .env/CLI precedence tests
```

### What Each File Means & What We Expect From It

| File | Responsibility | Contract / Expected Behavior |
| --- | --- | --- |
| `ingest.py` | Thin executable wrapper calling `sec_ingestor.cli:main` | Entrypoint for `make sec-sync` and VS Code `.vscode/launch.json` debug profiles; contains no business logic. |
| `sec_ingestor/config.py` | Loads `.env` and validates `Settings` | Fails fast on missing Neon credentials, placeholder `SEC_USER_AGENT`, or unsafe `DB_SCHEMA` identifiers. Does not require DB credentials when `--dry-run` is set. |
| `sec_ingestor/industries.py` | Defines ticker cohorts (`medical`, `mass_consumption`, `technology`, `industrials`) and SIC mapping | Guarantees every ingested company gets a clean `(industry_group, sub_industry)` label even if passed ad-hoc via `--tickers`. |
| `sec_ingestor/taxonomy.py` | Source of truth for which US-GAAP tags are extracted and how they are classified | Every tag explicitly declares `statement_type`, `period_type`, and `tag_scope`. Encapsulates SEC duration and comparative-year rules so they can be inspected or unit-tested independently of HTTP/DB. |
| `sec_ingestor/models.py` | Pydantic v2 domain models (`TagSpec`, `CompanyRecord`, `FilingRecord`, `FactRecord`) | Enforces strong types (`date`, `Decimal`, `Literal`) and rejects any mismatch between `period_type` and `period_start` before a query ever touches Postgres. |
| `sec_ingestor/sec_client.py` | SEC EDGAR HTTP transport + JSON normalization | Respects SEC fair-access rate limits, retries transient `429`/`5xx`, and returns clean typed record lists with zero DB coupling. |
| `sec_ingestor/db.py` | PostgreSQL persistence and simulated `10-K/A` restatements | Uses `psycopg.sql.Identifier` for schema safety (`sec_raw`), wraps each company sync in one transaction, and suppresses no-op updates via `IS DISTINCT FROM` to keep CDC streams clean. |
| `sec_ingestor/cli.py` | Orchestrates `--industry`, `--tickers`, `--dry-run`, `--replay-year`, and `--simulate-restatement` | Logs per-company SIC classification, filing count, fact count, `statement_type` mix, and `tag_scope` mix. |
| `sql/01_schema.sql` | Idempotent Neon DDL for `sec_raw` | Creates `sec_raw.{companies,filings,xbrl_facts}`, enforces `chk_xbrl_facts_period_type_start`, sets `REPLICA IDENTITY FULL`, and registers `edgar_cdc_pub`. |
| `sql/99_cleanup_slot.sql` | Operational safety script for Neon Free Tier | Safely drops `edgar_debezium_slot` when inactive so unused WAL segments don't fill Neon's 0.5 GB storage limit. |

---

## Database Schema Contract (`sec_raw`)

### `sec_raw.companies`
One row per public issuer (`cik` PK), storing `ticker`, `entity_name`, raw `sic_code` / `sic_description`, normalized `industry_group` / `sub_industry`, and `fiscal_year_end`.

### `sec_raw.filings`
One row per SEC filing (`accession_number` PK, FK → `sec_raw.companies`), capturing `form_type`, `filing_date`, `report_date`, `fiscal_year`, `fiscal_period`, and `status` (`filed`, `amended`, `restated`).

### `sec_raw.xbrl_facts`
One row per unique XBRL fact observation (`fact_key` PK, FKs → `companies` and `filings`):
- **`statement_type`**: `income_statement`, `balance_sheet`, or `cash_flow`.
- **`period_type` & `period_start` invariant**:
  - `balance_sheet` rows are point-in-time snapshots (`period_type = 'instant'`, `period_start IS NULL`, measured *as of* `period_end`).
  - `income_statement` and `cash_flow` rows are period flows (`period_type = 'duration'`, `period_start IS NOT NULL`, measured from `period_start` through `period_end`).
  - Enforced in both Pydantic (`models.py`) and Postgres (`chk_xbrl_facts_period_type_start`).
- **`tag_scope`**: `'core'` for universal financial-statement tags, or the industry group name (e.g., `'medical_healthcare'`) for industry-specific extensions like R&D, Goodwill, Intangibles, or Managed Care claims.

> **Why raw XBRL tags aren't collapsed to a single `revenue` column here:** Some issuers report overlapping tags in the same filing (e.g., both `InterestExpense` and `InterestExpenseNonoperating`, or both `NetIncomeLoss` and `ProfitLoss`). `sec_raw` preserves every raw SEC fact faithfully; canonical line-item mapping, priority deduplication, restatement resolution, and standalone Q4 derivation happen downstream in World 3 (`03_lakehouse_dbt` `silver`).

---

## Industry Classification Logic (SEC SIC Codes)

SEC EDGAR does not provide GICS sectors; instead, every issuer's `submissions/CIK{cik}.json` response includes a 4-digit **`sic`** code and **`sicDescription`** assigned from the official [SEC Division of Corporation Finance SIC Code List](https://www.sec.gov/corpfin/division-of-corporation-finance-standard-industrial-classification-sic-code-list) (based on the U.S. Department of Labor 1987 SIC Manual).

`sec_ingestor/industries.py:classify_sic()` maps adjacent official SIC ranges into coarse `(industry_group, sub_industry)` labels so `taxonomy.py:tags_for_industry()` can automatically activate industry-relevant XBRL tags without external paid sector feeds:

| Official SEC SIC Range | Official SEC SIC Scope | `industry_group` | `sub_industry` | Example Tickers |
| --- | --- | --- | --- | --- |
| `2833–2836` | Medicinal Chemicals, Pharmaceutical Preparations, Diagnostics, Biological Products | `medical_healthcare` | `pharma_biotech` | `JNJ`, `PFE`, `ABBV`, `LLY`, `MRK`, `BMY`, `ABT` |
| `3841–3851` | Surgical/Medical Instruments, Orthopedic Appliances, Dental, X-Ray, Electromedical, Ophthalmic | `medical_healthcare` | `medical_devices` | `MDT` |
| `3821–3829` | Lab Apparatus, Analytical/Optical Instruments, Measuring & Controlling Devices\* | `medical_healthcare` | `life_sciences_tools` | `TMO` |
| `5047`, `5122` | Wholesale Medical/Hospital Equipment; Wholesale Drugs & Sundries | `medical_healthcare` | `healthcare_distribution` | — |
| `6321`, `6324` | Accident & Health Insurance; Hospital & Medical Service Plans | `medical_healthcare` | `managed_healthcare` | `UNH` |
| `8000–8099` | Health Services (Clinics, Hospitals, Medical Labs, Home Health) | `medical_healthcare` | `healthcare_services` | — |
| `2000–2099` | Food & Kindred Products (including Beverages & Snacks) | `mass_consumption` | `food_and_beverages` | `KO`, `PEP`, `MDLZ` |
| `2840–2844`, `2621`, `2670` | Soap, Detergents & Cosmetics; Paper Mills & Converted Paper Products | `mass_consumption` | `household_personal_care` | `PG`, `CL`, `KMB` |
| `5300–5499` | General Merchandise, Variety Stores, Warehouse Clubs, Grocery Stores | `mass_consumption` | `mass_retail` | `WMT`, `COST` |
| `3570–3579`, `3670–3679` | Computer & Office Equipment; Semiconductors & Electronic Components | `technology` | `hardware_semiconductors` | `AAPL`, `NVDA` |
| `7370–7379` | Computer Programming, Prepackaged Software & Data Processing | `technology` | `software_cloud` | `MSFT`, `ORCL`, `ADBE`, `CRM` |
| `1300–1399`, `2911` | Oil & Gas Extraction; Petroleum Refining | `industrials_energy` | `energy` | `XOM`, `CVX` |
| `3510–3569`, `3700–3799` | Industrial/Construction/Farm Machinery; Transportation & Aerospace Equipment | `industrials_energy` | `industrial_equipment` | `CAT`, `DE`, `HON` |

\* *Note on `3821–3829`: SEC places Thermo Fisher (`TMO`) under `3829` (Measuring & Controlling Devices), though `3822–3825` also cover industrial/electronic meters. Narrow this range if non-medical instrumentation companies are added later.*

Any issuer whose SIC code falls outside these ranges falls back to a lightweight keyword match on `sic_description` and otherwise defaults to `("other", None)` (which still extracts all 44 `core` US-GAAP tags).

---

## Usage & Debugging

### Common CLI Commands (run from repo root)

```bash
# 1. Run offline unit tests (no SEC API or Neon calls)
make sec-test

# 2. Create or verify the sec_raw schema and edgar_cdc_pub publication
make db-init

# 2. List built-in industry cohorts and tickers
make sec-sync ARGS="--list-industries"

# 3. Preview what will be extracted without writing to Neon
make sec-sync ARGS="--industry medical --min-fiscal-year 2024 --dry-run"

# 4. Sync the default Medical/Healthcare cohort (10 tickers) into sec_raw
make sec-sync ARGS="--industry medical"

# 5. Add other industries or explicit tickers anytime
make sec-sync ARGS="--industry mass_consumption"
make sec-sync ARGS="--tickers JNJ,LLY,UNH --min-fiscal-year 2024"

# 6. Test incremental INSERT CDC replay for a single fiscal year / period
make sec-sync ARGS="--tickers JNJ --replay-year 2025 --fiscal-period Q1"

# 7. Test UPDATE CDC capture with a simulated 10-K/A restatement
make sec-sync ARGS="--simulate-restatement --ticker JNJ --delta-usd -150000000"
```

### Stepping Through in the IDE Debugger

Open the **Run and Debug** panel (powered by `.vscode/launch.json`) and pick a profile:
- **Debug SEC Ingestor (Single Medical Ticker: JNJ, 2024+)** — fastest end-to-end live run for stepping through `config.py` → `sec_client.py` → `db.py`.
- **Debug SEC Ingestor (Medical Cohort, Dry-Run, 2024+)** — inspect all 10 medical tickers' SIC classification and extracted facts with zero DB writes.
- **Debug SEC Ingestor (Medical Cohort Full Sync)** — full 2021+ sync for all 10 medical tickers.
- **Debug SEC Ingestor (Simulate Restatement: JNJ)** — step through the in-place `UPDATE` path in `db.py`.

### Quick Verification Queries in Neon

```sql
-- 1. Check loaded companies and automatic SIC classification
select ticker, entity_name, sic_code, industry_group, sub_industry
from sec_raw.companies
order by industry_group, sub_industry, ticker;

-- 2. Check fact counts by statement type, period type, and tag scope
select statement_type, period_type, tag_scope, count(*) as fact_count
from sec_raw.xbrl_facts
group by 1, 2, 3
order by 1, 2, 3;

-- 3. Inspect medical-specific tags (e.g. R&D, Goodwill, Intangibles, Managed Care claims)
select c.ticker, c.sub_industry, f.tag, f.fiscal_year, f.fiscal_period, f.val
from sec_raw.xbrl_facts f
join sec_raw.companies c on c.cik = f.cik
where f.tag_scope = 'medical_healthcare'
  and f.fiscal_period = 'FY'
order by c.ticker, f.fiscal_year desc, f.tag
limit 30;
```
