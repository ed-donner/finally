"""Tests for the SSE stream."""

import json
from types import SimpleNamespace

from app.market import PriceCache, create_stream_router
from app.market.stream import _generate_events


class FakeRequest:
    """Reports a disconnect after `checks` loop iterations."""

    client = SimpleNamespace(host="test")

    def __init__(self, checks: int) -> None:
        self.checks = checks

    async def is_disconnected(self) -> bool:
        self.checks -= 1
        return self.checks < 0


def parse(event: str) -> dict:
    assert event.startswith("data: ") and event.endswith("\n\n")
    return json.loads(event.removeprefix("data: "))


class TestStream:
    async def test_sends_retry_then_all_prices(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0, previous_close=190.0)
        cache.update("AAPL", 191.9)
        events = [e async for e in _generate_events(cache, FakeRequest(1), interval=0)]

        assert events[0] == "retry: 1000\n\n"
        aapl = parse(events[1])["AAPL"]
        assert (aapl["price"], aapl["direction"], aapl["day_change_percent"]) == (191.9, "up", 1.0)

    async def test_unchanged_cache_sends_nothing_more(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        events = [e async for e in _generate_events(cache, FakeRequest(5), interval=0)]
        assert len(events) == 2  # retry + one snapshot

    async def test_removing_last_ticker_sends_empty_object(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        stream = _generate_events(cache, FakeRequest(5), interval=0)
        await anext(stream)
        assert "AAPL" in parse(await anext(stream))

        cache.remove("AAPL")
        assert parse(await anext(stream)) == {}

    def test_each_router_is_independent(self):
        first = create_stream_router(PriceCache())
        second = create_stream_router(PriceCache())
        assert first is not second
        assert len(second.routes) == 1
