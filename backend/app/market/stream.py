"""SSE streaming endpoint for live price updates."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from .cache import PriceCache

logger = logging.getLogger(__name__)


def create_stream_router(price_cache: PriceCache) -> APIRouter:
    """Create the SSE router bound to a price cache (no globals)."""
    router = APIRouter(prefix="/api/stream", tags=["streaming"])

    @router.get("/prices")
    async def stream_prices(request: Request) -> StreamingResponse:
        """Stream every tracked price as one JSON object keyed by ticker."""
        return StreamingResponse(
            _generate_events(price_cache, request),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",  # Disable nginx buffering if proxied
            },
        )

    return router


async def _generate_events(
    price_cache: PriceCache,
    request: Request,
    interval: float = 0.5,
    heartbeat: float = 15.0,
) -> AsyncGenerator[str, None]:
    """Yield a full price map whenever the cache changes, until disconnect."""
    yield "retry: 1000\n\n"  # Browser reconnects 1s after a drop

    last_version = -1
    last_sent = time.monotonic()
    while not await request.is_disconnected():
        version, prices = price_cache.snapshot()
        if version != last_version:
            last_version = version
            last_sent = time.monotonic()
            payload = json.dumps({t: u.to_dict() for t, u in prices.items()})
            yield f"data: {payload}\n\n"
        elif time.monotonic() - last_sent >= heartbeat:
            last_sent = time.monotonic()
            yield ": keep-alive\n\n"  # Comment line, ignored by EventSource
        await asyncio.sleep(interval)
    logger.info("SSE client disconnected")
