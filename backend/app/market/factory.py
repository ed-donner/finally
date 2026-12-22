"""Factory for creating market data sources."""

from __future__ import annotations

import logging
import os

from .cache import PriceCache
from .interface import MarketDataSource
from .massive_client import MassiveDataSource
from .simulator import SimulatorDataSource

logger = logging.getLogger(__name__)

DEFAULT_POLL_INTERVAL = 15.0  # 4 calls/min, inside the 5/min limit


def create_market_data_source(price_cache: PriceCache) -> MarketDataSource:
    """Create the market data source selected by environment variables.

    - MASSIVE_API_KEY set and non-empty -> MassiveDataSource (real market data)
    - Otherwise -> SimulatorDataSource (GBM simulation)

    MASSIVE_POLL_INTERVAL (seconds, optional) overrides the polling cadence.
    Returns an unstarted source. Caller must await source.start(tickers).
    """
    api_key = os.environ.get("MASSIVE_API_KEY", "").strip()
    if not api_key:
        logger.info("Market data source: GBM Simulator")
        return SimulatorDataSource(price_cache=price_cache)

    interval = float(os.environ.get("MASSIVE_POLL_INTERVAL", "").strip() or DEFAULT_POLL_INTERVAL)
    if interval <= 0:
        raise ValueError("MASSIVE_POLL_INTERVAL must be positive")
    logger.info("Market data source: Massive API, polling every %.1fs", interval)
    return MassiveDataSource(api_key=api_key, price_cache=price_cache, poll_interval=interval)
