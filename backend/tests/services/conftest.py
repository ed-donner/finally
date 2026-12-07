"""Shared fixtures: temp DB, seeded PriceCache and a deterministic fake market source."""

import pytest

from app import db
from app.market import PriceCache
from app.market.seed_prices import SEED_PRICES, is_supported_ticker
from app.services import state

PRICES = {"AAPL": 190.0, "GOOGL": 175.0, "MSFT": 420.0, "NVDA": 800.0}


class FakeSource:
    """Market source stand-in: seeds known prices, no background task."""

    def __init__(self, cache: PriceCache):
        self.cache = cache
        self.tickers: list[str] = []

    async def start(self, tickers):
        for t in tickers:
            await self.add_ticker(t)

    async def stop(self):
        pass

    async def add_ticker(self, ticker):
        if ticker not in self.tickers:
            self.tickers.append(ticker)
            self.cache.update(ticker, PRICES.get(ticker, SEED_PRICES.get(ticker, 100.0)))

    async def remove_ticker(self, ticker):
        if ticker in self.tickers:
            self.tickers.remove(ticker)
        self.cache.remove(ticker)

    def get_tickers(self):
        return list(self.tickers)

    async def validate_ticker(self, ticker):
        return is_supported_ticker(ticker)


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    path = str(tmp_path / "test.db")
    monkeypatch.setenv("DB_PATH", path)
    db.init_db(path)
    return path


@pytest.fixture
def market(tmp_db):
    """PriceCache with PRICES for AAPL/GOOGL/MSFT/NVDA, registered in app.services.state."""
    cache = PriceCache()
    source = FakeSource(cache)
    for t in PRICES:
        source.tickers.append(t)
        cache.update(t, PRICES[t])
    state.set_market(cache, source)
    yield cache, source
    state.set_market(None, None)
