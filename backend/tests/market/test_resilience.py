"""Tests that the background loops and the stream survive errors and disconnects."""

import asyncio
from unittest.mock import patch

import pytest

from app.market import PriceCache, create_market_data_source, create_stream_router
from app.market.massive_client import MassiveDataSource
from app.market.seed_prices import SEED_PRICES
from app.market.simulator import GBMSimulator, SimulatorDataSource
from app.market.stream import _generate_events


async def _wait_for(condition, timeout: float = 2.0) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.005)


async def test_simulator_loop_survives_a_failing_step():
    cache = PriceCache()
    source = SimulatorDataSource(cache, update_interval=0.01)
    real_step = GBMSimulator.step
    calls = 0

    def flaky_step(self):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")
        return real_step(self)

    with patch.object(GBMSimulator, "step", flaky_step):
        await source.start(["AAPL"])
        seeded = cache.version
        await _wait_for(lambda: cache.version > seeded)
        await source.stop()
    assert calls >= 2


async def test_massive_loop_keeps_polling_after_errors():
    source = MassiveDataSource("key", PriceCache(), poll_interval=0.01)
    calls = 0

    def failing_fetch(client, tickers):
        nonlocal calls
        calls += 1
        raise ConnectionError("network down")

    with patch.object(source, "_fetch_snapshots", failing_fetch):
        await source.start(["AAPL"])
        await _wait_for(lambda: calls >= 3)
        await source.stop()


def test_default_tickers_have_a_valid_correlation_matrix():
    prices = GBMSimulator(list(SEED_PRICES)).step()
    assert set(prices) == set(SEED_PRICES)


def test_duplicate_start_tickers_are_tracked_once():
    assert GBMSimulator(["AAPL", "AAPL"]).get_tickers() == ["AAPL"]


@pytest.mark.parametrize(("value", "expected"), [(None, 15.0), ("", 15.0), ("2.5", 2.5)])
def test_poll_interval_setting(monkeypatch, value, expected):
    monkeypatch.setenv("MASSIVE_API_KEY", "key")
    monkeypatch.delenv("MASSIVE_POLL_INTERVAL", raising=False)
    if value is not None:
        monkeypatch.setenv("MASSIVE_POLL_INTERVAL", value)
    assert create_market_data_source(PriceCache())._interval == expected


def test_invalid_poll_interval_fails_at_startup(monkeypatch):
    monkeypatch.setenv("MASSIVE_API_KEY", "key")
    monkeypatch.setenv("MASSIVE_POLL_INTERVAL", "fast")
    with pytest.raises(ValueError):
        create_market_data_source(PriceCache())


class DisconnectedRequest:
    client = None

    async def is_disconnected(self):
        return True


async def test_stream_ends_when_client_disconnects():
    events = [e async for e in _generate_events(PriceCache(), DisconnectedRequest())]
    assert events == ["retry: 1000\n\n"]


async def test_stream_response_headers():
    endpoint = create_stream_router(PriceCache()).routes[0].endpoint
    response = await endpoint(DisconnectedRequest())
    assert response.media_type == "text/event-stream"
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
