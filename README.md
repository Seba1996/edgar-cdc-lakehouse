# edgar-cdc-lakehouse

An always-free analytics engineering and corporate finance project built with a decoupled 4-layer architecture:

1. **Operational OLTP (`01_sec_oltp_ingestor`)**: Ingests real SEC EDGAR XBRL filings (`submissions` and `companyfacts` from `data.sec.gov`) into PostgreSQL on Neon, with CLI replay modes for incremental quarterly inserts and `10-K/A` restatement updates.
2. **Push CDC Bridge (`02_cdc_bridge`)**: Captures PostgreSQL WAL changes via standalone Debezium Server (`pgoutput`, no Kafka) and pushes micro-batched JSONL files into a Databricks Unity Catalog Volume over the Databricks Files API.
3. **Medallion Lakehouse (`03_lakehouse_dbt`)**: Models raw CDC logs in Databricks Free Edition using `dbt-databricks` and Unity Catalog (`bronze` -> `silver` -> `gold`), handling CDC ordering/deduplication, US-GAAP tag normalization, restatement resolution, standalone Q4 derivation, SCD Type 2 company history, enforced model contracts, and accounting reconciliation tests.
4. **AI Financial Analysis Layer (`04_ai_agent`)**: Planned MCP / typed-tool interface restricted strictly to `gold` tables and verified by a deterministic SQL-backed evaluation harness.

---

## Architecture

```mermaid
flowchart LR
    SEC["SEC EDGAR XBRL API (data.sec.gov)"] -->|"Rate-limited sync & restatements"| ING["01_sec_oltp_ingestor (Python / uv)"]
    ING -->|"INSERT / UPDATE"| NEON[("Neon PostgreSQL OLTP (Logical Replication)")]
    NEON -->|"pgoutput WAL stream"| DBZ["Debezium Server (Standalone, no Kafka)"]
    DBZ -->|"HTTP POST change events"| BATCH["FastAPI Micro-Batcher"]
    BATCH -->|"HTTPS Files API (JSONL)"| VOL[("Databricks UC Volume /Volumes/workspace/cdc_raw/events/")]

    subgraph DBX["Databricks Free Edition (Unity Catalog + dbt-databricks)"]
        VOL --> BRZ["bronze: brz_* (Append-only CDC log)"]
        BRZ --> SLV["silver: slv_* (LSN dedup, GAAP seed, Q4 derivation)"]
        SLV --> SNAP["snapshots: SCD Type 2 companies"]
        SLV --> GOLD["gold: fct_financial_statements & mart_valuation_ratios"]
        SNAP --> GOLD
    end

    GOLD -->|"Read-only typed tools (Phase 4)"| AI["04_ai_agent (MCP + Evals)"]
    GOLD -.->|"Planned Reverse ETL"| RETL["Operational Alerts / Webhook"]
```

---

## Why Push CDC Instead of Pull

Databricks Free Edition restricts outbound internet connectivity from serverless compute. As a result, Databricks cannot open a direct JDBC/logical-replication connection to Neon or poll an external broker.

To keep the entire pipeline portable across always-free runtimes (a free-tier cloud VM, container service, or local Docker for development), World 2 uses a push pattern:

- **Debezium Server** connects outbound to Neon's direct (unpooled) logical replication endpoint and forwards change envelopes over HTTP.
- **FastAPI Micro-Batcher** buffers incoming events by count or elapsed time and uploads `.jsonl` files directly to `${DATABRICKS_VOLUME_PATH}/<table_name>/` via `databricks-sdk`.
- **dbt-databricks** reads landed files incrementally from Unity Catalog Volumes into `bronze`, requiring zero inbound network access to Neon from Databricks.

---

## Key Design Trade-offs and Known Limitations

- **Standalone Debezium Server instead of Kafka**: Eliminates broker/Zookeeper memory overhead so the CDC bridge runs comfortably in free-tier containers. Delivery is at-least-once; offset continuity depends on persisting Debezium's offset file, and downstream idempotency is enforced in `silver` via `qualify` deduplication on `(lsn, ts_ms)`.
- **JSONL instead of Parquet in the raw Volume**: Debezium envelopes contain sparse and table-dependent fields (`before` is null on inserts, `after` is null on deletes). Writing newline-delimited JSON avoids PyArrow null-column type conflicts across small micro-batches when Databricks reads files across batches. Strict typing and Delta storage start in `silver` and `gold`.
- **Neon Free Tier WAL retention**: PostgreSQL retains WAL segments while a logical replication slot exists and is inactive, which can fill Neon's 0.5 GB free storage limit if the CDC bridge is left stopped. Run `make db-drop-slot` whenever the bridge is intentionally parked for an extended period.
- **US-GAAP tag drift across companies and years**: Public issuers use different XBRL tags for equivalent financial concepts (for example, multiple revenue tags under ASC 606). Canonical line-item mapping is maintained explicitly in `03_lakehouse_dbt/seeds/gaap_tag_mapping.csv`; expanding to new industries (such as banks or REITs) requires extending that mapping table.
- **Standalone Q4 derivation**: SEC `10-K` filings report full-year cumulative figures for income statement and cash flow metrics rather than a standalone Q4 value. `silver` derives Q4 as `FY - (Q1 + Q2 + Q3)` for flow items only when all four periods are present for that issuer and fiscal year.
- **Cold-start latency**: Neon auto-suspends idle compute and Databricks Serverless SQL Warehouses take several seconds to warm up. The system targets sub-60-second CDC landing rather than sub-second streaming.

---

## Repository Layout

```text
edgar-cdc-lakehouse/
├── README.md
├── .env.example
├── .gitignore
├── Makefile
├── 01_sec_oltp_ingestor/    # Neon DDL, SEC EDGAR client, incremental/restatement CLI
├── 02_cdc_bridge/           # Standalone Debezium Server + FastAPI Databricks Volume batcher
├── 03_lakehouse_dbt/        # dbt-databricks Medallion models, GAAP seed, snapshots, accounting tests
└── 04_ai_agent/             # Phase 4 stub: Gold-only tool contract and deterministic eval template
```

---

## Quickstart

### Prerequisites

- Python 3.11+ with `uv`
- Docker and Docker Compose (or any free container runtime for `02_cdc_bridge`)
- `psql` client (for running Neon DDL scripts)
- A Neon PostgreSQL project (free tier, logical replication enabled in project settings)
- A Databricks Free Edition workspace with a Serverless SQL Warehouse, Personal Access Token, and a Unity Catalog Volume at `/Volumes/workspace/cdc_raw/events`

### Configuration

1. Copy the environment template and fill in your credentials:
   ```bash
   cp .env.example .env
   ```
2. Set `SEC_USER_AGENT` to an identifier with a valid contact email (`AppName contact@domain.com`), as required by SEC EDGAR fair-access rules.
3. Set `NEON_HOST` to your direct (unpooled) Neon hostname and verify logical replication is enabled on the Neon project.
4. Set `DATABRICKS_HOST`, `DATABRICKS_TOKEN`, `DATABRICKS_HTTP_PATH`, and `DATABRICKS_VOLUME_PATH`.

### Running the Pipeline

Detailed per-world verification steps will be added alongside each module:

```bash
# 1. Initialize Neon tables, REPLICA IDENTITY FULL, and publication
make db-init

# 2. Load SEC EDGAR filings into Neon
make sec-sync

# 3. Start the Push CDC bridge (Debezium -> Volume batcher)
make cdc-up

# 4. Build and test the Medallion Lakehouse in Databricks
make dbt-deps
make dbt-build
```

When shutting down the CDC bridge for long periods, stop the containers and release the Neon replication slot to prevent WAL bloat:

```bash
make cdc-down
make db-drop-slot
```

---

## Roadmap / Next Steps

- **Phase 4 (`04_ai_agent`)**: Implement typed MCP tools that query `gold.dim_companies`, `gold.fct_financial_statements`, and `gold.mart_valuation_ratios` exclusively, paired with an automated SQL-verified eval suite (`04_ai_agent/evals/`).
- **Reverse ETL (Planned)**: Sync derived `gold` monitoring flags—such as `10-K/A` restatement alerts, operating margin or ROIC deterioration, and leverage threshold breaches—back into an operational table or webhook. All `gold` marts preserve a stable `(cik, fiscal_year, fiscal_period)` grain and explicit primary keys with enforced dbt contracts so Reverse ETL can attach without schema changes.
