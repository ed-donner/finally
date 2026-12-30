# Market Data Backend: Detailed Design

How to build all of FinAlly's market data functionality, with complete code. It covers price simulation, the price cache, SSE streaming, ticker tracking, app wiring and the frontend client.

It is consistent with `PLAN.md` and with the 2026-12-30 decision to use only the simulator. The files in `archive/` describe the Massive API and are superseded.

## 1. Status

Much of this is already built in `backend/app/market/`. Each code section below is marked:

- **Existing:** in the repository, shown unchanged.
- **Change:** in the repository, but needs the edit shown.
- **New:** still to be written.

| File in `backend/` | Status | Purpose |
|---|---|---|
| `app/market/models.py` | Existing | `PriceUpdate`, one price at one moment |
| `app/market/cache.py` | Existing | `PriceCache`, the latest price per ticker |
| `app/market/interface.py` | Existing | `MarketDataSource`, the contract for a price source |
| `app/market/seed_prices.py` | Existing | Starting prices, volatility, correlations |
| `app/market/simulator.py` | Existing | Price maths and the background task |
| `app/market/stream.py` | Existing | SSE endpoint |
| `app/market/tracking.py` | **New** | Ticker validation, and syncing with the database |
| `app/market/__init__.py` | **Change** | Export the two new functions |
| `app/tickers.py`, `app/watchlist.py`, `app/main.py` | **New** | Wiring into the app |
| `tests/market/test_stream.py` | Existing | Stream tests |
| `tests/market/test_tracking.py` | **New** | Tracking tests |

### Problems found in the existing code

I reproduced all three while writing this design. Problems 1 and 2 are now fixed in `stream.py`; problem 3 is fixed by the start command, once the Dockerfile exists.

| # | Problem | Effect | Fix |
|---|---|---|---|
| 1 | `stream.py` uses one router shared by every call to `create_stream_router` | A second app, as in tests, streams the *first* app's prices | Create the router inside the function (section 8) |
| 2 | The stream sends nothing when the cache becomes empty | Removing the last ticker leaves it on screen, frozen | Send `{}` (section 8) |
| 3 | An open price stream blocks server shutdown | Uvicorn waits forever, so `docker stop` kills it after 10 seconds without cleanup | Run Uvicorn with `--timeout-graceful-shutdown 3` (section 10) |

## 2. Architecture

```
 SQLite: watchlist + positions
        │ sync_tickers()  (at startup and after each change)
        ▼
 SimulatorDataSource ── every 500ms ──► PriceCache
                                            │ read only
                    ┌───────────────┬───────┴───────┬──────────────┐
                    ▼               ▼               ▼              ▼
               SSE stream       watchlist       portfolio      trades, chat
                    │              API          valuation
                    ▼
               EventSource
```

The source writes to the cache on its own schedule, and everything else only reads the cache. Another provider could therefore be added later by implementing `MarketDataSource`, without changing any consumer.

## 3. Data model (Existing)

`backend/app/market/models.py`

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

There are two different "changes", and mixing them up is an easy mistake:

- `change`, `change_percent` and `direction` compare with the **previous tick**. Use them for the green/red flash.
- `day_change_percent` compares with `previous_close`. Use it for the watchlist's daily change column. It can be `None`; show a dash.

## 4. Price cache (Existing)

`backend/app/market/cache.py`

```python
"""Thread-safe in-memory price cache."""

from __future__ import annotations

import time
from threading import Lock

from .models import PriceUpdate


class PriceCache:
    """Thread-safe in-memory cache of the latest price for each ticker.

    Writer: the active MarketDataSource (SimulatorDataSource).
    Readers: SSE streaming endpoint, portfolio valuation, trade execution.
    """

    def __init__(self) -> None:
        self._prices: dict[str, PriceUpdate] = {}
        self._lock = Lock()
        self._version: int = 0  # Monotonically increasing; bumped on every update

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

    def get(self, ticker: str) -> PriceUpdate | None:
        """Get the latest price for a single ticker, or None if unknown."""
        with self._lock:
            return self._prices.get(ticker)

    def get_all(self) -> dict[str, PriceUpdate]:
        """Snapshot of all current prices. Returns a shallow copy."""
        with self._lock:
            return dict(self._prices)

    def get_price(self, ticker: str) -> float | None:
        """Convenience: get just the price float, or None."""
        update = self.get(ticker)
        return update.price if update else None

    def remove(self, ticker: str) -> None:
        """Remove a ticker from the cache (e.g., when removed from watchlist)."""
        with self._lock:
            if self._prices.pop(ticker, None) is not None:
                self._version += 1  # Tell SSE clients the ticker is gone

    @property
    def version(self) -> int:
        """Current version counter. Useful for SSE change detection."""
        return self._version

    def __len__(self) -> int:
        with self._lock:
            return len(self._prices)

    def __contains__(self, ticker: str) -> bool:
        with self._lock:
            return ticker in self._prices
```

- `version` lets the SSE stream skip sending when nothing has changed.
- `previous_close` is set once, when a ticker is first priced, and then carried forward.
- It uses a `threading.Lock` so it stays safe if a future source writes from a worker thread.

```python
cache = PriceCache()
cache.update("AAPL", 190.00, previous_close=190.00)
u = cache.update("AAPL", 191.90)
u.direction           # "up"
u.change              # 1.9
u.day_change_percent  # 1.0
cache.get_price("ZZZZ")  # None: not tracked
```

## 5. Source interface (Existing)

`backend/app/market/interface.py`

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

## 6. Seed data (Existing)

`backend/app/market/seed_prices.py`

```python
"""Seed prices and per-ticker parameters for the market simulator."""

# Realistic starting prices for the default watchlist (as of project creation)
SEED_PRICES: dict[str, float] = {
    "AAPL": 190.00,
    "GOOGL": 175.00,
    "MSFT": 420.00,
    "AMZN": 185.00,
    "TSLA": 250.00,
    "NVDA": 800.00,
    "META": 500.00,
    "JPM": 195.00,
    "V": 280.00,
    "NFLX": 600.00,
}

# Per-ticker GBM parameters
# sigma: annualized volatility (higher = more price movement)
# mu: annualized drift / expected return
TICKER_PARAMS: dict[str, dict[str, float]] = {
    "AAPL": {"sigma": 0.22, "mu": 0.05},
    "GOOGL": {"sigma": 0.25, "mu": 0.05},
    "MSFT": {"sigma": 0.20, "mu": 0.05},
    "AMZN": {"sigma": 0.28, "mu": 0.05},
    "TSLA": {"sigma": 0.50, "mu": 0.03},  # High volatility
    "NVDA": {"sigma": 0.40, "mu": 0.08},  # High volatility, strong drift
    "META": {"sigma": 0.30, "mu": 0.05},
    "JPM": {"sigma": 0.18, "mu": 0.04},  # Low volatility (bank)
    "V": {"sigma": 0.17, "mu": 0.04},  # Low volatility (payments)
    "NFLX": {"sigma": 0.35, "mu": 0.05},
}

# Default parameters for tickers not in the list above (dynamically added)
DEFAULT_PARAMS: dict[str, float] = {"sigma": 0.25, "mu": 0.05}

# Correlation groups for the simulator's Cholesky decomposition
# Tickers in the same group have higher intra-group correlation
CORRELATION_GROUPS: dict[str, set[str]] = {
    "tech": {"AAPL", "GOOGL", "MSFT", "AMZN", "META", "NVDA", "NFLX"},
    "finance": {"JPM", "V"},
}

# Correlation coefficients
INTRA_TECH_CORR = 0.6  # Tech stocks move together
INTRA_FINANCE_CORR = 0.5  # Finance stocks move together
CROSS_GROUP_CORR = 0.3  # Between sectors / unknown tickers
TSLA_CORR = 0.3  # TSLA does its own thing
```

If you add a correlation group, keep its internal correlation at or above the 0.3 baseline and below 1. The Cholesky decomposition in the simulator fails on an invalid matrix.

## 7. Simulator (Existing)

Each tick moves a price by three effects:

1. **Geometric Brownian motion:** `S(t+dt) = S(t) * exp((mu - sigma²/2) * dt + sigma * sqrt(dt) * Z)`. A typical tick is a few cents.
2. **Correlation:** the random draws `Z` are multiplied by the Cholesky factor of the correlation matrix, so stocks in a sector tend to move together.
3. **Shocks:** each ticker has a 0.1% chance per tick of a 2-5% jump. With ten tickers, that is one about every 50 seconds. Shocks halve every 60 seconds; if they were permanent they would swamp the price model within an hour.

`GBMSimulator` is pure maths, so tests can run thousands of ticks instantly. `SimulatorDataSource` adds the background task and cache writes. `MARKET_SIMULATOR.md` has the measurements behind these choices.

`backend/app/market/simulator.py`

```python
"""GBM-based market simulator."""

from __future__ import annotations

import asyncio
import logging
import math
import random
import zlib

import numpy as np

from .cache import PriceCache
from .interface import MarketDataSource, normalize_ticker
from .seed_prices import (
    CORRELATION_GROUPS,
    CROSS_GROUP_CORR,
    DEFAULT_PARAMS,
    INTRA_FINANCE_CORR,
    INTRA_TECH_CORR,
    SEED_PRICES,
    TICKER_PARAMS,
    TSLA_CORR,
)

logger = logging.getLogger(__name__)


def seed_price(ticker: str) -> float:
    """Starting price. Unknown tickers get a stable value in $50-$300."""
    if ticker in SEED_PRICES:
        return SEED_PRICES[ticker]
    return 50.0 + zlib.crc32(ticker.encode()) % 25_000 / 100


class GBMSimulator:
    """Geometric Brownian Motion simulator for correlated stock prices.

    Math:
        S(t+dt) = S(t) * exp((mu - sigma^2/2) * dt + sigma * sqrt(dt) * Z)

    Where:
        S(t)   = current price
        mu     = annualized drift (expected return)
        sigma  = annualized volatility
        dt     = time step as fraction of a trading year
        Z      = correlated standard normal random variable

    The tiny dt (~8.5e-8 for 500ms ticks over 252 trading days * 6.5h/day)
    produces moves of a few cents per tick that accumulate naturally over time.
    """

    # 500ms expressed as a fraction of a trading year
    # 252 trading days * 6.5 hours/day * 3600 seconds/hour = 5,896,800 seconds
    TRADING_SECONDS_PER_YEAR = 252 * 6.5 * 3600  # 5,896,800
    DEFAULT_DT = 0.5 / TRADING_SECONDS_PER_YEAR  # ~8.48e-8
    SHOCK_DECAY = 0.5 ** (1 / 120)  # Per tick; half-life 120 ticks = 60 seconds

    def __init__(
        self,
        tickers: list[str],
        dt: float = DEFAULT_DT,
        event_probability: float = 0.001,
    ) -> None:
        self._dt = dt
        self._event_prob = event_probability

        # Per-ticker state
        self._tickers: list[str] = []
        self._prices: dict[str, float] = {}  # GBM path, excluding shocks
        self._shocks: dict[str, float] = {}  # Decaying log-price offset
        self._params: dict[str, dict[str, float]] = {}

        # Cholesky decomposition of the correlation matrix (for correlated moves)
        self._cholesky: np.ndarray | None = None

        # Initialize all starting tickers
        for ticker in tickers:
            self._add_ticker_internal(ticker)
        self._rebuild_cholesky()

    # --- Public API ---

    def step(self) -> dict[str, float]:
        """Advance all tickers by one time step. Returns {ticker: new_price}.

        This is the hot path — called every 500ms. Keep it fast.
        """
        n = len(self._tickers)
        if n == 0:
            return {}

        # Generate n independent standard normal draws
        z_independent = np.random.standard_normal(n)

        # Apply Cholesky to get correlated draws
        if self._cholesky is not None:
            z_correlated = self._cholesky @ z_independent
        else:
            z_correlated = z_independent

        result: dict[str, float] = {}
        for i, ticker in enumerate(self._tickers):
            params = self._params[ticker]
            mu = params["mu"]
            sigma = params["sigma"]

            # GBM: S(t+dt) = S(t) * exp((mu - 0.5*sigma^2)*dt + sigma*sqrt(dt)*Z)
            drift = (mu - 0.5 * sigma**2) * self._dt
            diffusion = sigma * math.sqrt(self._dt) * z_correlated[i]
            self._prices[ticker] *= math.exp(drift + diffusion)

            # Random event: ~0.1% chance per tick per ticker, fading over minutes
            self._shocks[ticker] *= self.SHOCK_DECAY
            if random.random() < self._event_prob:
                shock = random.uniform(0.02, 0.05) * random.choice([-1, 1])
                self._shocks[ticker] += math.log1p(shock)
                logger.debug("Random event on %s: %+.1f%%", ticker, shock * 100)

            result[ticker] = round(self.get_price(ticker), 2)

        return result

    def add_ticker(self, ticker: str) -> None:
        """Add a ticker to the simulation. Rebuilds the correlation matrix."""
        if ticker in self._prices:
            return
        self._add_ticker_internal(ticker)
        self._rebuild_cholesky()

    def remove_ticker(self, ticker: str) -> None:
        """Remove a ticker from the simulation. Rebuilds the correlation matrix."""
        if ticker not in self._prices:
            return
        self._tickers.remove(ticker)
        del self._prices[ticker]
        del self._params[ticker]
        del self._shocks[ticker]
        self._rebuild_cholesky()

    def get_price(self, ticker: str) -> float | None:
        """Current price for a ticker, or None if not tracked."""
        if ticker not in self._prices:
            return None
        return self._prices[ticker] * math.exp(self._shocks[ticker])

    def get_tickers(self) -> list[str]:
        """Return the list of currently tracked tickers."""
        return list(self._tickers)

    # --- Internals ---

    def _add_ticker_internal(self, ticker: str) -> None:
        """Add a ticker without rebuilding Cholesky (for batch initialization)."""
        if ticker in self._prices:
            return
        self._tickers.append(ticker)
        self._prices[ticker] = seed_price(ticker)
        self._shocks[ticker] = 0.0
        self._params[ticker] = TICKER_PARAMS.get(ticker, dict(DEFAULT_PARAMS))

    def _rebuild_cholesky(self) -> None:
        """Rebuild the Cholesky decomposition of the ticker correlation matrix.

        Called whenever tickers are added or removed. O(n^2) but n < 50.
        """
        n = len(self._tickers)
        if n <= 1:
            self._cholesky = None
            return

        # Build the correlation matrix
        corr = np.eye(n)
        for i in range(n):
            for j in range(i + 1, n):
                rho = self._pairwise_correlation(self._tickers[i], self._tickers[j])
                corr[i, j] = rho
                corr[j, i] = rho

        self._cholesky = np.linalg.cholesky(corr)

    @staticmethod
    def _pairwise_correlation(t1: str, t2: str) -> float:
        """Determine correlation between two tickers based on sector grouping.

        Correlation structure:
          - Same tech sector:   0.6
          - Same finance sector: 0.5
          - TSLA with anything: 0.3 (it does its own thing)
          - Cross-sector:       0.3
          - Unknown tickers:    0.3
        """
        tech = CORRELATION_GROUPS["tech"]
        finance = CORRELATION_GROUPS["finance"]

        # TSLA behaves independently
        if t1 == "TSLA" or t2 == "TSLA":
            return TSLA_CORR

        if t1 in tech and t2 in tech:
            return INTRA_TECH_CORR
        if t1 in finance and t2 in finance:
            return INTRA_FINANCE_CORR

        return CROSS_GROUP_CORR


class SimulatorDataSource(MarketDataSource):
    """MarketDataSource backed by the GBM simulator.

    Runs a background asyncio task that calls GBMSimulator.step() every
    `update_interval` seconds and writes results to the PriceCache.
    """

    def __init__(
        self,
        price_cache: PriceCache,
        update_interval: float = 0.5,
        event_probability: float = 0.001,
    ) -> None:
        self._cache = price_cache
        self._interval = update_interval
        self._event_prob = event_probability
        self._sim: GBMSimulator | None = None
        self._task: asyncio.Task | None = None

    async def start(self, tickers: list[str]) -> None:
        tickers = [normalize_ticker(t) for t in tickers]
        self._sim = GBMSimulator(
            tickers=tickers,
            event_probability=self._event_prob,
        )
        # Seed the cache with initial prices so SSE has data immediately
        for ticker in tickers:
            price = self._sim.get_price(ticker)
            if price is not None:
                self._cache.update(ticker, price, previous_close=price)
        self._task = asyncio.create_task(self._run_loop(), name="simulator-loop")
        logger.info("Simulator started with %d tickers", len(tickers))

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        logger.info("Simulator stopped")

    async def add_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        if self._sim and ticker not in self._sim.get_tickers():
            self._sim.add_ticker(ticker)
            # Seed cache immediately so the ticker has a price right away
            price = self._sim.get_price(ticker)
            if price is not None:
                self._cache.update(ticker, price, previous_close=price)
            logger.info("Simulator: added ticker %s", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        if self._sim:
            self._sim.remove_ticker(ticker)
        self._cache.remove(ticker)
        logger.info("Simulator: removed ticker %s", ticker)

    def get_tickers(self) -> list[str]:
        return self._sim.get_tickers() if self._sim else []

    async def _run_loop(self) -> None:
        """Core loop: step the simulation, write to cache, sleep."""
        while True:
            try:
                if self._sim:
                    prices = self._sim.step()
                    for ticker, price in prices.items():
                        self._cache.update(ticker=ticker, price=price)
            except Exception:
                logger.exception("Simulator step failed")
            await asyncio.sleep(self._interval)
```

Points that matter to callers:

- **Prices exist immediately.** `start` and `add_ticker` write to the cache before returning, so a newly added ticker can be traded at once.
- **A failed tick does not stop the feed.** The error is logged and the loop continues.
- **Unknown tickers get a stable starting price,** derived from the symbol, so it is the same after a restart.
- **Not thread-safe.** Call `add_ticker` and `remove_ticker` only from the event loop (see section 9).

## 8. SSE stream (Existing)

`GET /api/stream/prices` checks the cache every 500ms and sends all prices in one event if anything changed. Ten tickers make an event of about 2.2 KB.

`backend/app/market/stream.py`, with problems 1 and 2 fixed:

```python
"""SSE streaming endpoint for live price updates."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from .cache import PriceCache

logger = logging.getLogger(__name__)


def create_stream_router(price_cache: PriceCache) -> APIRouter:
    """Create the SSE streaming router with a reference to the price cache.

    This factory pattern lets us inject the PriceCache without globals.
    """
    router = APIRouter(prefix="/api/stream", tags=["streaming"])

    @router.get("/prices")
    async def stream_prices(request: Request) -> StreamingResponse:
        """SSE endpoint for live price updates.

        Streams all tracked ticker prices every ~500ms. The client connects
        with EventSource and receives events in the format:

            data: {"AAPL": {"ticker": "AAPL", "price": 190.50, ...}, ...}

        Includes a retry directive so the browser auto-reconnects on
        disconnection (EventSource built-in behavior).
        """
        return StreamingResponse(
            _generate_events(price_cache, request),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",  # Disable nginx buffering if proxied
            },
        )

    return router


async def _generate_events(
    price_cache: PriceCache,
    request: Request,
    interval: float = 0.5,
) -> AsyncGenerator[str, None]:
    """Async generator that yields SSE-formatted price events.

    Checks the cache every `interval` seconds and sends all prices if anything
    changed. Stops when the client disconnects.
    """
    # Tell the client to retry after 1 second if the connection drops
    yield "retry: 1000\n\n"

    last_version = -1
    client_ip = request.client.host if request.client else "unknown"
    logger.info("SSE client connected: %s", client_ip)

    try:
        while not await request.is_disconnected():
            current_version = price_cache.version
            if current_version != last_version:
                last_version = current_version
                # An empty object is sent too: it tells the client that the
                # last ticker was removed.
                data = {t: update.to_dict() for t, update in price_cache.get_all().items()}
                yield f"data: {json.dumps(data)}\n\n"

            await asyncio.sleep(interval)
    finally:
        logger.info("SSE client disconnected: %s", client_ip)
```

### Wire format

```
retry: 1000

data: {"AAPL": {"ticker": "AAPL", "price": 190.05, "previous_price": 190.04, "timestamp": 1798654380.18, "change": 0.01, "change_percent": 0.0053, "direction": "up", "previous_close": 190.0, "day_change_percent": 0.0263}, "MSFT": {...}}
```

- Every event is a **complete snapshot**. A ticker missing from an event is no longer tracked, and `{}` means none are.
- `retry: 1000` makes the browser reconnect after one second. No replay is needed, because the first event is always a full snapshot.
- The stream includes stocks that are **held but not watched**. The frontend must take the watchlist rows from `GET /api/watchlist`, not from the stream's keys.

## 9. Choosing which tickers to track (New)

A ticker needs a live price if it is **on the watchlist or held as a position**. Tracking only the watchlist would leave a held stock without a price as soon as the user un-watched it, which would break portfolio value.

Rather than have each endpoint decide when to add or remove, every change ends with one call that makes the source match the database. This handles un-watching a held stock, selling the last shares of an un-watched stock, and changes made by the AI.

`backend/app/market/tracking.py`

```python
"""Ticker validation, and keeping the source in step with the database."""

from __future__ import annotations

import re

from .interface import MarketDataSource, normalize_ticker

TICKER_PATTERN = re.compile(r"[A-Z]{1,5}(\.[A-Z])?")  # AAPL, V, BRK.B


def parse_ticker(raw: str) -> str:
    """Return the canonical ticker, or raise ValueError if it is malformed."""
    ticker = normalize_ticker(raw)
    if not TICKER_PATTERN.fullmatch(ticker):
        raise ValueError(f"Invalid ticker: {raw!r}")
    return ticker


async def sync_tickers(source: MarketDataSource, wanted: set[str]) -> None:
    """Make the source track exactly `wanted`: watchlist plus open positions.

    Idempotent. Tickers already tracked keep their current price.
    """
    current = set(source.get_tickers())
    for ticker in sorted(wanted - current):
        await source.add_ticker(ticker)
    for ticker in sorted(current - wanted):
        await source.remove_ticker(ticker)
```

Validation is needed because the simulator will invent a price for any string, and tickers come from both users and the AI. A well-formed but fictional ticker such as `ZZZZ` is still accepted.

`backend/app/market/__init__.py`

```python
"""Market data subsystem for FinAlly.

Public API:
    PriceUpdate         - Immutable price snapshot dataclass
    PriceCache          - Thread-safe in-memory price store
    MarketDataSource    - Abstract interface for data providers
    SimulatorDataSource - GBM price simulator, the app's data source
    create_stream_router - FastAPI router factory for SSE endpoint
    parse_ticker        - Validates and normalizes a symbol from user or AI input
    sync_tickers        - Makes the source track exactly the given tickers
"""

from .cache import PriceCache
from .interface import MarketDataSource
from .models import PriceUpdate
from .simulator import SimulatorDataSource
from .stream import create_stream_router
from .tracking import parse_ticker, sync_tickers

__all__ = [
    "PriceUpdate",
    "PriceCache",
    "MarketDataSource",
    "SimulatorDataSource",
    "create_stream_router",
    "parse_ticker",
    "sync_tickers",
]
```

`backend/app/tickers.py` reads the database, which keeps `app/market/` free of SQL:

```python
"""Which tickers need a live price."""

import sqlite3

from fastapi import Request

from app import db
from app.market import sync_tickers


def load_tracked_tickers(conn: sqlite3.Connection, user_id: str = "default") -> set[str]:
    """Watchlist plus open positions."""
    rows = conn.execute(
        """
        SELECT ticker FROM watchlist WHERE user_id = :user
        UNION
        SELECT ticker FROM positions WHERE user_id = :user AND quantity > 0
        """,
        {"user": user_id},
    )
    return {row[0] for row in rows}


async def sync_market(request: Request) -> None:
    """Call after any commit that changes the watchlist or positions."""
    with db.connect() as conn:
        wanted = load_tracked_tickers(conn)
    await sync_tickers(request.app.state.market, wanted)
```

`db.connect()` stands for whatever the database work provides. These snippets assume a context manager that yields a `sqlite3.Connection`, commits on success and closes at the end.

### Rules

1. **Commit first, then call `sync_market`.** It reads committed data.
2. **Use `async def` for any endpoint that calls it.** FastAPI runs plain `def` endpoints in worker threads, and the simulator is not thread-safe.

## 10. Wiring into the app (New)

`backend/app/main.py`

```python
"""FastAPI application."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import db, watchlist
from app.market import PriceCache, SimulatorDataSource, create_stream_router
from app.tickers import load_tracked_tickers

STATIC_DIR = Path(__file__).parent.parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    with db.connect() as conn:
        tickers = load_tracked_tickers(conn)
    await app.state.market.start(sorted(tickers))
    yield
    await app.state.market.stop()


def create_app() -> FastAPI:
    app = FastAPI(title="FinAlly", lifespan=lifespan)
    app.state.prices = PriceCache()
    app.state.market = SimulatorDataSource(app.state.prices)

    app.include_router(create_stream_router(app.state.prices))
    app.include_router(watchlist.router)

    # Mount last: a mount at "/" catches every path not matched above it.
    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True))
    return app


app = create_app()
```

- **Routers are added in `create_app`, not in `lifespan`.** Routes added later would come after the static mount at `/`, which would hide them.
- **`create_app` builds its own cache and source,** so tests can create isolated apps. This depends on the fix for problem 1.
- **Database tables must exist before `lifespan` reads them.** Run schema creation and seeding first.

Start command for the Dockerfile:

```dockerfile
CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "3"]
```

- The timeout fixes problem 3. With a browser connected, shutdown took 3.2 seconds and cleanup ran; Uvicorn logs a `CancelledError` for the open stream, which is harmless.
- Do not add `--workers`. The cache lives in process memory, so each worker would have different prices.

## 11. Using prices in endpoints (New)

### Watchlist

`backend/app/watchlist.py`

```python
"""Watchlist endpoints."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app import db
from app.market import parse_ticker
from app.tickers import sync_market

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


class AddTicker(BaseModel):
    ticker: str


def parse_or_400(raw: str) -> str:
    try:
        return parse_ticker(raw)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


def quote(request: Request, ticker: str) -> dict:
    """Latest price fields, or just the ticker if there is no price."""
    update = request.app.state.prices.get(ticker)
    return update.to_dict() if update else {"ticker": ticker, "price": None}


@router.get("")
async def get_watchlist(request: Request) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT ticker FROM watchlist WHERE user_id = 'default' ORDER BY added_at, rowid"
        ).fetchall()
    return [quote(request, row[0]) for row in rows]


@router.post("", status_code=201)
async def add_ticker(body: AddTicker, request: Request) -> dict:
    ticker = parse_or_400(body.ticker)
    with db.connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO watchlist (id, user_id, ticker, added_at)"
            " VALUES (?, 'default', ?, ?)",
            (str(uuid.uuid4()), ticker, datetime.now(UTC).isoformat()),
        )
    await sync_market(request)
    return quote(request, ticker)


@router.delete("/{ticker}", status_code=204)
async def remove_ticker(ticker: str, request: Request) -> None:
    ticker = parse_or_400(ticker)
    with db.connect() as conn:
        conn.execute("DELETE FROM watchlist WHERE user_id = 'default' AND ticker = ?", (ticker,))
    await sync_market(request)
```

Adding twice and removing something absent are both harmless.

```bash
curl -X POST localhost:8000/api/watchlist -H 'content-type: application/json' -d '{"ticker": "pypl"}'
# 201 {"ticker":"PYPL","price":179.9,"previous_price":179.9, ... ,"day_change_percent":0.0}
```

### Trades

This outline shows only the market data parts; the portfolio design owns the rest.

```python
@router.post("/trade")
async def trade(body: TradeRequest, request: Request) -> dict:
    ticker = parse_or_400(body.ticker)
    price = request.app.state.prices.get_price(ticker)
    if price is None:
        raise HTTPException(400, f"No price for {ticker}. Add it to your watchlist first.")

    with db.connect() as conn:
        result = execute_trade(conn, ticker, body.side, body.quantity, price)

    await sync_market(request)  # Selling out may end tracking
    return result
```

Read the price once and use it for the cash check, the fill and the trade record. It changes every 500ms, so a second read could differ. Never treat a missing price as zero.

### Portfolio value

Take one snapshot, so that every position is valued at the same moment:

```python
prices = request.app.state.prices.get_all()
total = cash + sum(p.quantity * prices[p.ticker].price for p in positions)
```

A held ticker is always in the cache, because of section 9. A `KeyError` here means an endpoint forgot to call `sync_market`.

### AI chat

Apply the AI's actions in this order:

1. Watchlist additions, then `sync_market`, so new tickers have a price.
2. Trades.
3. Watchlist removals, then `sync_market`.

Otherwise "add PYPL and buy 5" would fail for lack of a price.

## 12. Frontend client (New)

```ts
import { useEffect, useRef, useState } from "react";

export interface PriceUpdate {
  ticker: string;
  price: number;
  previous_price: number;
  timestamp: number; // Unix seconds
  change: number;
  change_percent: number;
  direction: "up" | "down" | "flat";
  previous_close: number | null;
  day_change_percent: number | null;
}

export type Prices = Record<string, PriceUpdate>;
export type Status = "connected" | "reconnecting" | "disconnected";

const MAX_POINTS = 240; // Two minutes at 500ms

export function usePrices() {
  const [prices, setPrices] = useState<Prices>({});
  const [status, setStatus] = useState<Status>("reconnecting");
  const history = useRef<Record<string, number[]>>({});

  useEffect(() => {
    const source = new EventSource("/api/stream/prices");
    source.onopen = () => setStatus("connected");
    source.onerror = () =>
      setStatus(source.readyState === EventSource.CLOSED ? "disconnected" : "reconnecting");
    source.onmessage = (event) => {
      const next: Prices = JSON.parse(event.data);
      const kept: Record<string, number[]> = {};
      for (const [ticker, update] of Object.entries(next)) {
        kept[ticker] = [...(history.current[ticker] ?? []), update.price].slice(-MAX_POINTS);
      }
      history.current = kept; // Drops removed tickers
      setPrices(next); // Replace, do not merge
    };
    return () => source.close();
  }, []);

  return { prices, status, history };
}
```

- **Connection dot:** `connected` is green, `reconnecting` yellow, `disconnected` red. The browser retries dropped connections by itself. It gives up, and shows red, only if the server answers with an error.
- **Replace the price map; do not merge it.** Merging would keep removed tickers forever.
- **Flash when the price differs from the last one displayed.** The simulator and the stream run on separate 500ms timers, so an event can occasionally skip a tick, and `direction` describes only the latest one.
- `history` feeds the sparklines and is updated just before each render.

## 13. Tests

The existing 67 tests cover the models, cache, simulator and stream. Add `test_tracking.py`. It needs no new dependencies.

`backend/tests/market/test_stream.py` (Existing)

```python
"""Tests for the SSE stream."""

import json
from types import SimpleNamespace

from app.market import PriceCache, create_stream_router
from app.market.stream import _generate_events


class FakeRequest:
    """Reports a disconnect after `checks` loop iterations."""

    client = SimpleNamespace(host="test")

    def __init__(self, checks: int) -> None:
        self.checks = checks

    async def is_disconnected(self) -> bool:
        self.checks -= 1
        return self.checks < 0


def parse(event: str) -> dict:
    assert event.startswith("data: ") and event.endswith("\n\n")
    return json.loads(event.removeprefix("data: "))


class TestStream:
    async def test_sends_retry_then_all_prices(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0, previous_close=190.0)
        cache.update("AAPL", 191.9)
        events = [e async for e in _generate_events(cache, FakeRequest(1), interval=0)]

        assert events[0] == "retry: 1000\n\n"
        aapl = parse(events[1])["AAPL"]
        assert (aapl["price"], aapl["direction"], aapl["day_change_percent"]) == (191.9, "up", 1.0)

    async def test_unchanged_cache_sends_nothing_more(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        events = [e async for e in _generate_events(cache, FakeRequest(5), interval=0)]
        assert len(events) == 2  # retry + one snapshot

    async def test_removing_last_ticker_sends_empty_object(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        stream = _generate_events(cache, FakeRequest(5), interval=0)
        await anext(stream)
        assert "AAPL" in parse(await anext(stream))

        cache.remove("AAPL")
        assert parse(await anext(stream)) == {}

    def test_each_router_is_independent(self):
        first = create_stream_router(PriceCache())
        second = create_stream_router(PriceCache())
        assert first is not second
        assert len(second.routes) == 1
```

The tests call the generator directly because the stream never ends, which makes it awkward to test through an HTTP client.

`backend/tests/market/test_tracking.py` (New)

```python
"""Tests for ticker validation and tracking."""

import pytest

from app.market import PriceCache, SimulatorDataSource, parse_ticker, sync_tickers


@pytest.mark.parametrize("raw, expected", [("aapl", "AAPL"), (" v ", "V"), ("brk.b", "BRK.B")])
def test_parse_ticker_accepts(raw, expected):
    assert parse_ticker(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "TOOLONG", "AA PL", "123", "A/B", "<b>", "AAPL\nX"])
def test_parse_ticker_rejects(raw):
    with pytest.raises(ValueError):
        parse_ticker(raw)


async def test_sync_adds_removes_and_keeps_prices():
    cache = PriceCache()
    source = SimulatorDataSource(cache, update_interval=60)
    await source.start(["AAPL", "TSLA"])
    cache.update("AAPL", 200.0)

    await sync_tickers(source, {"AAPL", "PYPL"})

    assert set(source.get_tickers()) == {"AAPL", "PYPL"}
    assert cache.get_price("AAPL") == 200.0  # Untouched
    assert cache.get_price("PYPL") == 179.90  # Priced immediately
    assert cache.get("TSLA") is None
    await source.stop()
```

When the database and portfolio exist, also test these through the API:

- Un-watching a held stock keeps its price in the stream.
- Selling the last shares of an un-watched stock removes it from the stream.
- Trading an untracked ticker returns 400.

Run everything:

```bash
cd backend && uv run --extra dev pytest && uv run --extra dev ruff check app tests
```

## 14. Known limits

- **Restarts reset prices to their seeds,** but positions persist, so P&L jumps after a restart.
- **Daily change is measured from when tracking began.** The simulated market has no trading days and never closes.
- **Removing and re-adding a ticker resets its price,** unless it is held.
- **Buying a sudden dip usually pays,** because shocks fade. That is acceptable with fake money.

## 15. Implementation order

1. Done: fix `stream.py` and add `test_stream.py`.
2. Add `tracking.py`, update `__init__.py`, and add `test_tracking.py`.
3. Once `db.connect()` and the schema exist, add `tickers.py`, `main.py` and `watchlist.py`.
4. Call `sync_market` from the trade and chat endpoints.
5. Use the start command from section 10 in the Dockerfile.

## 16. How this was checked

The Python files in sections 3 to 10, `watchlist.py` and both test files were run together in a separate copy of the backend, with a small stand-in for `db.connect()`. All 79 tests passed. A run against a real Uvicorn server confirmed streaming, adding, removing, keeping a held ticker, static files and clean shutdown. The frontend hook passed TypeScript's strict type check but has not been run in a browser. The trade and portfolio snippets in section 11 are outlines and have not been run.
