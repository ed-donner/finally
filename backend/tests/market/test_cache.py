"""Tests for PriceCache."""

import threading

import pytest

from app.market.cache import PriceCache


class TestPriceCache:
    """Unit tests for the PriceCache."""

    def test_update_and_get(self):
        """Test updating and getting a price."""
        cache = PriceCache()
        update = cache.update("AAPL", 190.50)
        assert update.ticker == "AAPL"
        assert update.price == 190.50
        assert cache.get("AAPL") == update

    def test_first_update_is_flat(self):
        """Test that the first update has flat direction."""
        cache = PriceCache()
        update = cache.update("AAPL", 190.50)
        assert update.direction == "flat"
        assert update.previous_price == 190.50

    def test_direction_up(self):
        """Test price update with upward direction."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        update = cache.update("AAPL", 191.00)
        assert update.direction == "up"
        assert update.change == 1.00

    def test_direction_down(self):
        """Test price update with downward direction."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        update = cache.update("AAPL", 189.00)
        assert update.direction == "down"
        assert update.change == -1.00

    def test_remove(self):
        """Test removing a ticker from cache."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        cache.remove("AAPL")
        assert cache.get("AAPL") is None

    def test_remove_nonexistent(self):
        """Test removing a ticker that doesn't exist."""
        cache = PriceCache()
        cache.remove("AAPL")  # Should not raise

    def test_get_all(self):
        """Test getting all prices."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        cache.update("GOOGL", 175.00)
        all_prices = cache.get_all()
        assert set(all_prices.keys()) == {"AAPL", "GOOGL"}

    def test_version_increments(self):
        """Test that version counter increments."""
        cache = PriceCache()
        v0 = cache.version
        cache.update("AAPL", 190.00)
        assert cache.version == v0 + 1
        cache.update("AAPL", 191.00)
        assert cache.version == v0 + 2

    def test_get_price_convenience(self):
        """Test the convenience get_price method."""
        cache = PriceCache()
        cache.update("AAPL", 190.50)
        assert cache.get_price("AAPL") == 190.50
        assert cache.get_price("NOPE") is None

    def test_len(self):
        """Test __len__ method."""
        cache = PriceCache()
        assert len(cache) == 0
        cache.update("AAPL", 190.00)
        assert len(cache) == 1
        cache.update("GOOGL", 175.00)
        assert len(cache) == 2

    def test_contains(self):
        """Test __contains__ method."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        assert "AAPL" in cache
        assert "GOOGL" not in cache

    def test_custom_timestamp(self):
        """Test updating with a custom timestamp."""
        cache = PriceCache()
        custom_ts = 1234567890.0
        update = cache.update("AAPL", 190.50, timestamp=custom_ts)
        assert update.timestamp == custom_ts

    def test_price_rounding(self):
        """Test that prices are rounded to 2 decimal places."""
        cache = PriceCache()
        update = cache.update("AAPL", 190.12345)
        assert update.price == 190.12


class TestPriceCacheV2:
    """session_open carry-over, validation, versioning on removal, snapshot()."""

    def test_session_open_carried_over(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0, session_open=190.0)
        update = cache.update("AAPL", 191.0)
        assert update.session_open == 190.0
        assert update.day_change == 1.0

    def test_session_open_can_be_replaced(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0, session_open=190.0)
        assert cache.update("AAPL", 191.0, session_open=185.0).session_open == 185.0

    @pytest.mark.parametrize("bad", [0, -1.0, float("nan"), float("inf")])
    def test_rejects_invalid_price(self, bad):
        with pytest.raises(ValueError):
            PriceCache().update("AAPL", bad)

    def test_zero_timestamp_is_kept(self):
        assert PriceCache().update("AAPL", 190.0, timestamp=0.0).timestamp == 0.0

    def test_remove_bumps_version(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        version = cache.version
        cache.remove("AAPL")
        assert cache.version == version + 1

    def test_remove_absent_does_not_bump_version(self):
        cache = PriceCache()
        cache.remove("AAPL")
        assert cache.version == 0

    def test_snapshot_returns_version_and_copy(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        version, prices = cache.snapshot()
        assert version == 1 and set(prices) == {"AAPL"}
        prices.clear()
        assert "AAPL" in cache

    def test_concurrent_writers(self):
        cache = PriceCache()

        def writer(ticker):
            for i in range(1000):
                cache.update(ticker, 100.0 + i)

        threads = [threading.Thread(target=writer, args=(f"T{n}",)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert cache.version == 8000
        assert len(cache) == 8
