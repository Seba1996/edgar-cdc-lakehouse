"""Async per-table micro-batch buffer with count/time flushes and failure retention."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from volume_batcher.parser import ParsedEvent
from volume_batcher.sinks import EventSink

logger = logging.getLogger("volume_batcher.buffer")


@dataclass(frozen=True)
class FlushResult:
    table_name: str
    event_count: int
    path: str


class MicroBatchBuffer:
    """Buffers CDC events per table and flushes JSONL batches by size or interval."""

    def __init__(self, sink: EventSink, max_events: int = 500) -> None:
        self._sink = sink
        self._max_events = max_events
        self._lock = asyncio.Lock()
        self._buffers: dict[str, list[dict[str, Any]]] = defaultdict(list)

        self.total_received = 0
        self.total_flushed_events = 0
        self.total_flushed_files = 0
        self.total_flush_errors = 0
        self.last_flush_utc: str | None = None
        self.last_error: str | None = None

    @property
    def sink(self) -> EventSink:
        return self._sink

    async def buffered_counts(self) -> dict[str, int]:
        async with self._lock:
            return {table: len(rows) for table, rows in self._buffers.items() if rows}

    async def add_events(self, events: list[ParsedEvent]) -> list[FlushResult]:
        if not events:
            return []

        tables_to_flush: list[str] = []
        async with self._lock:
            for ev in events:
                buf = self._buffers[ev.table_name]
                buf.append(ev.record)
                self.total_received += 1
                if len(buf) >= self._max_events and ev.table_name not in tables_to_flush:
                    tables_to_flush.append(ev.table_name)

        results: list[FlushResult] = []
        for table_name in tables_to_flush:
            result = await self.flush_table(table_name)
            if result is not None:
                results.append(result)
        return results

    async def flush_table(self, table_name: str) -> FlushResult | None:
        async with self._lock:
            batch = self._buffers.get(table_name)
            if not batch:
                return None
            # Detach batch so concurrent writers can continue appending safely.
            self._buffers[table_name] = []

        payload = (
            "\n".join(json.dumps(row, separators=(",", ":"), ensure_ascii=False) for row in batch)
            + "\n"
        ).encode("utf-8")

        try:
            landed_path = await asyncio.to_thread(
                self._sink.write_jsonl, table_name, payload, len(batch)
            )
        except Exception as exc:
            # Re-prepend failed batch so events are retried on the next flush instead of dropped.
            async with self._lock:
                self._buffers[table_name] = batch + self._buffers.get(table_name, [])
                self.total_flush_errors += 1
                self.last_error = f"{type(exc).__name__}: {exc}"
            logger.exception("Failed flushing %d events for table %s", len(batch), table_name)
            raise

        async with self._lock:
            self.total_flushed_events += len(batch)
            self.total_flushed_files += 1
            self.last_flush_utc = datetime.now(timezone.utc).isoformat()
            self.last_error = None

        return FlushResult(table_name=table_name, event_count=len(batch), path=landed_path)

    async def flush_all(self) -> list[FlushResult]:
        async with self._lock:
            tables = [table for table, rows in self._buffers.items() if rows]

        results: list[FlushResult] = []
        for table_name in tables:
            result = await self.flush_table(table_name)
            if result is not None:
                results.append(result)
        return results

    async def stats(self) -> dict[str, Any]:
        counts = await self.buffered_counts()
        return {
            "status": "ok",
            "sink_backend": self._sink.backend_name,
            "target_root": self._sink.target_root,
            "max_events": self._max_events,
            "buffered_events": sum(counts.values()),
            "buffered_by_table": counts,
            "total_received": self.total_received,
            "total_flushed_events": self.total_flushed_events,
            "total_flushed_files": self.total_flushed_files,
            "total_flush_errors": self.total_flush_errors,
            "last_flush_utc": self.last_flush_utc,
            "last_error": self.last_error,
        }
