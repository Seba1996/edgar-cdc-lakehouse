"""Pluggable storage sinks for landed CDC JSONL micro-batches."""

from __future__ import annotations

import io
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from databricks.sdk import WorkspaceClient

from volume_batcher.config import BatcherSettings

logger = logging.getLogger("volume_batcher.sinks")


def build_batch_relpath(table_name: str, now_utc: datetime | None = None) -> str:
    """Build a date-partitioned JSONL object path: <table>/dt=YYYY-MM-DD/cdc_<ts>_<id>.jsonl."""
    ts = now_utc or datetime.now(timezone.utc)
    dt_partition = ts.strftime("%Y-%m-%d")
    stamp = ts.strftime("%Y%m%dT%H%M%S%fZ")
    suffix = uuid.uuid4().hex[:8]
    return f"{table_name}/dt={dt_partition}/cdc_{stamp}_{suffix}.jsonl"


class EventSink(Protocol):
    backend_name: str
    target_root: str

    def write_jsonl(self, table_name: str, payload: bytes, event_count: int) -> str:
        """Persist a UTF-8 JSONL batch and return the landed file path."""
        ...


class DatabricksVolumeSink:
    """Uploads JSONL micro-batches to a Databricks Unity Catalog Volume via Files API."""

    backend_name = "databricks"

    def __init__(self, host: str, token: str, volume_path: str) -> None:
        self.target_root = volume_path.rstrip("/")
        self._client = WorkspaceClient(host=host, token=token)

    def write_jsonl(self, table_name: str, payload: bytes, event_count: int) -> str:
        relpath = build_batch_relpath(table_name)
        full_path = f"{self.target_root}/{relpath}"
        self._client.files.upload(full_path, io.BytesIO(payload), overwrite=True)
        logger.info(
            "Uploaded %d CDC events (%d bytes) to Databricks Volume: %s",
            event_count,
            len(payload),
            full_path,
        )
        return full_path


class LocalVolumeSink:
    """Writes identical date-partitioned JSONL micro-batches to local disk for offline testing."""

    backend_name = "local"

    def __init__(self, base_dir: str | Path) -> None:
        self._base_dir = Path(base_dir).resolve()
        self._base_dir.mkdir(parents=True, exist_ok=True)
        self.target_root = str(self._base_dir)

    def write_jsonl(self, table_name: str, payload: bytes, event_count: int) -> str:
        relpath = build_batch_relpath(table_name)
        target_path = self._base_dir / relpath
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target_path.with_suffix(".jsonl.tmp")
        tmp_path.write_bytes(payload)
        tmp_path.replace(target_path)
        logger.info(
            "Wrote %d CDC events (%d bytes) to local volume mirror: %s",
            event_count,
            len(payload),
            target_path,
        )
        return str(target_path)


def build_sink(settings: BatcherSettings) -> EventSink:
    backend = settings.resolve_sink_backend()
    if backend == "databricks":
        return DatabricksVolumeSink(
            host=settings.databricks_host,
            token=settings.databricks_token,
            volume_path=settings.databricks_volume_path,
        )
    if settings.sink_backend == "auto":
        logger.warning(
            "DATABRICKS_HOST/DATABRICKS_TOKEN not configured; falling back to local JSONL mirror at %s "
            "(set real Databricks credentials or CDC_SINK_BACKEND=databricks to upload to Unity Catalog).",
            settings.local_volume_dir,
        )
    return LocalVolumeSink(settings.local_volume_dir)
