"""Tests for the SSE generator and router."""

import json
from types import SimpleNamespace
from unittest.mock import patch

from app.market import PriceCache, create_stream_router
from app.market.stream import _generate_events


class FakeRequest:
    client = SimpleNamespace(host="test")

    async def is_disconnected(self):
        return False


def _parse(event: str) -> dict:
    assert event.startswith("data: ") and event.endswith("\n\n")
    return json.loads(event[6:])


async def test_sends_retry_then_prices_then_removal():
    cache = PriceCache()
    cache.update("AAPL", 190.0)
    events = _generate_events(cache, FakeRequest(), interval=0.01)

    assert await anext(events) == "retry: 1000\n\n"
    assert _parse(await anext(events))["AAPL"]["price"] == 190.0
    cache.update("AAPL", 191.0)
    assert _parse(await anext(events))["AAPL"]["direction"] == "up"
    cache.remove("AAPL")
    assert _parse(await anext(events)) == {}
    await events.aclose()


async def test_keepalive_when_idle():
    with patch("app.market.stream.KEEPALIVE_SECONDS", 0.02):
        events = _generate_events(PriceCache(), FakeRequest(), interval=0.01)
        await anext(events)  # retry
        await anext(events)  # initial (empty) snapshot
        assert await anext(events) == ": keep-alive\n\n"
        await events.aclose()


def test_each_router_is_independent():
    assert len(create_stream_router(PriceCache()).routes) == 1
    assert len(create_stream_router(PriceCache()).routes) == 1
