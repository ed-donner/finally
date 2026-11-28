"""Market data subsystem for FinAlly.

Public API:
    PriceUpdate               - Immutable price snapshot dataclass
    normalize_ticker          - Validate/uppercase a ticker symbol (raises ValueError)
    PriceCache                - Thread-safe in-memory price store
    MarketDataSource          - Abstract interface for data providers
    create_market_data_source - Factory: simulator or Massive based on env
    create_stream_router      - FastAPI router factory for the SSE endpoint
    DEFAULT_TICKERS           - The 10 default watchlist tickers
"""

from .cache import PriceCache
from .factory import create_market_data_source
from .interface import MarketDataSource
from .models import PriceUpdate, normalize_ticker
from .seed_prices import DEFAULT_TICKERS
from .stream import create_stream_router

__all__ = [
    "DEFAULT_TICKERS",
    "MarketDataSource",
    "PriceCache",
    "PriceUpdate",
    "create_market_data_source",
    "create_stream_router",
    "normalize_ticker",
]
