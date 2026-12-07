"""Tests for session_open / session_change_percent and ticker validation."""

from unittest.mock import MagicMock

import pytest

from app.market.cache import PriceCache
from app.market.massive_client import MassiveDataSource
from app.market.models import PriceUpdate
from app.market.seed_prices import (
    CORRELATION_GROUPS,
    SEED_PRICES,
    TICKER_PARAMS,
    is_supported_ticker,
)


class TestPriceUpdateSession:
    def test_session_open_defaults_to_price(self):
        u = PriceUpdate(ticker="AAPL", price=190.0, previous_price=189.0)
        assert u.session_open == 190.0
        assert u.session_change_percent == 0.0

    def test_session_change_percent(self):
        u = PriceUpdate(ticker="AAPL", price=190.5, previous_price=190.42, session_open=190.0)
        assert u.session_change_percent == 0.2632

    def test_to_dict_includes_session_fields(self):
        u = PriceUpdate(ticker="AAPL", price=190.5, previous_price=190.0, session_open=190.0)
        d = u.to_dict()
        assert d["session_open"] == 190.0
        assert d["session_change_percent"] == 0.2632


class TestCacheSessionOpen:
    def test_first_price_is_session_open(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        cache.update("AAPL", 191.0)
        u = cache.get("AAPL")
        assert u.session_open == 190.0
        assert u.session_change_percent == round(1 / 190 * 100, 4)

    def test_explicit_session_open_overrides(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0, session_open=180.0)
        cache.update("AAPL", 191.0)
        assert cache.get("AAPL").session_open == 180.0

    def test_session_open_resets_after_remove(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        cache.remove("AAPL")
        cache.update("AAPL", 200.0)
        assert cache.get("AAPL").session_open == 200.0


class TestSeedUniverse:
    def test_universe_size(self):
        assert 50 <= len(SEED_PRICES) <= 100

    def test_every_ticker_has_params_and_group(self):
        grouped = set().union(*CORRELATION_GROUPS.values())
        for ticker in SEED_PRICES:
            assert ticker in TICKER_PARAMS, ticker
            assert ticker in grouped, ticker

    def test_defaults_present(self):
        for t in ["AAPL", "GOOGL", "MSFT", "AMZN", "TSLA", "NVDA", "META", "JPM", "V", "NFLX"]:
            assert t in SEED_PRICES

    def test_is_supported_ticker(self):
        assert is_supported_ticker("AAPL")
        assert not is_supported_ticker("APPL")


@pytest.mark.asyncio
class TestMassiveSessionAndValidation:
    async def test_prev_day_close_used_as_session_open(self):
        cache = PriceCache()
        source = MassiveDataSource(api_key="k", price_cache=cache)
        source._tickers = ["AAPL"]
        source._client = MagicMock()
        snap = MagicMock()
        snap.ticker = "AAPL"
        snap.last_trade.price = 190.0
        snap.last_trade.timestamp = 1707580800000
        snap.prev_day.close = 185.0
        source._client.get_snapshot_all.return_value = [snap]
        await source._poll_once()
        assert cache.get("AAPL").session_open == 185.0

    async def test_validate_ticker(self):
        source = MassiveDataSource(api_key="k", price_cache=PriceCache())
        source._client = MagicMock()
        source._client.get_snapshot_ticker.return_value = MagicMock()
        assert await source.validate_ticker("PYPL") is True
        source._client.get_snapshot_ticker.side_effect = Exception("not found")
        assert await source.validate_ticker("ZZZZ") is False
