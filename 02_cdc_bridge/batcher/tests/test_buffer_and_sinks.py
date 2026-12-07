"""Unit tests for micro-batch buffering, local JSONL sink layout, and retry retention."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from volume_batcher.buffer import MicroBatchBuffer
from volume_batcher.config import BatcherSettings
from volume_batcher.parser import ParsedEvent
from volume_batcher.sinks import LocalVolumeSink


class FailingOnceSink:
    backend_name = "mock"
    target_root = "/mock"

    def __init__(self) -> None:
        self.calls = 0
        self.written: list[tuple[str, bytes, int]] = []

    def write_jsonl(self, table_name: str, payload: bytes, event_count: int) -> str:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("transient 503 from Databricks Files API")
        self.written.append((table_name, payload, event_count))
        return f"/mock/{table_name}/batch_{self.calls}.jsonl"


def _event(table: str, idx: int) -> ParsedEvent:
    return ParsedEvent(
        table_name=table,
        record={"op": "c", "source": {"table": table, "lsn": idx}, "after": {"id": idx}},
    )


def test_count_triggered_flush_and_local_jsonl_layout(tmp_path: Path) -> None:
    sink = LocalVolumeSink(tmp_path)
    buf = MicroBatchBuffer(sink=sink, max_events=2)

    async def scenario() -> None:
        # 1st event stays buffered
        res1 = await buf.add_events([_event("xbrl_facts", 1)])
        assert res1 == []
        assert await buf.buffered_counts() == {"xbrl_facts": 1}

        # 2nd event triggers flush
        res2 = await buf.add_events([_event("xbrl_facts", 2)])
        assert len(res2) == 1
        assert res2[0].event_count == 2
        assert await buf.buffered_counts() == {}

        landed = Path(res2[0].path)
        assert landed.exists()
        assert landed.parent.parent.name == "xbrl_facts"
        assert landed.parent.name.startswith("dt=")
        lines = [json.loads(line) for line in landed.read_text(encoding="utf-8").splitlines()]
        assert [row["source"]["lsn"] for row in lines] == [1, 2]

    asyncio.run(scenario())


def test_failed_flush_retains_events_in_order_for_retry() -> None:
    sink = FailingOnceSink()
    buf = MicroBatchBuffer(sink=sink, max_events=10)

    async def scenario() -> None:
        await buf.add_events([_event("filings", 10), _event("filings", 11)])
        with pytest.raises(RuntimeError, match="transient 503"):
            await buf.flush_all()

        # Batch must remain buffered (and ordered ahead of any newer event)
        assert buf.total_flush_errors == 1
        await buf.add_events([_event("filings", 12)])
        results = await buf.flush_all()
        assert len(results) == 1
        assert results[0].event_count == 3

        _, payload, _ = sink.written[0]
        lsns = [json.loads(line)["source"]["lsn"] for line in payload.decode().splitlines()]
        assert lsns == [10, 11, 12]

    asyncio.run(scenario())


def test_settings_sink_backend_resolution() -> None:
    placeholder = BatcherSettings(
        sink_backend="auto",
        databricks_host="https://dbc-xxxxxxxx-xxxx.cloud.databricks.com",
        databricks_token="dapi_replace_me",
    )
    assert placeholder.resolve_sink_backend() == "local"

    with pytest.raises(ValueError, match="requires real DATABRICKS_HOST"):
        BatcherSettings(
            sink_backend="databricks",
            databricks_host="https://dbc-xxxxxxxx-xxxx.cloud.databricks.com",
            databricks_token="dapi_replace_me",
        ).resolve_sink_backend()

    real = BatcherSettings(
        sink_backend="auto",
        databricks_host="https://dbc-12345678-abcd.cloud.databricks.com",
        databricks_token="dapi_real_token_value",
    )
    assert real.resolve_sink_backend() == "databricks"
