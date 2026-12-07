"""Unit tests for Debezium HTTP sink payload and header parsing."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timezone

import pytest

from volume_batcher.parser import parse_debezium_request

FIXED_NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)


def test_parse_single_insert_envelope() -> None:
    payload = {
        "op": "c",
        "ts_ms": 1733400000123,
        "source": {
            "schema": "sec_raw",
            "table": "xbrl_facts",
            "lsn": 987654321,
            "ts_ms": 1733400000000,
            "txId": 42,
            "snapshot": "false",
        },
        "before": None,
        "after": {
            "fact_key": "0000200406|accn|us-gaap|Revenues|USD|2024-01-01|2024-12-29",
            "tag": "Revenues",
            "val": "88821000000.0000",
        },
    }
    events = parse_debezium_request(json.dumps(payload).encode(), {}, now_utc=FIXED_NOW)
    assert len(events) == 1
    ev = events[0]
    assert ev.table_name == "xbrl_facts"
    assert ev.record["op"] == "c"
    assert ev.record["source"]["lsn"] == 987654321
    assert ev.record["ingested_at_utc"] == FIXED_NOW.isoformat()
    assert ev.record["after"]["val"] == "88821000000.0000"


def test_parse_schema_wrapped_and_batch_payloads() -> None:
    batch = [
        {
            "schema": {"type": "struct"},
            "payload": {
                "op": "u",
                "ts_ms": 200,
                "source": {"schema": "sec_raw", "table": "filings", "lsn": 1001},
                "before": {"status": "filed"},
                "after": {"status": "restated"},
            },
        },
        {"schema": {"type": "struct"}, "payload": None},  # tombstone ignored
    ]
    events = parse_debezium_request(json.dumps(batch).encode(), {}, now_utc=FIXED_NOW)
    assert len(events) == 1
    assert events[0].table_name == "filings"
    assert events[0].record["before"]["status"] == "filed"
    assert events[0].record["after"]["status"] == "restated"


def test_parse_header_fallback_plain_and_base64() -> None:
    body = json.dumps({"op": "r", "ts_ms": 100, "after": {"cik": "0000200406"}}).encode()

    plain_events = parse_debezium_request(
        body, {"X-DEBEZIUM-DESTINATION": "edgar.sec_raw.companies"}, now_utc=FIXED_NOW
    )
    assert plain_events[0].table_name == "companies"
    assert plain_events[0].record["source"]["table"] == "companies"

    b64_dest = base64.b64encode(b"edgar.sec_raw.companies").decode()
    b64_events = parse_debezium_request(
        body, {"X-DEBEZIUM-DESTINATION": b64_dest}, now_utc=FIXED_NOW
    )
    assert b64_events[0].table_name == "companies"


def test_parse_tombstones_and_errors() -> None:
    assert parse_debezium_request(b"", {}) == []
    assert parse_debezium_request(b"null", {}) == []

    with pytest.raises(ValueError, match="Invalid JSON"):
        parse_debezium_request(b"{broken", {})

    with pytest.raises(ValueError, match="Unsafe table identifier"):
        parse_debezium_request(
            json.dumps({"op": "c", "source": {"table": "../escape"}}).encode(), {}
        )
