"""Market data subsystem for FinAlly.

Public API:
    PriceUpdate         - Immutable price snapshot dataclass
    PriceCache          - Thread-safe in-memory price store
    MarketDataSource    - Abstract interface for data providers
    SimulatorDataSource - GBM price simulator, the app's data source
    create_stream_router - FastAPI router factory for SSE endpoint
"""

from .cache import PriceCache
from .interface import MarketDataSource
from .models import PriceUpdate
from .simulator import SimulatorDataSource
from .stream import create_stream_router

__all__ = [
    "PriceUpdate",
    "PriceCache",
    "MarketDataSource",
    "SimulatorDataSource",
    "create_stream_router",
]
