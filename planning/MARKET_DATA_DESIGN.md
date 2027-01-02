# Market Data Backend — Design

Detailed design for `backend/app/market/`: the unified data source API, the price cache, the simulator, the Massive API client, SSE streaming, and how the rest of the backend plugs in. `PLAN.md` sections 6 and 8 are the requirements; where this document and `PLAN.md` disagree, `PLAN.md` wins.

This replaces `archive/MARKET_DATA_DESIGN.md`, whose Massive client and app wiring do not work as written (sections 7 and 9).

**Scope:** the simulator is the only source used by the core build. The Massive design (section 7) is an optional extension. `PLAN.md` puts it out of scope, so do not implement it or set `MASSIVE_API_KEY` as part of the core build.

## 1. Status: what exists and what to change

The subsystem is already built. This table is the work list; the sections below give the complete target code for each file.

| File in `app/market/` | Change | Track |
|---|---|---|
| `models.py` | Add `reference_price` and `day_change_percent` | Core |
| `cache.py` | Store `reference_price`; bump `version` on removal | Core |
| `stream.py` | Create the router inside the factory; send removals; re-raise cancellation | Core |
| `simulator.py` | Make re-adding a tracked ticker a true no-op (one line) | Core |
| `tickers.py` | **New:** `normalize_ticker()` | Core |
| `tracking.py` | **New:** watched-plus-held rule | Core |
| `__init__.py` | Export `normalize_ticker` | Core |
| `interface.py`, `seed_prices.py`, `factory.py` | None | — |
| `massive_client.py` | Fix two bugs that stop it producing prices; previous-close baseline | Optional |

## 2. Architecture

```
MarketDataSource (ABC)
├── SimulatorDataSource    steps every 0.5 s     (default)
└── MassiveDataSource      polls every 15 s      (only if MASSIVE_API_KEY is set)
          │ writes
          ▼
      PriceCache           latest price per ticker, single source of truth
          │ reads
          ├──► SSE  GET /api/stream/prices
          ├──► portfolio valuation, watchlist prices
          └──► trade execution
```

- **Push, not pull.** Sources write to the cache on their own schedule. Consumers only read the cache, so they do not know which source is active.
- **One process.** The cache and the background task live in memory, so uvicorn runs a single worker.
- **`threading.Lock`, not `asyncio.Lock`.** Cache methods are synchronous and can be called from worker threads, including FastAPI's `def` routes.

## 3. Data model and cache

### `models.py`

`PriceUpdate` is the only type that leaves the market layer. There are two different changes, which must not be confused:

| Field | Baseline | Used for |
|---|---|---|
| `change`, `change_percent`, `direction` | Previous tick | Price flash |
| `day_change_percent` | `reference_price` | "Daily change %" in the UI |

```python
"""Data models for market data."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


def _percent_change(new: float, old: float) -> float:
    """Percentage change from old to new (1.5 means 1.5%). 0.0 if old is 0."""
    if old == 0:
        return 0.0
    return round((new - old) / old * 100, 4)


@dataclass(frozen=True, slots=True)
class PriceUpdate:
    """Immutable snapshot of a single ticker's price at a point in time."""

    ticker: str
    price: float
    previous_price: float
    timestamp: float = field(default_factory=time.time)  # Unix seconds
    reference_price: float = 0.0  # Baseline for the daily change; 0 = unknown

    @property
    def change(self) -> float:
        """Absolute price change from the previous update."""
        return round(self.price - self.previous_price, 4)

    @property
    def change_percent(self) -> float:
        """Percentage change from the previous update (tick, not day)."""
        return _percent_change(self.price, self.previous_price)

    @property
    def day_change_percent(self) -> float:
        """Percentage change from reference_price. The UI's 'daily change %'."""
        return _percent_change(self.price, self.reference_price)

    @property
    def direction(self) -> str:
        """'up', 'down', or 'flat' relative to the previous update."""
        if self.price > self.previous_price:
            return "up"
        if self.price < self.previous_price:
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
            "reference_price": self.reference_price,
            "day_change_percent": self.day_change_percent,
        }
```

`reference_price` defaults to `0.0` only so that the existing model tests, which build `PriceUpdate` directly, keep working. The cache always sets it.

### `cache.py`

```python
"""Thread-safe in-memory price cache."""

from __future__ import annotations

import time
from threading import Lock

from .models import PriceUpdate


class PriceCache:
    """Thread-safe in-memory cache of the latest price for each ticker.

    Writers: SimulatorDataSource or MassiveDataSource (one at a time).
    Readers: SSE streaming endpoint, portfolio valuation, trade execution.
    """

    def __init__(self) -> None:
        self._prices: dict[str, PriceUpdate] = {}
        self._lock = Lock()
        self._version: int = 0  # Monotonically increasing; bumped on every change

    def update(
        self,
        ticker: str,
        price: float,
        timestamp: float | None = None,
        reference_price: float | None = None,
    ) -> PriceUpdate:
        """Record a new price for a ticker. Returns the created PriceUpdate.

        First update for a ticker: previous_price == price (direction 'flat').

        reference_price is the baseline for the daily change. If omitted, the
        ticker keeps its existing baseline, or uses this price if it is new.
        """
        price = round(price, 2)
        with self._lock:
            prev = self._prices.get(ticker)
            if reference_price is None:
                reference_price = prev.reference_price if prev else price

            update = PriceUpdate(
                ticker=ticker,
                price=price,
                previous_price=prev.price if prev else price,
                timestamp=time.time() if timestamp is None else timestamp,
                reference_price=round(reference_price, 2),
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
        """Remove a ticker. Its reference_price is forgotten too."""
        with self._lock:
            if self._prices.pop(ticker, None) is not None:
                self._version += 1  # So SSE clients see the removal

    @property
    def version(self) -> int:
        """Current version counter. Useful for SSE change detection."""
        with self._lock:
            return self._version

    def __len__(self) -> int:
        with self._lock:
            return len(self._prices)

    def __contains__(self, ticker: str) -> bool:
        with self._lock:
            return ticker in self._prices
```

- **Simulator:** never passes `reference_price`, so the baseline is the ticker's first price since tracking began, as `PLAN.md` requires.
- **Massive:** passes the previous day's close, giving a true daily change.
- **Removal bumps `version`.** Otherwise a removed ticker stays on screen until the next price write, which is up to 15 s with Massive.
- **Removing and re-adding** a ticker starts a new baseline. In the simulator, a ticker without a seed price also gets a new random price. This is acceptable because only tickers that are not held can be removed.

### `tickers.py` (new)

Normalization happens once, at the edge: in the watchlist and trade routes, and for LLM actions. The sources and the cache assume clean tickers.

```python
"""Ticker normalization, shared by the REST API and LLM action handling."""

import re

_TICKER_RE = re.compile(r"[A-Z]{1,5}(\.[A-Z])?")


def normalize_ticker(raw: str) -> str:
    """Trim and uppercase a ticker. Raises ValueError if the format is invalid."""
    ticker = raw.strip().upper()
    if not _TICKER_RE.fullmatch(ticker):
        raise ValueError(f"Invalid ticker: {raw!r}")
    return ticker
```

Routes turn the `ValueError` into a `400`:

```python
try:
    ticker = normalize_ticker(body.ticker)
except ValueError as e:
    raise HTTPException(400, str(e)) from e
```

## 4. Unified API

### `interface.py` (unchanged)

```python
"""Abstract interface for market data sources."""

from __future__ import annotations

from abc import ABC, abstractmethod


class MarketDataSource(ABC):
    """Contract for market data providers.

    Implementations push price updates into a shared PriceCache on their own
    schedule. Downstream code never calls the data source directly for prices —
    it reads from the cache.

    Lifecycle:
        source = create_market_data_source(cache)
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

What each source guarantees:

| Method | Simulator | Massive |
|---|---|---|
| `start()` | Cache is seeded before it returns | First poll completes before it returns; the cache stays empty if that poll fails |
| `add_ticker()` | Price available on return | Price available on return, unless the request fails |
| `remove_ticker()` | Gone from source and cache on return | Same; an in-flight poll cannot bring it back |
| `stop()` | Idempotent | Idempotent |

"Price available on return" matters for chat: watchlist changes run before trades, so "add PYPL and buy 5" needs a PYPL price at once.

### `factory.py` (unchanged)

```python
"""Factory for creating market data sources."""

from __future__ import annotations

import logging
import os

from .cache import PriceCache
from .interface import MarketDataSource
from .massive_client import MassiveDataSource
from .simulator import SimulatorDataSource

logger = logging.getLogger(__name__)


def create_market_data_source(price_cache: PriceCache) -> MarketDataSource:
    """Create the appropriate market data source based on environment variables.

    - MASSIVE_API_KEY set and non-empty → MassiveDataSource (real market data)
    - Otherwise → SimulatorDataSource (GBM simulation)

    Returns an unstarted source. Caller must await source.start(tickers).
    """
    api_key = os.environ.get("MASSIVE_API_KEY", "").strip()

    if api_key:
        logger.info("Market data source: Massive API (real data)")
        return MassiveDataSource(api_key=api_key, price_cache=price_cache)
    else:
        logger.info("Market data source: GBM Simulator")
        return SimulatorDataSource(price_cache=price_cache)
```

There is deliberately no fallback from Massive to the simulator. Mixing simulated and real prices in one portfolio would be misleading.

### `__init__.py`

```python
"""Market data subsystem for FinAlly.

Public API:
    PriceUpdate         - Immutable price snapshot dataclass
    PriceCache          - Thread-safe in-memory price store
    MarketDataSource    - Abstract interface for data providers
    create_market_data_source - Factory that selects simulator or Massive
    create_stream_router - FastAPI router factory for SSE endpoint
    normalize_ticker    - Trim, uppercase and validate a ticker symbol
"""

from .cache import PriceCache
from .factory import create_market_data_source
from .interface import MarketDataSource
from .models import PriceUpdate
from .stream import create_stream_router
from .tickers import normalize_ticker

__all__ = [
    "PriceUpdate",
    "PriceCache",
    "MarketDataSource",
    "create_market_data_source",
    "create_stream_router",
    "normalize_ticker",
]
```

## 5. Simulator

### Math

Each tick moves every price by geometric Brownian motion:

```
S(t+dt) = S(t) * exp((mu - sigma²/2) * dt  +  sigma * sqrt(dt) * Z)
```

- `mu` is annual drift and `sigma` is annual volatility, set per ticker.
- `dt` is 0.5 s as a fraction of a trading year: `0.5 / (252 * 6.5 * 3600) ≈ 8.48e-8`.
- `Z` is a standard normal draw, correlated across tickers.

**Example:** for AAPL at $190 with `sigma = 0.22`, one tick has a standard deviation of `190 * 0.22 * sqrt(8.48e-8) ≈ $0.012`. After rounding to cents, some ticks show no change. In a 5,000-step run over the ten default tickers, about 19% of ticks were flat.

**Correlation:** with correlation matrix `C` and `L = cholesky(C)`, `L @ z` turns independent draws `z` into correlated ones. Pairs are 0.6 within tech, 0.5 within finance, and 0.3 otherwise, including TSLA with anything.

**Events:** each ticker has a 0.1% chance per tick of a 2-5% jump. With ten tickers at two ticks per second, that is one event about every 50 seconds.

### `seed_prices.py` (unchanged)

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

### `simulator.py`

`GBMSimulator` is pure, synchronous math. `SimulatorDataSource` runs it in an asyncio task and writes to the cache. The only change from the current code is the guard at the top of `add_ticker()`.

```python
"""GBM-based market simulator."""

from __future__ import annotations

import asyncio
import logging
import math
import random

import numpy as np

from .cache import PriceCache
from .interface import MarketDataSource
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
    produces sub-cent moves per tick that accumulate naturally over time.
    """

    # 500ms expressed as a fraction of a trading year
    # 252 trading days * 6.5 hours/day * 3600 seconds/hour = 5,896,800 seconds
    TRADING_SECONDS_PER_YEAR = 252 * 6.5 * 3600  # 5,896,800
    DEFAULT_DT = 0.5 / TRADING_SECONDS_PER_YEAR  # ~8.48e-8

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
        self._prices: dict[str, float] = {}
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

            # Random event: ~0.1% chance per tick per ticker
            # With 10 tickers at 2 ticks/sec, expect an event ~every 50 seconds
            if random.random() < self._event_prob:
                shock_magnitude = random.uniform(0.02, 0.05)
                shock_sign = random.choice([-1, 1])
                self._prices[ticker] *= 1 + shock_magnitude * shock_sign
                logger.debug(
                    "Random event on %s: %.1f%% %s",
                    ticker,
                    shock_magnitude * 100,
                    "up" if shock_sign > 0 else "down",
                )

            result[ticker] = round(self._prices[ticker], 2)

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
        self._rebuild_cholesky()

    def get_price(self, ticker: str) -> float | None:
        """Current price for a ticker, or None if not tracked."""
        return self._prices.get(ticker)

    def get_tickers(self) -> list[str]:
        """Return the list of currently tracked tickers."""
        return list(self._tickers)

    # --- Internals ---

    def _add_ticker_internal(self, ticker: str) -> None:
        """Add a ticker without rebuilding Cholesky (for batch initialization)."""
        if ticker in self._prices:
            return
        self._tickers.append(ticker)
        self._prices[ticker] = SEED_PRICES.get(ticker, random.uniform(50.0, 300.0))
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

        # TSLA is in tech set but behaves independently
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
        self._sim = GBMSimulator(
            tickers=tickers,
            event_probability=self._event_prob,
        )
        # Seed the cache with initial prices so SSE has data immediately
        for ticker in tickers:
            price = self._sim.get_price(ticker)
            if price is not None:
                self._cache.update(ticker=ticker, price=price)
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
        if self._sim and ticker not in self._sim.get_tickers():
            self._sim.add_ticker(ticker)
            # Seed cache immediately so the ticker has a price right away
            price = self._sim.get_price(ticker)
            if price is not None:
                self._cache.update(ticker=ticker, price=price)
            logger.info("Simulator: added ticker %s", ticker)

    async def remove_ticker(self, ticker: str) -> None:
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

- **The simulator keeps unrounded prices**; only its output is rounded. Otherwise cent-level rounding would swallow small moves.
- **A failed step is logged and the loop continues**, so one bad tick does not stop the feed.
- **`step()` runs on the event loop.** It is a small calculation for tens of tickers, so a thread is not needed.

## 6. SSE streaming

### `stream.py`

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

    Sends all prices every `interval` seconds. Stops when the client
    disconnects (detected via request.is_disconnected()).
    """
    # Tell the client to retry after 1 second if the connection drops
    yield "retry: 1000\n\n"

    last_version = -1
    client_ip = request.client.host if request.client else "unknown"
    logger.info("SSE client connected: %s", client_ip)

    try:
        while True:
            # Check for client disconnect
            if await request.is_disconnected():
                logger.info("SSE client disconnected: %s", client_ip)
                break

            current_version = price_cache.version
            if current_version != last_version:
                last_version = current_version
                prices = price_cache.get_all()
                data = {ticker: update.to_dict() for ticker, update in prices.items()}
                yield f"data: {json.dumps(data)}\n\n"

            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        logger.info("SSE stream cancelled for: %s", client_ip)
        raise
```

One event, shown formatted (on the wire, each event is a single `data:` line followed by a blank line):

```json
{"AAPL": {"ticker": "AAPL", "price": 191.0, "previous_price": 190.95, "timestamp": 1767225600.5,
          "change": 0.05, "change_percent": 0.0262, "direction": "up",
          "reference_price": 190.0, "day_change_percent": 0.5263}}
```

Changes from the current code:

- **Router created inside the factory.** It was a module-level object, so calling the factory twice registered the route twice.
- **Empty events are sent.** `{}` is how clients learn that the last ticker was removed.
- **`CancelledError` is re-raised** after logging, so shutdown is not hidden from the server.

Client usage:

```typescript
const source = new EventSource("/api/stream/prices");
source.onmessage = (e) => {
  const prices: Record<string, PriceUpdate> = JSON.parse(e.data);
  // The full set each time: replace state, do not merge
};
```

## 7. Massive API client (optional)

Massive is the new name of Polygon.io. The client polls one endpoint that returns all requested tickers in a single call:

```
GET https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,BRK.B
Authorization: Bearer <MASSIVE_API_KEY>
```

### Why the current client produces no prices

Both bugs were reproduced with the locked library version (`massive` 2.2.0) against a local fake server:

| # | Bug | Effect | Fix |
|---|---|---|---|
| 1 | Passes `SnapshotMarketType.STOCKS`. The library formats the enum straight into the URL: `/v2/snapshot/locale/global/markets/SnapshotMarketType.STOCKS/tickers` | Request goes to the wrong URL | Pass the string `"stocks"` |
| 2 | Reads `last_trade.timestamp`, which does not exist. The field is `sip_timestamp`, and it is in nanoseconds, not milliseconds | Every snapshot is skipped with an `AttributeError` warning | Read `sip_timestamp` and divide by 1e9 |

The existing tests missed both because they use `MagicMock`, which accepts any attribute and never builds a URL. The replacement tests use real library objects and a local HTTP server.

`archive/MASSIVE_API.md` has the same errors, and lists fields the library does not have (`day.previous_close`, `day.change_percent`).

### Response fields used

| JSON | Python (`TickerSnapshot`) | Use |
|---|---|---|
| `lastTrade.p`, `lastTrade.t` | `last_trade.price`, `last_trade.sip_timestamp` | Preferred price and time (ns) |
| `min.c` | `min.close` | Price if there is no trade |
| `day.c` | `day.close` | Next fallback |
| `prevDay.c` | `prev_day.close` | Last fallback, and the daily-change baseline |
| `updated` | `updated` | Time when there is no trade (ns) |

```json
{"status": "OK", "tickers": [
  {"ticker": "AAPL", "updated": 1767225600500000000,
   "lastTrade": {"p": 191.0, "s": 5, "t": 1767225600500000000},
   "min": {"c": 190.8}, "day": {"c": 190.9}, "prevDay": {"c": 190.0}}
]}
```

### Plans

Check these against [massive.com/pricing](https://massive.com/pricing) before buying. They come from search results in January 2027, not from reading the pages themselves:

- The [snapshot endpoint](https://massive.com/docs/rest/stocks/snapshots/full-market-snapshot) is not in the free Basic plan (5 calls per minute). **A free key will not work with this client.** The archived documents assume it does.
- Starter and Developer data is delayed by 15 minutes; Advanced is real-time.
- Trade data may depend on the plan, which is why `extract_price()` falls back to bars.

### `massive_client.py`

```python
"""Massive (formerly Polygon.io) API client for real market data."""

from __future__ import annotations

import asyncio
import logging
import time

from massive import RESTClient
from massive.rest.models import TickerSnapshot

from .cache import PriceCache
from .interface import MarketDataSource

logger = logging.getLogger(__name__)

NANOS_PER_SECOND = 1_000_000_000


def extract_price(snap: TickerSnapshot) -> tuple[float, float] | None:
    """Return (price, unix_seconds) from a snapshot, or None if it has no price.

    Uses the last trade if the plan includes trades, otherwise the close of the
    latest minute, day or previous-day bar. Bars can be missing or zero after
    the daily reset, so zero counts as "no price".
    """
    trade = snap.last_trade
    if trade and trade.price:
        nanos = trade.sip_timestamp or snap.updated
        price = trade.price
    else:
        nanos = snap.updated
        bars = (snap.min, snap.day, snap.prev_day)
        price = next((bar.close for bar in bars if bar and bar.close), None)

    if price is None:
        return None
    return price, nanos / NANOS_PER_SECOND if nanos else time.time()


class MassiveDataSource(MarketDataSource):
    """MarketDataSource backed by the Massive REST API.

    Polls the full-market snapshot endpoint for all tracked tickers in a single
    call, then writes the results to the PriceCache.
    """

    def __init__(
        self,
        api_key: str,
        price_cache: PriceCache,
        poll_interval: float = 15.0,
    ) -> None:
        self._api_key = api_key
        self._cache = price_cache
        self._interval = poll_interval
        self._tickers: list[str] = []
        self._task: asyncio.Task | None = None
        self._client: RESTClient | None = None

    async def start(self, tickers: list[str]) -> None:
        # retries=0: the library would otherwise retry a 429 three times at
        # once, spending more of the rate limit. The poll loop is the retry.
        self._client = RESTClient(api_key=self._api_key, retries=0)
        self._tickers = list(tickers)

        # Poll before returning so the cache has data right away
        await self._poll(self._tickers)

        self._task = asyncio.create_task(self._poll_loop(), name="massive-poller")
        logger.info(
            "Massive poller started: %d tickers, %.1fs interval", len(tickers), self._interval
        )

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        self._client = None
        logger.info("Massive poller stopped")

    async def add_ticker(self, ticker: str) -> None:
        if ticker in self._tickers:
            return
        self._tickers.append(ticker)
        # Fetch now, so "add PYPL and buy 5" does not wait for the next poll
        await self._poll([ticker])
        logger.info("Massive: added ticker %s", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        self._tickers = [t for t in self._tickers if t != ticker]
        self._cache.remove(ticker)
        logger.info("Massive: removed ticker %s", ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- Internals ---

    async def _poll_loop(self) -> None:
        """Poll on an interval. The first poll already happened in start()."""
        while True:
            await asyncio.sleep(self._interval)
            await self._poll(self._tickers)

    async def _poll(self, tickers: list[str]) -> None:
        """Fetch snapshots for the given tickers and write them to the cache."""
        if not tickers or not self._client:
            return

        try:
            # RESTClient is synchronous: run it in a thread so the event loop,
            # and therefore SSE streaming, is not blocked.
            snapshots = await asyncio.to_thread(self._fetch_snapshots, self._client, list(tickers))
        except Exception as e:
            # 401 (bad key), 403 (plan), 429 (rate limit), network errors.
            # Keep the last prices; the loop tries again next interval.
            logger.error("Massive poll failed: %s", e)
            return

        for snap in snapshots:
            # A ticker may have been removed while the request was in flight
            if snap.ticker not in self._tickers:
                continue
            extracted = extract_price(snap)
            if extracted is None:
                logger.warning("Massive: no price in snapshot for %s", snap.ticker)
                continue
            price, timestamp = extracted
            previous_close = snap.prev_day.close if snap.prev_day else None
            self._cache.update(
                ticker=snap.ticker,
                price=price,
                timestamp=timestamp,
                reference_price=previous_close or None,
            )

        missing = set(tickers) - {snap.ticker for snap in snapshots}
        if missing:
            logger.warning("Massive: no snapshot returned for %s", sorted(missing))

    @staticmethod
    def _fetch_snapshots(client: RESTClient, tickers: list[str]) -> list[TickerSnapshot]:
        """Synchronous REST call. Runs in a worker thread."""
        # Pass the plain string, not SnapshotMarketType.STOCKS: massive 2.2.0
        # formats the enum into the URL as "SnapshotMarketType.STOCKS".
        return client.get_snapshot_all(market_type="stocks", tickers=tickers)
```

### Failure behavior

| Failure | Behavior |
|---|---|
| 401, 403, 429, 5xx, network | Logged; last prices stay; next poll tries again |
| Ticker unknown to Massive | Logged as missing; no price, so trades on it return `400` |
| Snapshot without a usable price | That ticker is skipped; the others are updated |
| Market closed | Price repeats; `direction` is `flat` |

**Not verified:** the client has not been run against the live API, which needs a paid key. Nanosecond timestamps match the 19-digit values in Massive's sample response. Before relying on the client, run this check from `backend/`:

```bash
uv run python -c "
import os
from massive import RESTClient
from app.market.massive_client import extract_price
client = RESTClient(api_key=os.environ['MASSIVE_API_KEY'], retries=0)
for s in client.get_snapshot_all('stocks', ['AAPL', 'BRK.B']):
    print(s.ticker, extract_price(s), s.prev_day)
"
```

## 8. Tracked tickers

The source tracks the watchlist **plus** all open positions. `remove_ticker()` is called only when a ticker is neither watched nor held.

### `tracking.py` (new)

```python
"""Keeps the market data source in step with the watchlist and positions."""

from __future__ import annotations

import sqlite3

from .interface import MarketDataSource


def load_tracked_tickers(conn: sqlite3.Connection, user_id: str = "default") -> list[str]:
    """Every ticker that is watched or held."""
    rows = conn.execute(
        "SELECT ticker FROM watchlist WHERE user_id = ? "
        "UNION SELECT ticker FROM positions WHERE user_id = ? ORDER BY ticker",
        (user_id, user_id),
    )
    return [row[0] for row in rows]


async def untrack_if_unused(
    conn: sqlite3.Connection, source: MarketDataSource, ticker: str, user_id: str = "default"
) -> None:
    """Stop pricing a ticker once it is neither watched nor held.

    Call after committing a watchlist removal or a sell that closes a position.
    """
    if ticker not in load_tracked_tickers(conn, user_id):
        await source.remove_ticker(ticker)
```

| Event | After the database commit |
|---|---|
| Startup | `source.start(load_tracked_tickers(conn))` |
| Watchlist add | `await source.add_ticker(ticker)` |
| Watchlist remove | `await untrack_if_unused(conn, source, ticker)` |
| Buy | Nothing: the ticker must already be tracked |
| Sell that closes the position | `await untrack_if_unused(conn, source, ticker)` |

Manual routes and LLM actions should share the same service functions, so this rule lives in one place. For example:

```python
async def remove_from_watchlist(conn, source, ticker: str) -> None:
    with conn:  # commits on success
        conn.execute("DELETE FROM watchlist WHERE user_id = 'default' AND ticker = ?", (ticker,))
    await untrack_if_unused(conn, source, ticker)
```

Trades read their price from the cache, which also enforces "the ticker must be tracked":

```python
price = cache.get_price(ticker)
if price is None:
    raise HTTPException(400, f"No price available for {ticker}")
```

## 9. Application wiring

### `app/main.py`

`init_db()` and `connect()` stand for whatever `app/db/` provides.

```python
"""FastAPI application wiring for market data."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.db import connect, init_db
from app.market import PriceCache, create_market_data_source, create_stream_router
from app.market.tracking import load_tracked_tickers

STATIC_DIR = Path("static")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()  # Before the source starts: it supplies the tickers
    conn = connect()
    tickers = load_tracked_tickers(conn)
    conn.close()

    await app.state.market_source.start(tickers)
    yield
    await app.state.market_source.stop()


app = FastAPI(title="FinAlly", lifespan=lifespan)
app.state.price_cache = PriceCache()
app.state.market_source = create_market_data_source(app.state.price_cache)

app.include_router(create_stream_router(app.state.price_cache))
# ... other /api routers ...

# Last: a mount at "/" catches every path not matched above it
if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
```

- **Register routers at module level, before the static mount.** The archived design added the SSE router inside `lifespan`, after the mount, where `/` would catch the request first.
- **Routes reach the cache and source** through `request.app.state.price_cache` and `request.app.state.market_source`.

### Shutdown

Uvicorn waits for open connections before it runs the shutdown half of `lifespan`, and SSE connections never end by themselves. In a test with one client connected, the server was still running 12 seconds after `SIGTERM`; with a 3-second limit it stopped cleanly in about 4. Docker kills a container after 10 seconds by default, so set the limit in the Dockerfile:

```dockerfile
CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "3"]
```

Uvicorn logs a `CancelledError` for each open stream when the limit is reached. This is expected.

## 10. Tests

The code in this document was run in a scratch copy of `backend/`: all 88 tests passed, made up of the existing suite with `test_massive.py` replaced, plus the files below. They live in `backend/tests/market/`.

### `test_daily_change.py` (new)

```python
"""Tests for reference_price and day_change_percent."""

from app.market.cache import PriceCache


def test_reference_is_first_price_and_does_not_move():
    cache = PriceCache()
    cache.update("AAPL", 190.0)
    cache.update("AAPL", 195.0)
    update = cache.update("AAPL", 191.0)
    assert update.reference_price == 190.0
    assert update.day_change_percent == 0.5263
    assert update.direction == "down"  # tick direction is independent


def test_explicit_reference_wins():
    cache = PriceCache()
    cache.update("AAPL", 191.0, reference_price=200.0)
    assert cache.get("AAPL").day_change_percent == -4.5
    assert cache.update("AAPL", 192.0).reference_price == 200.0


def test_remove_forgets_reference_and_bumps_version():
    cache = PriceCache()
    cache.update("AAPL", 190.0)
    version = cache.version
    cache.remove("AAPL")
    assert cache.version == version + 1
    assert cache.update("AAPL", 100.0).reference_price == 100.0


def test_to_dict_has_contract_fields():
    data = PriceCache().update("AAPL", 190.0).to_dict()
    assert set(data) == {
        "ticker", "price", "previous_price", "timestamp", "change",
        "change_percent", "direction", "reference_price", "day_change_percent",
    }  # fmt: skip
```

### `test_stream.py` (new)

```python
"""Tests for the SSE event generator."""

import json
from types import SimpleNamespace

from app.market.cache import PriceCache
from app.market.stream import _generate_events


class FakeRequest:
    client = SimpleNamespace(host="test")

    async def is_disconnected(self) -> bool:
        return False


def parse(event: str) -> dict:
    assert event.startswith("data: ") and event.endswith("\n\n")
    return json.loads(event.removeprefix("data: "))


async def test_stream_sends_updates_and_removals():
    cache = PriceCache()
    cache.update("AAPL", 190.0)
    events = _generate_events(cache, FakeRequest(), interval=0.01)

    assert await anext(events) == "retry: 1000\n\n"
    assert parse(await anext(events))["AAPL"]["day_change_percent"] == 0.0

    cache.update("AAPL", 191.0)
    assert parse(await anext(events))["AAPL"]["day_change_percent"] == 0.5263

    cache.remove("AAPL")
    assert parse(await anext(events)) == {}
    await events.aclose()
```

### `test_tracking.py` (new)

```python
"""Tests for ticker validation and tracking of watched and held tickers."""

import sqlite3

import pytest

from app.market import PriceCache, normalize_ticker
from app.market.simulator import SimulatorDataSource
from app.market.tracking import load_tracked_tickers, untrack_if_unused


@pytest.fixture
def conn():
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE watchlist (user_id TEXT, ticker TEXT);"
        "CREATE TABLE positions (user_id TEXT, ticker TEXT);"
        "INSERT INTO watchlist VALUES ('default', 'AAPL'), ('default', 'TSLA');"
        "INSERT INTO positions VALUES ('default', 'TSLA');"
    )
    yield conn
    conn.close()


async def test_held_ticker_survives_unwatch_until_sold(conn):
    cache = PriceCache()
    source = SimulatorDataSource(cache)
    await source.start(load_tracked_tickers(conn))
    assert source.get_tickers() == ["AAPL", "TSLA"]

    conn.execute("DELETE FROM watchlist WHERE ticker = 'TSLA'")
    await untrack_if_unused(conn, source, "TSLA")
    assert "TSLA" in cache  # still held

    conn.execute("DELETE FROM positions WHERE ticker = 'TSLA'")
    await untrack_if_unused(conn, source, "TSLA")
    assert "TSLA" not in cache
    await source.stop()


@pytest.mark.parametrize("raw,expected", [(" aapl ", "AAPL"), ("brk.b", "BRK.B"), ("V", "V")])
def test_normalize_valid(raw, expected):
    assert normalize_ticker(raw) == expected


@pytest.mark.parametrize("raw", ["", "TOOLONG", "AB1", "BRK.", "BRK.BB", "A B", "AAPL\nX"])
def test_normalize_invalid(raw):
    with pytest.raises(ValueError):
        normalize_ticker(raw)
```

### `test_massive.py` (replaces the existing file; optional track)

```python
"""Tests for MassiveDataSource against a local fake of the Massive API.

Real library objects are used on purpose: MagicMock accepts any attribute, which
hid two bugs in the first version of the client.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import pytest
from massive import RESTClient
from massive.rest.models import TickerSnapshot

from app.market.cache import PriceCache
from app.market.massive_client import MassiveDataSource, extract_price

NANOS = 1767225600500000000
SNAPSHOT_PATH = "/v2/snapshot/locale/us/markets/stocks/tickers"


def payload(ticker: str, **overrides) -> dict:
    """One entry of the API's `tickers` array."""
    data = {
        "ticker": ticker,
        "updated": NANOS,
        "lastTrade": {"p": 191.0, "s": 5, "t": NANOS},
        "min": {"c": 190.8},
        "day": {"c": 190.9},
        "prevDay": {"c": 190.0},
    }
    return data | overrides


@pytest.fixture
def api():
    """Fake Massive server. Set api.status / api.tickers; read api.paths."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            server.paths.append(self.path)
            if not self.path.startswith(SNAPSHOT_PATH + "?"):
                self.send_error(404)
                return
            self.send_response(server.status)
            self.end_headers()
            self.wfile.write(json.dumps({"status": "OK", "tickers": server.tickers}).encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.status, server.tickers, server.paths = 200, [], []
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def client(**kwargs):
        return RESTClient(base=f"http://127.0.0.1:{server.server_port}", **kwargs)

    with patch("app.market.massive_client.RESTClient", client):
        yield server
    server.shutdown()
    server.server_close()


class TestExtractPrice:
    def test_last_trade_with_nanosecond_timestamp(self):
        snap = TickerSnapshot.from_dict(payload("AAPL"))
        assert extract_price(snap) == (191.0, 1767225600.5)

    def test_plan_without_trades_uses_minute_bar(self):
        data = payload("AAPL")
        del data["lastTrade"]
        assert extract_price(TickerSnapshot.from_dict(data)) == (190.8, 1767225600.5)

    def test_zeroed_bars_fall_back_to_previous_close(self):
        data = payload("AAPL", lastTrade={}, min={"c": 0}, day={"c": 0})
        assert extract_price(TickerSnapshot.from_dict(data))[0] == 190.0

    def test_no_price(self):
        assert extract_price(TickerSnapshot.from_dict({"ticker": "AAPL"})) is None


class TestMassiveDataSource:
    async def test_start_populates_cache(self, api):
        api.tickers = [payload("AAPL")]
        cache = PriceCache()
        source = MassiveDataSource("key", cache)
        await source.start(["AAPL"])
        await source.stop()

        update = cache.get("AAPL")
        assert update.price == 191.0
        assert update.timestamp == 1767225600.5
        assert update.reference_price == 190.0  # previous close
        assert update.day_change_percent == 0.5263
        assert len(api.paths) == 1

    async def test_add_ticker_fetches_immediately(self, api):
        cache = PriceCache()
        source = MassiveDataSource("key", cache)
        await source.start([])
        api.tickers = [payload("PYPL")]
        await source.add_ticker("PYPL")
        await source.stop()
        assert cache.get_price("PYPL") == 191.0

    async def test_removed_ticker_is_not_written_back(self, api):
        api.tickers = [payload("AAPL"), payload("TSLA")]
        cache = PriceCache()
        source = MassiveDataSource("key", cache)
        await source.start(["AAPL", "TSLA"])
        await source.remove_ticker("TSLA")
        await source._poll(["AAPL", "TSLA"])  # a poll begun before the removal
        await source.stop()
        assert source.get_tickers() == ["AAPL"]
        assert "TSLA" not in cache

    @pytest.mark.parametrize("status", [401, 403, 429, 500])
    async def test_errors_keep_last_price_and_do_not_retry(self, api, status):
        api.tickers = [payload("AAPL")]
        cache = PriceCache()
        source = MassiveDataSource("key", cache)
        await source.start(["AAPL"])
        api.status = status
        api.paths.clear()
        await source._poll(["AAPL"])
        await source.stop()
        assert cache.get_price("AAPL") == 191.0
        assert len(api.paths) == 1

    async def test_stop_is_idempotent(self):
        source = MassiveDataSource("key", PriceCache())
        await source.stop()
        await source.stop()
```

## 11. Configuration

| Setting | Where | Default |
|---|---|---|
| `MASSIVE_API_KEY` | Environment | Unset: simulator |
| `update_interval` | `SimulatorDataSource` | 0.5 s |
| `event_probability` | `SimulatorDataSource` | 0.001 per ticker per tick |
| `poll_interval` | `MassiveDataSource` | 15 s |
| `interval` | `_generate_events()` | 0.5 s |
| `retry` | SSE stream | 1000 ms |

## 12. Implementation order

1. `models.py`, `cache.py` and `test_daily_change.py`
2. `stream.py` and `test_stream.py`
3. `tickers.py`, `tracking.py`, the `simulator.py` guard, `__init__.py` and `test_tracking.py`
4. `app/main.py`, once `app/db/` exists
5. Update `backend/CLAUDE.md` with the new fields and functions
6. Optional: `massive_client.py` and its tests
