"""Integration tests for SimulatorDataSource."""

import asyncio

import pytest

from app.market.cache import PriceCache
from app.market.simulator import GBMSimulator, SimulatorDataSource


@pytest.mark.asyncio
class TestSimulatorDataSource:
    """Integration tests for the SimulatorDataSource."""

    async def test_start_populates_cache(self):
        """Test that start() immediately populates the cache."""
        cache = PriceCache()
        source = SimulatorDataSource(price_cache=cache, update_interval=0.1)
        await source.start(["AAPL", "GOOGL"])

        # Cache should have seed prices immediately (before first loop tick)
        assert cache.get("AAPL") is not None
        assert cache.get("GOOGL") is not None

        await source.stop()

    async def test_prices_update_over_time(self):
        """Test that prices are updated periodically."""
        cache = PriceCache()
        source = SimulatorDataSource(price_cache=cache, update_interval=0.05)
        await source.start(["AAPL"])

        initial_version = cache.version
        await asyncio.sleep(0.3)  # Several update cycles

        # Version should have incremented (prices updated)
        assert cache.version > initial_version

        await source.stop()

    async def test_stop_is_clean(self):
        """Test that stop() is clean and idempotent."""
        cache = PriceCache()
        source = SimulatorDataSource(price_cache=cache, update_interval=0.1)
        await source.start(["AAPL"])
        await source.stop()
        # Double stop should not raise
        await source.stop()

    async def test_add_ticker(self):
        """Test adding a ticker dynamically."""
        cache = PriceCache()
        source = SimulatorDataSource(price_cache=cache, update_interval=0.1)
        await source.start(["AAPL"])

        await source.add_ticker("TSLA")
        assert "TSLA" in source.get_tickers()
        assert cache.get("TSLA") is not None

        await source.stop()

    async def test_remove_ticker(self):
        """Test removing a ticker."""
        cache = PriceCache()
        source = SimulatorDataSource(price_cache=cache, update_interval=0.1)
        await source.start(["AAPL", "TSLA"])

        await source.remove_ticker("TSLA")
        assert "TSLA" not in source.get_tickers()
        assert cache.get("TSLA") is None

        await source.stop()

    async def test_get_tickers(self):
        """Test getting the list of active tickers."""
        cache = PriceCache()
        source = SimulatorDataSource(price_cache=cache, update_interval=0.1)
        await source.start(["AAPL", "GOOGL"])

        tickers = source.get_tickers()
        assert set(tickers) == {"AAPL", "GOOGL"}

        await source.stop()

    async def test_empty_start(self):
        """Test starting with no tickers."""
        cache = PriceCache()
        source = SimulatorDataSource(price_cache=cache, update_interval=0.1)
        await source.start([])

        assert len(cache) == 0
        assert source.get_tickers() == []

        await source.stop()

    async def test_exception_resilience(self):
        """Test that simulator continues running after errors."""
        cache = PriceCache()
        source = SimulatorDataSource(price_cache=cache, update_interval=0.05)

        # Start with a valid ticker
        await source.start(["AAPL"])

        # Wait for some updates
        await asyncio.sleep(0.15)

        # Task should still be running
        assert source._task is not None
        assert not source._task.done()

        await source.stop()

    async def test_custom_update_interval(self):
        """Test using a custom update interval."""
        cache = PriceCache()
        source = SimulatorDataSource(price_cache=cache, update_interval=0.01)
        await source.start(["AAPL"])

        initial_version = cache.version
        await asyncio.sleep(0.05)  # Should get ~5 updates

        # Should have multiple updates with fast interval
        assert cache.version > initial_version + 2

        await source.stop()

    async def test_custom_event_probability(self):
        """Test creating source with custom event probability."""
        cache = PriceCache()
        # Very high event probability for testing
        source = SimulatorDataSource(
            price_cache=cache, update_interval=0.1, event_probability=1.0
        )
        await source.start(["AAPL"])

        # Just verify it starts and stops cleanly
        await asyncio.sleep(0.2)
        await source.stop()


@pytest.mark.asyncio
class TestSimulatorDataSourceV2:
    """session_open seeding, normalization, guards, dt derivation."""

    async def test_start_sets_session_open(self):
        cache = PriceCache()
        source = SimulatorDataSource(cache, update_interval=10)
        await source.start(["AAPL"])
        update = cache.get("AAPL")
        assert update.session_open == 190.0
        assert update.day_change == 0.0
        await source.stop()

    async def test_tickers_normalized_and_deduped(self):
        source = SimulatorDataSource(PriceCache(), update_interval=10)
        await source.start(["aapl", " AAPL ", "msft"])
        assert source.get_tickers() == ["AAPL", "MSFT"]
        await source.add_ticker(" tsla")
        assert "TSLA" in source.get_tickers()
        await source.remove_ticker("tsla")
        assert "TSLA" not in source.get_tickers()
        await source.stop()

    async def test_double_start_raises(self):
        source = SimulatorDataSource(PriceCache(), update_interval=10)
        await source.start(["AAPL"])
        with pytest.raises(RuntimeError):
            await source.start(["AAPL"])
        await source.stop()

    async def test_add_before_start_raises(self):
        with pytest.raises(RuntimeError):
            await SimulatorDataSource(PriceCache()).add_ticker("AAPL")

    async def test_add_existing_keeps_session_open(self):
        cache = PriceCache()
        source = SimulatorDataSource(cache, update_interval=10)
        await source.start(["AAPL"])
        cache.update("AAPL", 200.0)
        version = cache.version
        await source.add_ticker("AAPL")  # no-op: must not reseed
        assert cache.version == version
        assert cache.get("AAPL").price == 200.0
        await source.stop()

    async def test_dt_follows_update_interval(self):
        source = SimulatorDataSource(PriceCache(), update_interval=2.0)
        await source.start(["AAPL"])
        assert source._sim._dt == pytest.approx(2.0 / GBMSimulator.TRADING_SECONDS_PER_YEAR)
        await source.stop()

    async def test_seed_makes_runs_reproducible(self):
        results = []
        for _ in range(2):
            source = SimulatorDataSource(PriceCache(), update_interval=10, seed=11)
            await source.start(["AAPL", "MSFT"])
            results.append([source._sim.step() for _ in range(50)])
            await source.stop()
        assert results[0] == results[1]

    async def test_no_writes_after_stop(self):
        cache = PriceCache()
        source = SimulatorDataSource(cache, update_interval=0.01)
        await source.start(["AAPL"])
        await asyncio.sleep(0.05)
        await source.stop()
        version = cache.version
        await asyncio.sleep(0.05)
        assert cache.version == version
