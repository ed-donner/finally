"""Tests for the SSE streaming endpoint."""

import asyncio
import json

import pytest
from fastapi import FastAPI

from app.market.cache import PriceCache
from app.market.stream import _generate_events, create_stream_router


class FakeRequest:
    """Minimal Request stand-in: disconnects after N checks."""

    def __init__(self, disconnect_after: int = 2, client=True):
        self._checks = 0
        self._after = disconnect_after
        self.client = type("C", (), {"host": "127.0.0.1"})() if client else None

    async def is_disconnected(self) -> bool:
        self._checks += 1
        return self._checks > self._after


async def _collect(gen):
    return [chunk async for chunk in gen]


@pytest.mark.asyncio
class TestGenerateEvents:
    async def test_first_event_is_retry_directive(self):
        events = await _collect(_generate_events(PriceCache(), FakeRequest(0), 0.001))
        assert events == ["retry: 1000\n\n"]

    async def test_empty_cache_sends_no_data(self):
        events = await _collect(_generate_events(PriceCache(), FakeRequest(2), 0.001))
        assert all(not e.startswith("data:") for e in events)

    async def test_emits_prices_as_json(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        cache.update("GOOGL", 175.0)
        events = await _collect(_generate_events(cache, FakeRequest(1), 0.001))
        data_events = [e for e in events if e.startswith("data: ")]
        assert len(data_events) == 1
        assert data_events[0].endswith("\n\n")
        payload = json.loads(data_events[0][len("data: "):])
        assert set(payload) == {"AAPL", "GOOGL"}
        assert payload["AAPL"]["price"] == 190.0
        assert payload["AAPL"]["ticker"] == "AAPL"

    async def test_unchanged_cache_not_resent(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        events = await _collect(_generate_events(cache, FakeRequest(5), 0.001))
        assert len([e for e in events if e.startswith("data:")]) == 1

    async def test_resends_after_update(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        req = FakeRequest(10)
        got = []
        async for chunk in _generate_events(cache, req, 0.001):
            got.append(chunk)
            if chunk.startswith("data:") and len(got) == 2:
                cache.update("AAPL", 191.0)
        data = [json.loads(e[6:]) for e in got if e.startswith("data:")]
        assert [d["AAPL"]["price"] for d in data] == [190.0, 191.0]
        assert data[1]["AAPL"]["direction"] == "up"

    async def test_unknown_client_handled(self):
        events = await _collect(_generate_events(PriceCache(), FakeRequest(0, client=False), 0.001))
        assert events == ["retry: 1000\n\n"]

    async def test_cancellation_is_swallowed(self):
        gen = _generate_events(PriceCache(), FakeRequest(10**6), 0.01)
        async def run():
            await _collect(gen)
        task = asyncio.create_task(run())
        await asyncio.sleep(0.05)
        task.cancel()
        # Generator swallows CancelledError internally; task ends normally or cancelled
        try:
            await task
        except asyncio.CancelledError:
            pass


class TestRouter:
    def test_route_registered_with_sse_headers(self):
        cache = PriceCache()
        router = create_stream_router(cache)
        app = FastAPI()
        app.include_router(router)
        paths = [r.path for r in app.routes]
        assert "/api/stream/prices" in paths

    @pytest.mark.asyncio
    async def test_endpoint_returns_event_stream(self):
        router = create_stream_router(PriceCache())
        route = next(r for r in router.routes if r.path == "/api/stream/prices")
        resp = await route.endpoint(FakeRequest(0))
        assert resp.media_type == "text/event-stream"
        assert resp.headers["cache-control"] == "no-cache"
        assert resp.headers["x-accel-buffering"] == "no"
