"""Daily change, normalization, tracking and lifecycle behavior."""

import pytest

from app.market import PriceCache, normalize_ticker, sync_tracked_tickers
from app.market.factory import create_market_data_source
from app.market.simulator import SimulatorDataSource, seed_price


def test_previous_close_is_carried_forward():
    cache = PriceCache()
    cache.update("AAPL", 100.0, previous_close=100.0)
    update = cache.update("AAPL", 103.0)
    assert (update.day_change, update.day_change_percent) == (3.0, 3.0)


def test_remove_bumps_version_only_when_present():
    cache = PriceCache()
    cache.update("AAPL", 100.0)
    cache.remove("AAPL")
    cache.remove("AAPL")
    assert cache.version == 2


def test_normalize_ticker():
    assert normalize_ticker(" brk.b ") == "BRK.B"
    for bad in ("", "   ", "1ABC", "A B", "AAPL,V", "TOOLONGTICKER"):
        with pytest.raises(ValueError):
            normalize_ticker(bad)


def test_unknown_seed_price_is_stable():
    assert seed_price("PYPL") == seed_price("PYPL")
    assert 50 <= seed_price("PYPL") <= 300


async def test_sync_keeps_exactly_the_wanted_set():
    cache = PriceCache()
    source = SimulatorDataSource(cache)
    await source.start(["AAPL", "GOOGL"])
    await sync_tracked_tickers(source, {"AAPL", "PYPL"})
    assert set(source.get_tickers()) == set(cache.get_all()) == {"AAPL", "PYPL"}
    with pytest.raises(RuntimeError):
        await source.start(["AAPL"])
    await source.stop()


def test_factory_poll_interval(monkeypatch):
    monkeypatch.setenv("MASSIVE_API_KEY", "k")
    monkeypatch.setenv("MASSIVE_POLL_INTERVAL", "5")
    assert create_market_data_source(PriceCache())._interval == 5
