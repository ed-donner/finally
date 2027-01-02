"""Tests for the daily-change baseline and removal versioning."""

from app.market import PriceCache
from app.market.simulator import SimulatorDataSource


def test_first_price_is_the_default_baseline():
    cache = PriceCache()
    cache.update("AAPL", 100.0)
    cache.update("AAPL", 101.0)
    update = cache.update("AAPL", 102.0)
    assert update.change_percent == 0.9901  # vs. previous tick
    assert update.day_change_percent == 2.0  # vs. baseline


def test_explicit_baseline_wins_and_persists():
    cache = PriceCache()
    cache.update("AAPL", 110.0, reference_price=100.0)
    assert cache.update("AAPL", 120.0).day_change_percent == 20.0


def test_remove_bumps_version_only_when_present():
    cache = PriceCache()
    cache.update("AAPL", 100.0)
    before = cache.version
    cache.remove("NOPE")
    assert cache.version == before
    cache.remove("AAPL")
    assert cache.version == before + 1


async def test_simulator_normalizes_tickers():
    cache = PriceCache()
    source = SimulatorDataSource(cache)
    await source.start(["aapl"])
    await source.add_ticker(" pypl ")
    assert source.get_tickers() == ["AAPL", "PYPL"]
    await source.remove_ticker("pypl")
    assert "PYPL" not in cache
    await source.stop()
