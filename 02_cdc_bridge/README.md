# 02_cdc_bridge (World 2 — Push CDC Bridge)

Streams PostgreSQL Write-Ahead Log (WAL) changes out of Neon (`sec_raw.companies`, `sec_raw.filings`, `sec_raw.xbrl_facts`) using standalone **Debezium Server** (`pgoutput`, no Kafka) and micro-batches them via a **FastAPI** receiver (`volume-batcher`) into date-partitioned JSONL files inside a **Databricks Unity Catalog Volume** (or a local mirror for offline testing).

---

## Architecture & Flow

```mermaid
flowchart LR
    NEON[("Neon Postgres\nsec_raw.* + edgar_cdc_pub")] -->|"pgoutput WAL stream\n(direct unpooled host)"| DBZ["debezium-server\n(3.0.0.Final, no Kafka)"]
    DBZ -->|"HTTP POST /events\n(JSON envelope)"| API["volume-batcher\n(FastAPI + MicroBatchBuffer)"]
    API -->|"Flush on N events\nor every T seconds"| SINK{"Sink Backend\n(CDC_SINK_BACKEND)"}
    SINK -->|"databricks\n(or auto w/ token)"| UC[("Databricks UC Volume\n/Volumes/workspace/cdc_raw/events/\n<table>/dt=YYYY-MM-DD/cdc_*.jsonl")]
    SINK -->|"local\n(or auto w/o token)"| LOC[("Local Mirror\n02_cdc_bridge/data/local_volume/\n<table>/dt=YYYY-MM-DD/cdc_*.jsonl")]
```

### Why Push CDC + JSONL

- **No inbound network access to Neon required from Databricks:** Databricks Free Edition serverless compute restricts outbound internet connections, so pushing directly into Unity Catalog Volumes via the Databricks Files API (`databricks-sdk`) avoids Kafka, Zookeeper, and external brokers entirely.
- **Per-table JSONL (`<table>/dt=YYYY-MM-DD/cdc_<ts>_<id>.jsonl`):** Debezium `before` / `after` envelopes vary by table and operation (`before` is `null` on inserts). Landing newline-delimited JSON per table lets World 3 (`03_lakehouse_dbt` `bronze`) read each table independently with `read_files(...)` without Parquet schema collisions across small micro-batches.
- **Lossless types in JSONL:** Debezium is configured with `decimal.handling.mode=string` and `time.precision.mode=adaptive_time_microseconds`, keeping PostgreSQL `numeric(24,4)` amounts exact strings, `TIMESTAMPTZ` columns ISO-8601 UTC strings, and `DATE` columns days-since-epoch integers (converted cleanly via `date_add('1970-01-01', ...)` in World 3 `silver`).

---

## Directory & File Reference

```text
02_cdc_bridge/
├── README.md                          # This guide
├── docker-compose.yml                 # Orchestrates volume-batcher + debezium-server
├── debezium/
│   └── application.properties         # Debezium Server Postgres pgoutput -> HTTP sink config
└── batcher/
    ├── Dockerfile                     # Python 3.12 + uv production image
    ├── pyproject.toml                 # FastAPI, Uvicorn, databricks-sdk, Pydantic v2, pytest
    ├── uv.lock                        # Locked dependencies
    ├── volume_batcher/
    │   ├── config.py                  # Env settings & auto/databricks/local sink selection
    │   ├── parser.py                  # Debezium single/batched/wrapped JSON & header parser
    │   ├── sinks.py                   # DatabricksVolumeSink (Files API) + LocalVolumeSink
    │   ├── buffer.py                  # Async per-table buffer with count/time flushes & retry retention
    │   └── app.py                     # FastAPI app (/events, /flush, /health + graceful shutdown drain)
    └── tests/
        ├── test_parser.py             # Envelope, schema-wrapper, header, and tombstone parsing tests
        ├── test_buffer_and_sinks.py   # Count-flush, failure retention/retry, and config tests
        └── test_api.py                # End-to-end FastAPI TestClient verification
```

---

## Landed JSONL Contract (Input to World 3 `bronze`)

Each line in `<table>/dt=YYYY-MM-DD/cdc_<timestamp>_<id>.jsonl` has a uniform envelope:

```json
{
  "op": "u",
  "ts_ms": 1733400000123,
  "ingested_at_utc": "2026-12-05T12:00:05.123456+00:00",
  "source": {
    "schema": "sec_raw",
    "table": "xbrl_facts",
    "lsn": 987654321,
    "ts_ms": 1733400000000,
    "txId": 42,
    "snapshot": "false"
  },
  "before": { "fact_key": "...", "val": "88821000000.0000" },
  "after":  { "fact_key": "...", "val": "88671000000.0000" }
}
```

- `op`: `'r'` (initial snapshot), `'c'` (insert), `'u'` (update — carries complete `before` and `after` because `REPLICA IDENTITY FULL` is set on `sec_raw.*`), `'d'` (delete).
- `(source.lsn, ts_ms)`: deterministic ordering key for World 3 `silver` deduplication (`qualify row_number() over (...) = 1`).

---

## Prerequisites Before Live Streaming (`make cdc-up`)

1. **Enable Logical Replication in Neon (one-time):**
   - Open your Neon Console → **Settings** → **Logical Replication** → **Enable**.
   - Confirm `SHOW wal_level;` returns `logical` (Neon restarts the compute briefly when enabling).
   - Ensure `NEON_HOST` in `.env` is your **direct (unpooled)** endpoint (no `-pooler`).
2. **Configure Databricks Free Edition (for cloud Volume uploads):**
   - Create a Unity Catalog schema & Volume (e.g., `/Volumes/workspace/cdc_raw/events`).
   - Set `DATABRICKS_HOST`, `DATABRICKS_TOKEN`, and `DATABRICKS_VOLUME_PATH` in `.env`.
   - *(Optional local testing without Databricks: leave `CDC_SINK_BACKEND=auto` or set `CDC_SINK_BACKEND=local`, and landed `.jsonl` files will be written to `02_cdc_bridge/data/local_volume/` with the exact same folder layout.)*

---

## Commands & Operational Safety

```bash
# Run offline unit & API tests for the micro-batcher
make cdc-test

# Build and start Debezium Server + volume-batcher
make cdc-up

# Watch live CDC logs
make cdc-logs

# Inspect batcher health, active sink, and flush metrics
curl -s http://localhost:8080/health | python3 -m json.tool

# Trigger an immediate flush of buffered events
curl -s -X POST http://localhost:8080/flush | python3 -m json.tool

# Trigger a live 10-K/A UPDATE in Neon to watch CDC capture end-to-end
make sec-sync ARGS="--simulate-restatement --ticker JNJ --delta-usd -150000000"

# IMPORTANT when parking the pipeline on Neon Free Tier:
# Stop the containers AND drop the inactive replication slot so WAL segments do not fill storage!
make cdc-down
make db-drop-slot
```

*(On Linux hosts, if Debezium reports a permission error writing `/debezium/data/offsets.dat`, run `mkdir -p 02_cdc_bridge/data/debezium && chmod 777 02_cdc_bridge/data/debezium` before `make cdc-up`.)*
