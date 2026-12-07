"""End-to-end FastAPI endpoint tests for /events, /flush, and /health."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from volume_batcher.app import create_app
from volume_batcher.config import BatcherSettings


def test_events_flush_and_health_flow(tmp_path: Path) -> None:
    settings = BatcherSettings(
        sink_backend="local",
        local_volume_dir=str(tmp_path),
        max_events=10,
        flush_seconds=60.0,
    )
    app = create_app(settings=settings)

    with TestClient(app) as client:
        # POST an INSERT on companies and a 10-K/A UPDATE on filings
        resp1 = client.post(
            "/events",
            json={
                "op": "c",
                "ts_ms": 1733400000001,
                "source": {"schema": "sec_raw", "table": "companies", "lsn": 100},
                "before": None,
                "after": {"cik": "0000200406", "ticker": "JNJ"},
            },
        )
        assert resp1.status_code == 202
        assert resp1.json()["accepted"] == 1

        resp2 = client.post(
            "/events",
            json={
                "op": "u",
                "ts_ms": 1733400000002,
                "source": {"schema": "sec_raw", "table": "filings", "lsn": 101},
                "before": {"accession_number": "acc-1", "status": "filed"},
                "after": {"accession_number": "acc-1", "status": "restated"},
            },
        )
        assert resp2.status_code == 202

        # Tombstone should be accepted cleanly without buffering
        tomb = client.post("/events", content=b"null")
        assert tomb.status_code == 202
        assert tomb.json()["accepted"] == 0

        # Invalid JSON returns 400
        bad = client.post("/events", content=b"not-json")
        assert bad.status_code == 400

        # Manual flush lands both tables into separate JSONL files
        flushed = client.post("/flush")
        assert flushed.status_code == 200
        body = flushed.json()
        assert body["flushed_files"] == 2
        assert body["flushed_events"] == 2

        for path_str in body["paths"]:
            p = Path(path_str)
            assert p.exists()
            rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()]
            assert len(rows) == 1

        health = client.get("/health")
        assert health.status_code == 200
        stats = health.json()
        assert stats["status"] == "ok"
        assert stats["sink_backend"] == "local"
        assert stats["buffered_events"] == 0
        assert stats["total_received"] == 2
        assert stats["total_flushed_events"] == 2
        assert stats["total_flushed_files"] == 2
