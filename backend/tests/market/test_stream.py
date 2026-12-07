"""Tests for the SSE event generator."""

import asyncio
import json

import pytest

from app.market.cache import PriceCache
from app.market.stream import _generate_events


class FakeRequest:
    client = None

    def __init__(self):
        self.disconnected = False

    async def is_disconnected(self):
        return self.disconnected


async def _take(gen, n, timeout=2.0):
    out = []
    async def run():
        async for item in gen:
            out.append(item)
            if len(out) >= n:
                return
    await asyncio.wait_for(run(), timeout)
    return out


@pytest.mark.asyncio
class TestStream:
    async def test_retry_first_then_map_of_all_tickers(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        cache.update("GOOGL", 175.0)
        gen = _generate_events(cache, FakeRequest(), interval=0.01)
        events = await _take(gen, 2)
        assert events[0] == "retry: 1000\n\n"
        assert events[1].startswith("data: ")
        data = json.loads(events[1][len("data: "):])
        assert set(data) == {"AAPL", "GOOGL"}
        assert data["AAPL"]["session_open"] == 190.0
        await gen.aclose()

    async def test_no_event_without_change_then_keepalive(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        gen = _generate_events(cache, FakeRequest(), interval=0.01, keepalive=0.05)
        events = await _take(gen, 3)
        assert events[2] == ": keepalive\n\n"
        await gen.aclose()

    async def test_change_produces_new_event(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        gen = _generate_events(cache, FakeRequest(), interval=0.01, keepalive=10)
        await _take(gen, 2)
        cache.update("AAPL", 191.0)
        events = await _take(gen, 1)
        assert json.loads(events[0][6:])["AAPL"]["price"] == 191.0
        await gen.aclose()
