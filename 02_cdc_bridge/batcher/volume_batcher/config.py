"""Environment configuration for the CDC micro-batcher service."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

SinkBackendMode = Literal["auto", "databricks", "local"]


def _is_placeholder(value: str) -> bool:
    cleaned = value.strip().lower()
    return (
        not cleaned
        or "replace_me" in cleaned
        or "xxxxxxxx" in cleaned
        or cleaned.endswith("example.com")
    )


class BatcherSettings(BaseModel):
    host: str = "0.0.0.0"
    port: int = Field(default=8080, ge=1, le=65535)
    max_events: int = Field(default=500, ge=1)
    flush_seconds: float = Field(default=15.0, gt=0)
    sink_backend: SinkBackendMode = "auto"
    databricks_host: str = ""
    databricks_token: str = ""
    databricks_volume_path: str = "/Volumes/workspace/cdc_raw/events"
    local_volume_dir: str = "/data/local_volume"

    @field_validator("databricks_volume_path")
    @classmethod
    def normalize_volume_path(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned.startswith("/Volumes/"):
            raise ValueError(
                f"DATABRICKS_VOLUME_PATH must start with '/Volumes/', got {value!r}."
            )
        return cleaned

    def has_real_databricks_credentials(self) -> bool:
        return (
            not _is_placeholder(self.databricks_host)
            and not _is_placeholder(self.databricks_token)
        )

    def resolve_sink_backend(self) -> Literal["databricks", "local"]:
        if self.sink_backend == "databricks":
            if not self.has_real_databricks_credentials():
                raise ValueError(
                    "CDC_SINK_BACKEND=databricks requires real DATABRICKS_HOST and DATABRICKS_TOKEN values."
                )
            return "databricks"
        if self.sink_backend == "local":
            return "local"
        return "databricks" if self.has_real_databricks_credentials() else "local"


def load_settings() -> BatcherSettings:
    """Load micro-batcher configuration from env vars (falling back to repo root .env)."""
    repo_root_env = Path(__file__).resolve().parent.parent.parent.parent / ".env"
    if repo_root_env.exists():
        load_dotenv(repo_root_env, override=False)

    default_local_dir = str(Path(__file__).resolve().parent.parent.parent / "data" / "local_volume")

    return BatcherSettings(
        host=os.environ.get("CDC_BATCHER_HOST", "0.0.0.0").strip(),
        port=int(os.environ.get("CDC_BATCHER_PORT", "8080")),
        max_events=int(os.environ.get("CDC_BATCH_MAX_EVENTS", "500")),
        flush_seconds=float(os.environ.get("CDC_BATCH_FLUSH_SECONDS", "15")),
        sink_backend=os.environ.get("CDC_SINK_BACKEND", "auto").strip().lower(),  # type: ignore[arg-type]
        databricks_host=os.environ.get("DATABRICKS_HOST", "").strip(),
        databricks_token=os.environ.get("DATABRICKS_TOKEN", "").strip(),
        databricks_volume_path=os.environ.get(
            "DATABRICKS_VOLUME_PATH", "/Volumes/workspace/cdc_raw/events"
        ).strip(),
        local_volume_dir=os.environ.get("CDC_LOCAL_VOLUME_DIR", default_local_dir).strip(),
    )
