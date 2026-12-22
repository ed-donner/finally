"""SSE generator tests."""

import json
from unittest.mock import AsyncMock, MagicMock

from app.market import PriceCache, create_stream_router
from app.market.stream import _generate_events


def _request():
    return MagicMock(is_disconnected=AsyncMock(return_value=False))


def _data(event: str) -> dict:
    return json.loads(event.removeprefix("data: "))


async def test_sends_prices_then_removal():
    cache = PriceCache()
    cache.update("AAPL", 190.0, previous_close=189.0)
    events = _generate_events(cache, _request(), interval=0.001)
    assert await anext(events) == "retry: 1000\n\n"
    assert _data(await anext(events))["AAPL"]["day_change"] == 1.0
    cache.remove("AAPL")
    assert _data(await anext(events)) == {}
    await events.aclose()


async def test_heartbeat_when_idle():
    events = _generate_events(PriceCache(), _request(), interval=0.001, heartbeat=0.01)
    await anext(events)  # retry
    await anext(events)  # initial (empty) map
    assert await anext(events) == ": keep-alive\n\n"
    await events.aclose()


async def test_stops_on_disconnect():
    request = MagicMock(is_disconnected=AsyncMock(return_value=True))
    assert [e async for e in _generate_events(PriceCache(), request)] == ["retry: 1000\n\n"]


def test_each_router_is_independent():
    assert len(create_stream_router(PriceCache()).routes) == 1
    assert len(create_stream_router(PriceCache()).routes) == 1
