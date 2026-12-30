# Market Data Interface

The Python API for stock prices. Prices come from the built-in simulator, described in [MARKET_SIMULATOR.md](MARKET_SIMULATOR.md).

The Massive API was designed for and then removed on 2026-12-30: live prices need a paid plan. The interface stays source-agnostic, so another provider could be added without touching downstream code.

## Architecture

```
SimulatorDataSource       GBM, every 500ms
        │ writes
        ▼
   PriceCache  ◄── reads: SSE stream, portfolio, trades, chat
```

The source pushes into the cache on its own schedule, and consumers only read the cache.

## Usage

```python
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.market import PriceCache, SimulatorDataSource, create_stream_router

cache = PriceCache()


@asynccontextmanager
async def lifespan(app: FastAPI):
    source = SimulatorDataSource(cache)
    await source.start(load_tracked_tickers())  # From the database
    app.state.market = source
    yield
    await source.stop()


app = FastAPI(lifespan=lifespan)
app.include_router(create_stream_router(cache))
```

```python
update = cache.get("AAPL")        # PriceUpdate | None
price = cache.get_price("AAPL")   # float | None
everything = cache.get_all()      # dict[str, PriceUpdate]
```

## Rules for callers

1. **Track watchlist ∪ open positions.** If a user un-watches a stock they still hold, do not call `remove_ticker`, or the position loses its price. Call it only when the ticker is in neither set, including after a sell closes an un-watched position.
2. **A price can be missing.** `get_price` returns `None` for a ticker that is not tracked. Reject the trade with a clear error; never substitute zero.
3. **Run one Uvicorn worker.** The cache lives in process memory.
4. **Any symbol is accepted.** The simulator invents a price for tickers it does not know, so validate the format of user and AI input before adding it.

## Data model: `models.py`

```python
"""Data models for market data."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class PriceUpdate:
    """Immutable snapshot of a single ticker's price at a point in time."""

    ticker: str
    price: float
    previous_price: float
    timestamp: float = field(default_factory=time.time)  # Unix seconds
    previous_close: float | None = None  # Reference for the daily change

    @property
    def change(self) -> float:
        """Absolute price change from previous update."""
        return round(self.price - self.previous_price, 4)

    @property
    def change_percent(self) -> float:
        """Percentage change from previous update."""
        if self.previous_price == 0:
            return 0.0
        return round((self.price - self.previous_price) / self.previous_price * 100, 4)

    @property
    def day_change_percent(self) -> float | None:
        """Percentage change since previous_close, or None if unknown."""
        if not self.previous_close:
            return None
        return round((self.price - self.previous_close) / self.previous_close * 100, 4)

    @property
    def direction(self) -> str:
        """'up', 'down', or 'flat'."""
        if self.price > self.previous_price:
            return "up"
        elif self.price < self.previous_price:
            return "down"
        return "flat"

    def to_dict(self) -> dict:
        """Serialize for JSON / SSE transmission."""
        return {
            "ticker": self.ticker,
            "price": self.price,
            "previous_price": self.previous_price,
            "timestamp": self.timestamp,
            "change": self.change,
            "change_percent": self.change_percent,
            "direction": self.direction,
            "previous_close": self.previous_close,
            "day_change_percent": self.day_change_percent,
        }
```

- `change`, `change_percent` and `direction` compare with the previous update and drive the price flash.
- `day_change_percent` compares with the previous close and drives the watchlist's daily change column. It is `None` if a source supplies no previous close; show a dash.

## Interface: `interface.py`

```python
"""Abstract interface for market data sources."""

from __future__ import annotations

from abc import ABC, abstractmethod


def normalize_ticker(ticker: str) -> str:
    """Canonical form used as the key everywhere: trimmed, upper case."""
    return ticker.strip().upper()


class MarketDataSource(ABC):
    """Contract for market data providers.

    Implementations push price updates into a shared PriceCache on their own
    schedule. Downstream code never calls the data source directly for prices —
    it reads from the cache.

    Lifecycle:
        source = SimulatorDataSource(cache)
        await source.start(["AAPL", "GOOGL", ...])
        # ... app runs ...
        await source.add_ticker("TSLA")
        await source.remove_ticker("GOOGL")
        # ... app shutting down ...
        await source.stop()
    """

    @abstractmethod
    async def start(self, tickers: list[str]) -> None:
        """Begin producing price updates for the given tickers.

        Starts a background task that periodically writes to the PriceCache.
        Must be called exactly once. Calling start() twice is undefined behavior.
        """

    @abstractmethod
    async def stop(self) -> None:
        """Stop the background task and release resources.

        Safe to call multiple times. After stop(), the source will not write
        to the cache again.
        """

    @abstractmethod
    async def add_ticker(self, ticker: str) -> None:
        """Add a ticker to the active set. No-op if already present.

        The next update cycle will include this ticker.
        """

    @abstractmethod
    async def remove_ticker(self, ticker: str) -> None:
        """Remove a ticker from the active set. No-op if not present.

        Also removes the ticker from the PriceCache.
        """

    @abstractmethod
    def get_tickers(self) -> list[str]:
        """Return the current list of actively tracked tickers."""
```

## Cache: `cache.py`

The two methods that write:

```python
    def update(
        self,
        ticker: str,
        price: float,
        timestamp: float | None = None,
        previous_close: float | None = None,
    ) -> PriceUpdate:
        """Record a new price for a ticker. Returns the created PriceUpdate.

        Automatically computes direction and change from the previous price.
        If this is the first update for the ticker, previous_price == price (direction='flat').
        """
        with self._lock:
            ts = timestamp or time.time()
            prev = self._prices.get(ticker)
            previous_price = prev.price if prev else price
            if previous_close is None and prev:
                previous_close = prev.previous_close  # Carry forward

            update = PriceUpdate(
                ticker=ticker,
                price=round(price, 2),
                previous_price=round(previous_price, 2),
                timestamp=ts,
                previous_close=previous_close,
            )
            self._prices[ticker] = update
            self._version += 1
            return update

    def remove(self, ticker: str) -> None:
        """Remove a ticker from the cache (e.g., when removed from watchlist)."""
        with self._lock:
            if self._prices.pop(ticker, None) is not None:
                self._version += 1  # Tell SSE clients the ticker is gone
```

It uses a `threading.Lock` rather than an asyncio lock so it stays safe if a writer ever runs in a worker thread.

## Simulator source

See [MARKET_SIMULATOR.md](MARKET_SIMULATOR.md).

## SSE stream: `stream.py`

`GET /api/stream/prices` checks the cache version every 500ms and, if it changed, sends all prices in one event:

```
retry: 1000

data: {"AAPL": {"ticker": "AAPL", "price": 190.52, "previous_price": 190.50, "day_change_percent": 0.27, ...}, "MSFT": {...}}
```

A ticker missing from an event has been removed.

## Testing

See `tests/market/`: `test_models.py`, `test_cache.py`, `test_simulator.py` and `test_simulator_source.py`.
