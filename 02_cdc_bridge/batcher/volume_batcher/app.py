"""FastAPI application receiving Debezium HTTP CDC envelopes and flushing JSONL batches."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, status

from volume_batcher.buffer import MicroBatchBuffer
from volume_batcher.config import BatcherSettings, load_settings
from volume_batcher.parser import parse_debezium_request
from volume_batcher.sinks import EventSink, build_sink

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
logger = logging.getLogger("volume_batcher")


async def _periodic_flusher(buffer: MicroBatchBuffer, interval_seconds: float) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            results = await buffer.flush_all()
            if results:
                logger.info(
                    "Periodic flush landed %d file(s): %s",
                    len(results),
                    [(r.table_name, r.event_count) for r in results],
                )
        except Exception:
            # Error already logged and failed batch retained inside MicroBatchBuffer.
            continue


def create_app(
    settings: BatcherSettings | None = None,
    sink: EventSink | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    resolved_sink = sink or build_sink(cfg)
    buffer = MicroBatchBuffer(sink=resolved_sink, max_events=cfg.max_events)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Starting volume-batcher (sink=%s, target=%s, max_events=%d, flush_seconds=%.1fs)",
            resolved_sink.backend_name,
            resolved_sink.target_root,
            cfg.max_events,
            cfg.flush_seconds,
        )
        flusher_task = asyncio.create_task(_periodic_flusher(buffer, cfg.flush_seconds))
        try:
            yield
        finally:
            flusher_task.cancel()
            with suppress(asyncio.CancelledError):
                await flusher_task
            try:
                final_results = await buffer.flush_all()
                if final_results:
                    logger.info(
                        "Shutdown drain flushed %d file(s).", len(final_results)
                    )
            except Exception:
                logger.exception("Error draining buffered CDC events during shutdown.")

    app = FastAPI(
        title="EDGAR CDC Volume Batcher",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.buffer = buffer

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return await buffer.stats()

    @app.post("/events", status_code=status.HTTP_202_ACCEPTED)
    async def receive_events(request: Request, response: Response) -> dict[str, Any]:
        raw_body = await request.body()
        content_length = request.headers.get("content-length")
        if not raw_body and content_length and content_length.isdigit() and int(content_length) > 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Empty request body received despite Content-Length={content_length}.",
            )
        try:
            events = parse_debezium_request(raw_body, request.headers)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        if not events:
            response.status_code = status.HTTP_202_ACCEPTED
            return {"accepted": 0, "flushed_files": 0}

        try:
            flushed = await buffer.add_events(events)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Sink upload failed; batch retained in buffer: {exc}",
            ) from exc

        return {
            "accepted": len(events),
            "flushed_files": len(flushed),
            "paths": [r.path for r in flushed],
        }

    @app.post("/flush")
    async def flush_now() -> dict[str, Any]:
        try:
            flushed = await buffer.flush_all()
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Manual flush failed; batch retained in buffer: {exc}",
            ) from exc

        return {
            "flushed_files": len(flushed),
            "flushed_events": sum(r.event_count for r in flushed),
            "paths": [r.path for r in flushed],
        }

    return app


def get_app() -> FastAPI:
    """ASGI factory entrypoint for `uvicorn --factory volume_batcher.app:get_app`."""
    return create_app()
