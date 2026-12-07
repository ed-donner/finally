"""Registry for the shared PriceCache and MarketDataSource, set once in the app lifespan."""

from __future__ import annotations

from app.market import MarketDataSource, PriceCache

price_cache: PriceCache | None = None
market_source: MarketDataSource | None = None


def set_market(cache: PriceCache | None, source: MarketDataSource | None) -> None:
    global price_cache, market_source
    price_cache = cache
    market_source = source


def get_cache() -> PriceCache:
    if price_cache is None:
        raise RuntimeError("Price cache not initialized")
    return price_cache


def get_source() -> MarketDataSource:
    if market_source is None:
        raise RuntimeError("Market data source not initialized")
    return market_source
