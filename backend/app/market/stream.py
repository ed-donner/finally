"""SSE streaming endpoint for live price updates."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from .cache import PriceCache

logger = logging.getLogger(__name__)

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",  # disable proxy buffering (nginx etc.)
}


def create_stream_router(
    price_cache: PriceCache,
    interval: float = 0.5,
    heartbeat: float = 15.0,
) -> APIRouter:
    """Build a fresh router exposing GET /api/stream/prices."""
    router = APIRouter(prefix="/api/stream", tags=["streaming"])

    @router.get("/prices")
    async def stream_prices(request: Request) -> StreamingResponse:
        client = request.client.host if request.client else "unknown"
        return StreamingResponse(
            generate_price_events(
                price_cache, request.is_disconnected, interval, heartbeat, client
            ),
            media_type="text/event-stream",
            headers=SSE_HEADERS,
        )

    return router


async def generate_price_events(
    price_cache: PriceCache,
    is_disconnected: Callable[[], Awaitable[bool]],
    interval: float = 0.5,
    heartbeat: float = 15.0,
    client: str = "unknown",
) -> AsyncGenerator[str, None]:
    """Yield SSE frames: a full price snapshot whenever the cache version changes."""
    logger.info("SSE client connected: %s", client)
    yield "retry: 1000\n\n"

    last_version = -1
    last_sent = time.monotonic()
    try:
        while not await is_disconnected():
            version, prices = price_cache.snapshot()
            now = time.monotonic()
            if version != last_version:
                last_version = version
                payload = json.dumps(
                    {t: u.to_dict() for t, u in prices.items()}, separators=(",", ":")
                )
                yield f"id: {version}\ndata: {payload}\n\n"
                last_sent = now
            elif now - last_sent >= heartbeat:
                yield ": keep-alive\n\n"
                last_sent = now
            await asyncio.sleep(interval)
    finally:  # runs on disconnect, cancellation (server shutdown) and errors
        logger.info("SSE client disconnected: %s", client)
