"""Select the market data source from environment variables."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping

from .cache import PriceCache
from .interface import MarketDataSource
from .massive_client import MassiveDataSource
from .simulator import SimulatorDataSource

logger = logging.getLogger(__name__)

DEFAULT_MASSIVE_POLL_INTERVAL = 15.0
MIN_MASSIVE_POLL_INTERVAL = 1.0


def _poll_interval(env: Mapping[str, str]) -> float:
    raw = env.get("MASSIVE_POLL_INTERVAL", "").strip()
    if not raw:
        return DEFAULT_MASSIVE_POLL_INTERVAL
    try:
        return max(float(raw), MIN_MASSIVE_POLL_INTERVAL)
    except ValueError:
        logger.warning("Ignoring invalid MASSIVE_POLL_INTERVAL=%r", raw)
        return DEFAULT_MASSIVE_POLL_INTERVAL


def create_market_data_source(
    price_cache: PriceCache,
    env: Mapping[str, str] | None = None,
) -> MarketDataSource:
    """Return an *unstarted* data source.

    MASSIVE_API_KEY set and non-blank → MassiveDataSource
    otherwise                          → SimulatorDataSource
    """
    env = os.environ if env is None else env
    api_key = env.get("MASSIVE_API_KEY", "").strip()

    if api_key:
        interval = _poll_interval(env)
        logger.info("Market data source: Massive API (poll every %.1fs)", interval)
        return MassiveDataSource(api_key=api_key, price_cache=price_cache, poll_interval=interval)

    logger.info("Market data source: GBM simulator")
    return SimulatorDataSource(price_cache=price_cache)
