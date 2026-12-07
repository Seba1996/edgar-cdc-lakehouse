"""Parser for Debezium Server HTTP sink JSON envelopes and headers."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

SAFE_TABLE_RE = re.compile(r"^[a-zA-Z0-9_]+$")


@dataclass(frozen=True)
class ParsedEvent:
    table_name: str
    record: dict[str, Any]


def _decode_header_value(raw: str | None) -> str | None:
    """Decode plain or Base64-encoded Debezium HTTP header values."""
    if not raw:
        return None
    cleaned = raw.strip()
    if "." in cleaned and all(part.replace("_", "").isalnum() for part in cleaned.split(".")):
        return cleaned
    try:
        decoded = base64.b64decode(cleaned, validate=True).decode("utf-8").strip()
        if decoded and all(ch.isprintable() for ch in decoded):
            return decoded
    except Exception:
        pass
    return cleaned


def _extract_table_from_headers(headers: Mapping[str, str]) -> str | None:
    lowered = {k.lower(): v for k, v in headers.items()}
    for key in ("x-debezium-destination", "x-debezium-topic", "ce-subject"):
        value = _decode_header_value(lowered.get(key))
        if value:
            candidate = value.split(".")[-1].strip()
            if SAFE_TABLE_RE.match(candidate):
                return candidate
    return None


def _unwrap_envelope(item: Any) -> dict[str, Any] | None:
    if item is None:
        return None
    if not isinstance(item, dict):
        raise ValueError(f"Expected JSON object for Debezium event, got {type(item).__name__}.")
    if "payload" in item and ("schema" in item or isinstance(item["payload"], (dict, type(None)))):
        payload = item["payload"]
        if payload is None:
            return None
        if not isinstance(payload, dict):
            raise ValueError("Debezium schema-wrapped payload must be a JSON object or null.")
        return payload
    return item


def _resolve_table_name(envelope: dict[str, Any], header_table: str | None) -> str:
    source = envelope.get("source")
    if isinstance(source, dict):
        raw_table = str(source.get("table") or "").strip()
        if raw_table:
            if not SAFE_TABLE_RE.match(raw_table):
                raise ValueError(f"Unsafe table identifier in Debezium source.table: {raw_table!r}")
            return raw_table
    if header_table:
        return header_table
    raise ValueError("Unable to determine source table from Debezium payload or X-DEBEZIUM headers.")


def _normalize_record(envelope: dict[str, Any], ingested_at_utc: str) -> dict[str, Any]:
    source = envelope.get("source") if isinstance(envelope.get("source"), dict) else {}
    return {
        "op": envelope.get("op"),
        "ts_ms": envelope.get("ts_ms"),
        "ingested_at_utc": ingested_at_utc,
        "source": {
            "schema": source.get("schema"),
            "table": source.get("table"),
            "lsn": source.get("lsn"),
            "ts_ms": source.get("ts_ms"),
            "txId": source.get("txId"),
            "snapshot": source.get("snapshot"),
        },
        "before": envelope.get("before"),
        "after": envelope.get("after"),
    }


def parse_debezium_request(
    raw_body: bytes,
    headers: Mapping[str, str],
    now_utc: datetime | None = None,
) -> list[ParsedEvent]:
    """Parse a single or batched Debezium HTTP sink POST body into normalized events.

    Empty bodies and null tombstones return an empty list so Debezium receives a clean 202.
    """
    stripped = raw_body.strip()
    if not stripped:
        return []

    try:
        decoded = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON payload from Debezium: {exc}") from exc

    if decoded is None:
        return []

    items = decoded if isinstance(decoded, list) else [decoded]
    header_table = _extract_table_from_headers(headers)
    ingested_at = (now_utc or datetime.now(timezone.utc)).isoformat()

    parsed: list[ParsedEvent] = []
    for item in items:
        envelope = _unwrap_envelope(item)
        if envelope is None:
            continue
        table_name = _resolve_table_name(envelope, header_table)
        record = _normalize_record(envelope, ingested_at)
        if not record["source"].get("table"):
            record["source"]["table"] = table_name
        parsed.append(ParsedEvent(table_name=table_name, record=record))

    return parsed
