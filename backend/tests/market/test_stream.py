"""Tests for the SSE price stream."""

import asyncio
import json

import pytest
from fastapi import FastAPI

from app.market.cache import PriceCache
from app.market.stream import create_stream_router, generate_price_events


def _disconnect_after(turns: int):
    """is_disconnected() stub: connected for `turns` loop iterations, then gone."""
    answers = iter([False] * turns + [True])

    async def is_disconnected() -> bool:
        return next(answers)

    return is_disconnected


async def _collect(cache, turns, **kwargs):
    kwargs.setdefault("interval", 0)
    return [f async for f in generate_price_events(cache, _disconnect_after(turns), **kwargs)]


def _data(frame: str) -> dict:
    return json.loads(frame.split("data: ", 1)[1])


@pytest.mark.asyncio
class TestGeneratePriceEvents:
    async def test_first_frame_is_retry(self):
        frames = await _collect(PriceCache(), 0)
        assert frames == ["retry: 1000\n\n"]

    async def test_snapshot_frame_with_id(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0, session_open=190.0)
        frames = await _collect(cache, 1)
        assert frames[1].startswith("id: 1\ndata: ")
        assert frames[1].endswith("\n\n")
        assert _data(frames[1])["AAPL"]["price"] == 190.0
        assert _data(frames[1])["AAPL"]["day_change_percent"] == 0.0

    async def test_no_duplicate_frame_when_unchanged(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        frames = await _collect(cache, 3)
        assert len(frames) == 2

    async def test_empty_cache_sends_empty_snapshot(self):
        frames = await _collect(PriceCache(), 1)
        assert _data(frames[1]) == {}

    async def test_keepalive_when_idle(self):
        frames = await _collect(PriceCache(), 3, heartbeat=0)
        assert ": keep-alive\n\n" in frames

    async def test_new_frame_after_update_and_removal(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        answers = iter([False, False, False, True])
        frames = []

        async def is_disconnected():
            return next(answers)

        async for frame in generate_price_events(cache, is_disconnected, interval=0):
            frames.append(frame)
            if len(frames) == 2:
                cache.update("MSFT", 420.0)
            elif len(frames) == 3:
                cache.remove("AAPL")
        assert set(_data(frames[2])) == {"AAPL", "MSFT"}
        assert set(_data(frames[3])) == {"MSFT"}

    async def test_cancellation_propagates(self):
        async def never_disconnected():
            return False

        gen = generate_price_events(PriceCache(), never_disconnected, interval=10)
        await gen.__anext__()  # retry frame
        await gen.__anext__()  # first (empty) snapshot
        task = asyncio.ensure_future(gen.__anext__())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


class TestStreamRouter:
    def test_routers_are_independent(self):
        r1, r2 = create_stream_router(PriceCache()), create_stream_router(PriceCache())
        assert len(r1.routes) == len(r2.routes) == 1

    def test_mounted_at_api_stream_prices(self):
        app = FastAPI()
        app.include_router(create_stream_router(PriceCache()))
        routes = [r for r in app.routes if getattr(r, "path", "") == "/api/stream/prices"]
        assert len(routes) == 1
        assert routes[0].methods == {"GET"}
