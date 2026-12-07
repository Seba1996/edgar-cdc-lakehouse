SHELL := /bin/bash

ifneq (,$(wildcard .env))
include .env
export
endif

.PHONY: help db-init db-drop-slot sec-sync sec-test cdc-up cdc-down cdc-logs cdc-test dbt-deps dbt-build

help:
	@echo "Available targets:"
	@echo "  make db-init       Apply Neon sec_raw OLTP schema and logical replication publication"
	@echo "  make db-drop-slot  Drop the Debezium replication slot on Neon when idle"
	@echo "  make sec-sync      Sync SEC EDGAR filings into sec_raw (pass ARGS='--industry medical --dry-run' as needed)"
	@echo "  make sec-test      Run offline pytest unit tests for 01_sec_oltp_ingestor"
	@echo "  make cdc-up        Start Debezium Server and the Volume micro-batcher"
	@echo "  make cdc-down      Stop the CDC bridge services"
	@echo "  make cdc-logs      Tail logs from the CDC bridge services"
	@echo "  make cdc-test      Run offline pytest unit tests for 02_cdc_bridge/batcher"
	@echo "  make dbt-deps      Install dbt packages for the Databricks project"
	@echo "  make dbt-build     Run seeds, models, snapshots, and tests in 03_lakehouse_dbt"

db-init:
	psql "postgresql://$(NEON_USER):$(NEON_PASSWORD)@$(NEON_HOST):$(NEON_PORT)/$(NEON_DATABASE)?sslmode=$(NEON_SSLMODE)" \
		-v ON_ERROR_STOP=1 -f 01_sec_oltp_ingestor/sql/01_schema.sql

db-drop-slot:
	psql "postgresql://$(NEON_USER):$(NEON_PASSWORD)@$(NEON_HOST):$(NEON_PORT)/$(NEON_DATABASE)?sslmode=$(NEON_SSLMODE)" \
		-v ON_ERROR_STOP=1 -f 01_sec_oltp_ingestor/sql/99_cleanup_slot.sql

sec-sync:
	cd 01_sec_oltp_ingestor && uv run python ingest.py $(ARGS)

sec-test:
	cd 01_sec_oltp_ingestor && uv run pytest -v

cdc-up:
	docker compose --env-file .env -f 02_cdc_bridge/docker-compose.yml up -d --build

cdc-down:
	docker compose --env-file .env -f 02_cdc_bridge/docker-compose.yml down

cdc-logs:
	docker compose --env-file .env -f 02_cdc_bridge/docker-compose.yml logs -f

cdc-test:
	cd 02_cdc_bridge/batcher && uv run pytest -v

dbt-deps:
	cd 03_lakehouse_dbt && uv run dbt deps --profiles-dir .

dbt-build:
	cd 03_lakehouse_dbt && uv run dbt build --profiles-dir .
