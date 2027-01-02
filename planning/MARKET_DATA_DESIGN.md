# Market Data Backend: Detailed Design

Design and code for the market data subsystem in `backend/app/market/`: the unified API, the GBM simulator, the Massive REST client, the price cache and the SSE stream.

**Status.** A first version of this subsystem is already in the repo (see `MARKET_DATA_SUMMARY.md`). This document is the target design. It keeps that architecture and public API, and adds the fixes in [section 1](#1-what-changes-from-the-current-code). It supersedes `archive/MARKET_DATA_DESIGN.md`.

**Verification.** The modules and tests below are complete files unless marked as an excerpt. They were run together in a scratch copy of `backend/` against `massive` 2.2.0: 92 tests pass, `ruff check` is clean, and `app/main.py` streams prices under uvicorn. Massive was exercised through its real Python client against a local HTTP server, not against the live API. The code marked *illustrative* (section 10) has not been run.

## Contents

1. [What changes from the current code](#1-what-changes-from-the-current-code)
2. [Architecture](#2-architecture)
3. [Data model: `models.py`](#3-data-model-modelspy)
4. [Price cache: `cache.py`](#4-price-cache-cachepy)
5. [Unified interface and factory](#5-unified-interface-and-factory)
6. [Simulator](#6-simulator)
7. [Massive API](#7-massive-api)
8. [SSE stream: `stream.py`](#8-sse-stream-streampy)
9. [Application wiring: `main.py`](#9-application-wiring-mainpy)
10. [Using market data elsewhere](#10-using-market-data-elsewhere)
11. [Tests](#11-tests)
12. [Configuration](#12-configuration)
13. [Failure modes](#13-failure-modes)
14. [Open decisions](#14-open-decisions)

---

## 1. What changes from the current code

### Bugs: Massive mode currently delivers no prices

Both were reproduced with the real client. The existing tests miss them because they use `MagicMock`, which accepts any attribute name, and patch out the HTTP call.

| # | Problem | Fix |
|---|---|---|
| 1 | `market_type=SnapshotMarketType.STOCKS` is formatted into the URL as its member name, so the request goes to `/locale/global/markets/SnapshotMarketType.STOCKS/tickers` | Pass the string `"stocks"` |
| 2 | The code reads `last_trade.timestamp`, which does not exist. Every snapshot is skipped with a warning. The field is `sip_timestamp`, in **nanoseconds**, not milliseconds | Read `sip_timestamp / 1e9` |
| 3 | `last_trade` is missing on the Starter plan, so every ticker would be skipped there even with 1 and 2 fixed | Fall back to minute bar, day bar, previous day |
| 4 | The client retries 429s three times within about a second, so one rate-limited poll costs four requests | `retries=0`; the poll loop is the retry |
| 5 | A ticker removed while a poll is in flight is written back to the cache | Skip results for tickers no longer tracked |

### Gaps and smaller fixes

| Problem | Fix |
|---|---|
| PLAN.md section 10 needs a **daily change %**, but `change_percent` is only the change since the last tick | New `reference_price` and `day_change_percent` |
| Removing a ticker does not bump the cache version, so clients can keep showing it until the next price update (up to 15s with Massive) | `remove()` bumps the version |
| Massive normalizes tickers (`" aapl "` to `"AAPL"`), the simulator does not | Shared `normalize_ticker()` |
| The SSE router is a module-level object, so calling the factory twice registers the route twice | Create it inside the factory |
| An idle SSE connection sends nothing, so a proxy may close it | Keep-alive comment every 15s |
| PLAN.md calls the poll interval configurable, but no setting exists | Optional `MASSIVE_POLL_INTERVAL` |

Files touched: `models.py`, `cache.py`, `simulator.py`, `massive_client.py`, `factory.py`, `stream.py`, `__init__.py`. Unchanged: `interface.py`, `seed_prices.py`. New: `app/main.py`. All additions to the public API are backward compatible.

---

## 2. Architecture

```
MarketDataSource (ABC)
├── SimulatorDataSource   steps a GBM model every 0.5s     (default)
└── MassiveDataSource     polls a REST snapshot every 15s  (MASSIVE_API_KEY set)
          │ writes
          ▼
     PriceCache           latest PriceUpdate per ticker, thread-safe, versioned
          │ reads
          ├──► GET /api/stream/prices   (SSE)
          ├──► portfolio valuation
          └──► trade execution, watchlist, chat context
```

Three rules keep this simple:

1. **Sources push, consumers read the cache.** Nobody asks a source for a price, so the 0.5s and 15s cadences never leak downstream.
2. **`PriceUpdate` is the only type that leaves the package.** No Massive model or numpy type escapes.
3. **The cache holds only the latest value.** Sparklines accumulate in the browser and portfolio history lives in SQLite, so memory is bounded by the number of tickers.

```
backend/app/
├── main.py               FastAPI app and lifespan
└── market/
    ├── __init__.py       public API
    ├── models.py         PriceUpdate, normalize_ticker
    ├── cache.py          PriceCache
    ├── interface.py      MarketDataSource
    ├── factory.py        create_market_data_source
    ├── seed_prices.py    simulator constants
    ├── simulator.py      GBMSimulator, SimulatorDataSource
    ├── massive_client.py MassiveDataSource, extract_price
    └── stream.py         create_stream_router
```

Dependencies, all already in `pyproject.toml`: `fastapi`, `uvicorn[standard]`, `numpy`, `massive`.

---

## 3. Data model: `models.py`

```python
"""Data models for market data."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


def normalize_ticker(ticker: str) -> str:
    """Canonical ticker form used as the key everywhere: '  aapl ' -> 'AAPL'."""
    return ticker.strip().upper()


@dataclass(frozen=True, slots=True)
class PriceUpdate:
    """Immutable snapshot of a single ticker's price at a point in time."""

    ticker: str
    price: float
    previous_price: float
    timestamp: float = field(default_factory=time.time)  # Unix seconds
    reference_price: float | None = None  # Baseline for the daily change %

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
    def direction(self) -> str:
        """'up', 'down', or 'flat'."""
        if self.price > self.previous_price:
            return "up"
        elif self.price < self.previous_price:
            return "down"
        return "flat"

    @property
    def day_change_percent(self) -> float:
        """Percentage change from the reference price (previous close / session start)."""
        if not self.reference_price:
            return 0.0
        return round((self.price - self.reference_price) / self.reference_price * 100, 4)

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
            "day_change_percent": self.day_change_percent,
        }
```

- **Two different percentages.** `change_percent` and `direction` compare with the previous tick and drive the green/red flash. `day_change_percent` compares with `reference_price` and is the number to show in the watchlist.
- **Derived values are properties**, so they cannot disagree with the prices.
- `frozen=True` makes an update safe to share between threads and tasks without copying.

| Source | `reference_price` |
|---|---|
| Simulator | The ticker's first price since startup (its seed price) |
| Massive | Previous day's close (`prev_day.close`) |

---

## 4. Price cache: `cache.py`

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

        Automatically computes direction and change from the previous price.
        If this is the first update for the ticker, previous_price == price (direction='flat').

        reference_price is the baseline for the daily change %. If omitted, the
        ticker keeps its existing baseline; a new ticker uses its first price.
        """
        with self._lock:
            ts = time.time() if timestamp is None else timestamp
            prev = self._prices.get(ticker)
            previous_price = prev.price if prev else price
            if reference_price is None:
                reference_price = prev.reference_price if prev else price

            update = PriceUpdate(
                ticker=ticker,
                price=round(price, 2),
                previous_price=round(previous_price, 2),
                timestamp=ts,
                reference_price=reference_price,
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
                self._version += 1  # Let SSE clients see the removal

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

- **Version counter.** The SSE loop compares one integer to decide whether anything changed, rather than comparing prices.
- **`threading.Lock`, not `asyncio.Lock`.** Today both sources write from the event loop, since only the HTTP call runs in a thread. FastAPI runs `def` (non-async) route handlers in worker threads, however, and those will read the cache. The critical sections are a few dictionary operations.
- **Prices are rounded to cents here.** The simulator keeps its own unrounded state, so rounding does not accumulate.

```python
>>> cache = PriceCache()
>>> cache.update("AAPL", 190.00).direction
'flat'
>>> u = cache.update("AAPL", 191.90)
>>> u.direction, u.change, u.day_change_percent
('up', 1.9, 1.0)
>>> cache.get_price("UNKNOWN") is None
True
```

---

## 5. Unified interface and factory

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

Both implementations must honor the same contract:

| Call | Simulator | Massive |
|---|---|---|
| `start(tickers)` | Seeds the cache, then starts the loop | Waits for one poll (at most about 15s), then starts the loop |
| `add_ticker` | Price available immediately | Price available after the next poll |
| `add_ticker` on a made-up symbol | Gets a random price from $50 to $300 | Never gets a price |
| `remove_ticker` | Drops model state and cache entry | Drops ticker and cache entry |
| Error in the loop | Logged, next tick continues | Logged, next poll continues |

All methods run on the event loop. Call them from `async def` handlers only.

### `factory.py`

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

DEFAULT_POLL_INTERVAL = 15.0  # seconds


def create_market_data_source(price_cache: PriceCache) -> MarketDataSource:
    """Create the appropriate market data source based on environment variables.

    - MASSIVE_API_KEY set and non-empty → MassiveDataSource (real market data)
    - MASSIVE_POLL_INTERVAL → optional seconds between polls (default 15)
    - Otherwise → SimulatorDataSource (GBM simulation)

    Returns an unstarted source. Caller must await source.start(tickers).
    """
    api_key = os.environ.get("MASSIVE_API_KEY", "").strip()

    if api_key:
        interval = float(os.environ.get("MASSIVE_POLL_INTERVAL") or DEFAULT_POLL_INTERVAL)
        logger.info("Market data source: Massive API (real data)")
        return MassiveDataSource(api_key=api_key, price_cache=price_cache, poll_interval=interval)
    else:
        logger.info("Market data source: GBM Simulator")
        return SimulatorDataSource(price_cache=price_cache)
```

An invalid `MASSIVE_POLL_INTERVAL` raises `ValueError` at startup, which is better than silently polling at the wrong rate.

### `__init__.py`

```python
"""Market data subsystem for FinAlly.

Public API:
    PriceUpdate         - Immutable price snapshot dataclass
    normalize_ticker    - Canonical ticker form (strip + uppercase)
    PriceCache          - Thread-safe in-memory price store
    MarketDataSource    - Abstract interface for data providers
    create_market_data_source - Factory that selects simulator or Massive
    create_stream_router - FastAPI router factory for SSE endpoint
"""

from .cache import PriceCache
from .factory import create_market_data_source
from .interface import MarketDataSource
from .models import PriceUpdate, normalize_ticker
from .stream import create_stream_router

__all__ = [
    "PriceUpdate",
    "normalize_ticker",
    "PriceCache",
    "MarketDataSource",
    "create_market_data_source",
    "create_stream_router",
]
```

---

## 6. Simulator

### 6.1 The model

Each price follows geometric Brownian motion:

```
S(t+dt) = S(t) · exp( (μ − σ²/2)·dt + σ·√dt·Z )
```

`μ` is annual drift, `σ` annual volatility, and `Z` a standard normal draw. A 500ms tick as a fraction of a trading year is:

```
dt = 0.5 / (252 days × 6.5 h × 3600 s) ≈ 8.48e-8
```

**Worked example.** AAPL at $190 with σ = 0.22: one standard deviation per tick is `190 × 0.22 × √8.48e-8 ≈ $0.012`. Prices therefore move by about a cent per tick, and some ticks are flat after rounding. TSLA (σ = 0.50, $250) moves about $0.036.

**Correlation.** With correlation matrix `C` and its Cholesky factor `L` (`C = L·Lᵀ`), multiplying independent draws by `L` gives draws with correlation `C`. All pairs within tech use 0.6, within finance 0.5, and everything else, including TSLA, 0.3.

**Events.** On each tick, each ticker has a 0.1% chance of a sudden 2-5% move. With 10 tickers at 2 ticks per second, that is one event about every 50 seconds.

> **Events dominate volatility.** Over a simulated hour, AAPL's standard deviation is about 0.6% without events and 9% with them (measured over 60 runs each). This suits a short demo, but a container left running overnight will drift far from its seed prices. Lower `event_probability` for calmer behavior. Seeds are restored on restart.

### 6.2 `seed_prices.py` (unchanged)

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

If you change the correlations, keep the matrix positive definite, otherwise `np.linalg.cholesky` raises `LinAlgError`.

### 6.3 `simulator.py`

`GBMSimulator` is pure, synchronous math and can be tested without asyncio. `SimulatorDataSource` adds the loop and the cache.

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
from .models import normalize_ticker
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
    produces moves of roughly a cent per tick that accumulate naturally over time.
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

        # TSLA behaves independently of every sector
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
        ticker = normalize_ticker(ticker)
        if self._sim and ticker not in self._sim.get_tickers():
            self._sim.add_ticker(ticker)
            # Seed cache immediately so the ticker has a price right away
            price = self._sim.get_price(ticker)
            if price is not None:
                self._cache.update(ticker=ticker, price=price)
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

- **The cache is seeded before the loop starts**, so the first SSE message already has prices.
- **The Cholesky factor is rebuilt only when tickers change**, never on a tick. A 10-ticker step takes roughly 10µs, so it runs directly on the event loop.
- **Step it directly in tests** rather than sleeping:

```python
sim = GBMSimulator(["AAPL", "JPM"], event_probability=0)
for _ in range(7200):  # one simulated hour
    prices = sim.step()
```

---

## 7. Massive API

### 7.1 The endpoint

Massive is the new name of Polygon.io. One call returns every tracked ticker:

```
GET https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,MSFT
Authorization: Bearer <MASSIVE_API_KEY>
```

```json
{
  "status": "OK",
  "tickers": [{
    "ticker": "AAPL",
    "todaysChange": 2.5,
    "todaysChangePerc": 1.33,
    "updated": 1605192894630916600,
    "day":       {"o": 189.0, "h": 191.0, "l": 188.0, "c": 190.4, "v": 1000},
    "prevDay":   {"o": 187.0, "h": 189.0, "l": 186.0, "c": 188.0, "v": 1000},
    "min":       {"c": 190.45, "t": 1605192840000},
    "lastTrade": {"p": 190.5, "s": 5, "t": 1605192894630916600, "x": 4}
  }]
}
```

The Python client renames these fields. The names below were checked in the `massive` 2.2.0 source:

| JSON | Python | Unit |
|---|---|---|
| `lastTrade.p` | `snap.last_trade.price` | USD |
| `lastTrade.t` | `snap.last_trade.sip_timestamp` | **nanoseconds** |
| `min.c` | `snap.min.close` | USD |
| `min.t` | `snap.min.timestamp` | **milliseconds** |
| `day.c` | `snap.day.close` | USD, 0 before the open |
| `prevDay.c` | `snap.prev_day.close` | USD |
| `updated` | `snap.updated` | nanoseconds |

`archive/MASSIVE_API.md` is wrong on several of these, for example `last_trade.timestamp`, `day.previous_close` and `day.change_percent`. Use this table instead.

### 7.2 Plans

| Plan | Snapshot endpoint | `lastTrade` | Suggested interval |
|---|---|---|---|
| Basic (free, 5 calls/min) | **Not included** | n/a | Use the simulator |
| Starter | 15 minutes delayed | No | 15s |
| Developer | 15 minutes delayed | Yes | 5-15s |
| Advanced | Real time | Yes | 2-5s |

**This contradicts PLAN.md section 6**, which expects the free tier to work at a 15s interval. A free key will fail every poll and show no prices. See [section 14](#14-open-decisions).

Plan details come from search results for the [snapshot docs](https://massive.com/docs/rest/stocks/snapshots/full-market-snapshot) and the [pricing page](https://massive.com/pricing). Those pages could not be opened directly from the development environment, so confirm them before buying a plan.

### 7.3 `massive_client.py`

```python
"""Massive (formerly Polygon.io) API client for real market data."""

from __future__ import annotations

import asyncio
import logging

from massive import RESTClient
from massive.rest.models import TickerSnapshot

from .cache import PriceCache
from .interface import MarketDataSource
from .models import normalize_ticker

logger = logging.getLogger(__name__)


def extract_price(snap: TickerSnapshot) -> tuple[float, float | None] | None:
    """Return (price, unix_seconds) from the freshest populated field, or None.

    last_trade is absent on plans without trades, and the day bar is zero before
    the open, so fall back: last trade -> minute bar -> day bar -> previous day.
    Units differ: last_trade and updated are nanoseconds, min is milliseconds.
    """
    trade, minute = snap.last_trade, snap.min
    if trade and trade.price:
        return trade.price, trade.sip_timestamp / 1e9 if trade.sip_timestamp else None
    if minute and minute.close:
        return minute.close, minute.timestamp / 1e3 if minute.timestamp else None
    for bar in (snap.day, snap.prev_day):
        if bar and bar.close:
            return bar.close, snap.updated / 1e9 if snap.updated else None
    return None


class MassiveDataSource(MarketDataSource):
    """MarketDataSource backed by the Massive REST API.

    Polls GET /v2/snapshot/locale/us/markets/stocks/tickers for all tracked
    tickers in a single API call, then writes results to the PriceCache.
    Requires a plan that includes snapshots (Starter or above).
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
        # retries=0: the poll loop is the retry. The client's default of 3 would
        # turn one rate-limited poll into four requests within a second.
        self._client = RESTClient(
            api_key=self._api_key, connect_timeout=5.0, read_timeout=10.0, retries=0
        )
        self._tickers = list(dict.fromkeys(normalize_ticker(t) for t in tickers))

        # Do an immediate first poll so the cache has data right away
        await self._poll_once()

        self._task = asyncio.create_task(self._poll_loop(), name="massive-poller")
        logger.info(
            "Massive poller started: %d tickers, %.1fs interval",
            len(self._tickers),
            self._interval,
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
        ticker = normalize_ticker(ticker)
        if ticker not in self._tickers:
            self._tickers.append(ticker)
            logger.info("Massive: added ticker %s (will appear on next poll)", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        self._tickers = [t for t in self._tickers if t != ticker]
        self._cache.remove(ticker)
        logger.info("Massive: removed ticker %s", ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- Internal ---

    async def _poll_loop(self) -> None:
        """Poll on interval. First poll already happened in start()."""
        while True:
            await asyncio.sleep(self._interval)
            await self._poll_once()

    async def _poll_once(self) -> None:
        """Execute one poll cycle: fetch snapshots, update cache."""
        if not self._tickers or not self._client:
            return

        try:
            # The RESTClient is synchronous, so run it in a thread. Pass copies:
            # the event loop may change our state while the request is in flight.
            snapshots = await asyncio.to_thread(
                self._fetch_snapshots, self._client, list(self._tickers)
            )
        except Exception as e:
            # Don't re-raise: the loop retries on the next interval.
            # 401/403 = bad key or plan without snapshots, 429 = rate limit.
            logger.error("Massive poll failed: %s", e)
            return

        processed = 0
        for snap in snapshots:
            if snap.ticker not in self._tickers:
                continue  # Removed while the request was in flight
            extracted = extract_price(snap)
            if extracted is None:
                logger.warning("No usable price in snapshot for %s", snap.ticker)
                continue
            price, timestamp = extracted
            self._cache.update(
                ticker=snap.ticker,
                price=price,
                timestamp=timestamp,
                reference_price=(snap.prev_day.close or None) if snap.prev_day else None,
            )
            processed += 1
        logger.debug("Massive poll: updated %d/%d tickers", processed, len(self._tickers))

    @staticmethod
    def _fetch_snapshots(client: RESTClient, tickers: list[str]) -> list[TickerSnapshot]:
        """Synchronous call to the Massive REST API. Runs in a thread."""
        # Pass the plain string "stocks". SnapshotMarketType.STOCKS is formatted
        # into the URL as its member name, which requests a path that doesn't exist.
        return client.get_snapshot_all(market_type="stocks", tickers=tickers)
```

- **Price selection is a separate pure function**, because it is where the units and plan differences live.
- **A zero close counts as missing.** The day bar is zero before the open, and a $0 price must never reach trade execution.
- **The request runs in a thread** because the client is synchronous. It gets copies of its inputs, and only the event loop writes to the cache.
- **Cancelling during a request** returns immediately. The thread finishes by itself and its result is discarded.

### 7.4 Trying a real key

```bash
cd backend
MASSIVE_API_KEY=your-key uv run python - <<'PY'
from massive import RESTClient
from app.market.massive_client import extract_price

for snap in RESTClient(retries=0).get_snapshot_all("stocks", ["AAPL", "MSFT"]):
    print(snap.ticker, extract_price(snap))
PY
```

Run this once before relying on Massive mode, as it is the only check against the live API.

---

## 8. SSE stream: `stream.py`

```python
"""SSE streaming endpoint for live price updates."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from .cache import PriceCache

logger = logging.getLogger(__name__)

KEEPALIVE_SECONDS = 15.0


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
    changed. Sends a comment line when idle so proxies keep the connection open
    and a dead client is noticed. Stops when the client
    disconnects (detected via request.is_disconnected()).
    """
    # Tell the client to retry after 1 second if the connection drops
    yield "retry: 1000\n\n"

    last_version = -1
    last_sent = time.monotonic()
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
                last_sent = time.monotonic()
                prices = price_cache.get_all()
                data = {ticker: update.to_dict() for ticker, update in prices.items()}
                yield f"data: {json.dumps(data)}\n\n"
            elif time.monotonic() - last_sent >= KEEPALIVE_SECONDS:
                last_sent = time.monotonic()
                yield ": keep-alive\n\n"

            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        logger.info("SSE stream cancelled for: %s", client_ip)
```

### Wire format

Each message contains **all** tracked tickers, keyed by symbol. A client can therefore replace its state with each message, and a reconnecting client is up to date after one.

```
retry: 1000

data: {"AAPL": {"ticker": "AAPL", "price": 190.01, "previous_price": 190.0, "timestamp": 1798890176.77, "change": 0.01, "change_percent": 0.0053, "direction": "up", "day_change_percent": 0.0053}, "GOOGL": {...}}

: keep-alive
```

A ticker missing from a message has been removed. `{}` means nothing is tracked or no price has arrived yet.

### Browser client

```typescript
type PriceUpdate = {
  ticker: string;
  price: number;
  previous_price: number;
  timestamp: number; // Unix seconds
  change: number;
  change_percent: number; // since the last tick
  direction: "up" | "down" | "flat";
  day_change_percent: number; // show this one in the watchlist
};

const source = new EventSource("/api/stream/prices");
source.onopen = () => setStatus("connected");
source.onmessage = (e) => setPrices(JSON.parse(e.data) as Record<string, PriceUpdate>);
source.onerror = () =>
  setStatus(source.readyState === EventSource.CLOSED ? "disconnected" : "reconnecting");
```

To decide on a flash, compare with the last price **the client displayed**. The stream samples the cache, so a client can miss a tick, and `direction` only describes the latest one.

---

## 9. Application wiring: `main.py`

```python
"""FastAPI application entry point."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.market import PriceCache, create_market_data_source, create_stream_router

STATIC_DIR = Path(__file__).parent.parent / "static"


def load_tracked_tickers() -> list[str]:
    """Tickers to price: the watchlist plus any open position.

    Replace with the database query:
        SELECT ticker FROM watchlist WHERE user_id = 'default'
        UNION
        SELECT ticker FROM positions WHERE user_id = 'default' AND quantity > 0
    """
    return ["AAPL", "GOOGL", "MSFT", "AMZN", "TSLA", "NVDA", "META", "JPM", "V", "NFLX"]


def create_app() -> FastAPI:
    price_cache = PriceCache()
    source = create_market_data_source(price_cache)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        await source.start(load_tracked_tickers())
        try:
            yield
        finally:
            await source.stop()

    app = FastAPI(title="FinAlly", lifespan=lifespan)
    app.state.price_cache = price_cache
    app.state.market_source = source

    # API routers first: the "/" mount matches every path, so anything
    # registered after it is unreachable.
    app.include_router(create_stream_router(price_cache))
    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


app = create_app()
```

- **Routers must come before the `/` mount.** The static mount matches every path. The archived design added the stream router inside `lifespan`, which would place it after the mount and make it unreachable.
- **Track the watchlist plus open positions.** Otherwise a position whose ticker was removed from the watchlist has no price after a restart.
- **Use one worker process.** The cache is in memory, so each extra worker would simulate different prices.

Run it with:

```bash
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 3
```

Keep the timeout flag in the Docker `CMD`. An open SSE connection never finishes by itself: without the flag, uvicorn was still waiting when it was killed after 12 seconds; with it, shutdown took 3 seconds. For local development, add `--env-file ../.env`.

---

## 10. Using market data elsewhere

*Illustrative: `db`, `watched`, `position_quantity` and `TradeRequest` belong to components that do not exist yet.*

### Dependencies

```python
from typing import Annotated

from fastapi import Depends, Request

from app.market import MarketDataSource, PriceCache


def get_price_cache(request: Request) -> PriceCache:
    return request.app.state.price_cache


def get_market_source(request: Request) -> MarketDataSource:
    return request.app.state.market_source


Prices = Annotated[PriceCache, Depends(get_price_cache)]
Source = Annotated[MarketDataSource, Depends(get_market_source)]
```

### Trade execution

Read the price once and use that value for validation, the cash update and the trade record.

```python
@router.post("/api/portfolio/trade")
async def trade(body: TradeRequest, prices: Prices):
    ticker = normalize_ticker(body.ticker)
    price = prices.get_price(ticker)
    if price is None:
        raise HTTPException(400, f"No price available yet for {ticker}")
    ...  # validate cash or shares, write trade and position at `price`
```

### Portfolio valuation

Right after startup in Massive mode, a held ticker may have no price. Fall back to average cost rather than counting it as zero, which would put a false drop in the P&L chart.

```python
def total_value(cash: float, positions: list[Position], prices: PriceCache) -> float:
    return cash + sum(
        p.quantity * (prices.get_price(p.ticker) or p.avg_cost) for p in positions
    )
```

### Watchlist changes

Update the database first, then the source. Keep tracking a ticker while either the watchlist or a position needs it.

```python
@router.post("/api/watchlist")
async def add(body: WatchlistAdd, source: Source):
    ticker = normalize_ticker(body.ticker)
    db.add_to_watchlist(ticker)
    await source.add_ticker(ticker)


async def untrack_if_unused(ticker: str, source: MarketDataSource) -> None:
    if not db.watched(ticker) and db.position_quantity(ticker) == 0:
        await source.remove_ticker(ticker)


@router.delete("/api/watchlist/{ticker}")
async def remove(ticker: str, source: Source):
    ticker = normalize_ticker(ticker)
    db.remove_from_watchlist(ticker)
    await untrack_if_unused(ticker, source)
```

Call `untrack_if_unused` after a sell that closes a position too. The LLM chat must go through these same functions.

Because a held ticker can still appear in the stream after leaving the watchlist, **the frontend must take its watchlist from `GET /api/watchlist`**, not from the keys of the SSE message.

---

## 11. Tests

Main rule: **mock the network, not the client**. Real `TickerSnapshot` objects and a local HTTP server catch wrong field names and URLs, which `MagicMock` hides.

### `tests/market/test_massive_wire.py` (new)

```python
"""Tests MassiveDataSource through the real client against a local HTTP server."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import pytest
from massive import RESTClient
from massive.rest.models import TickerSnapshot

from app.market.cache import PriceCache
from app.market.massive_client import MassiveDataSource, extract_price

SNAPSHOT = {
    "ticker": "AAPL",
    "updated": 1605192894630916600,
    "day": {"o": 189.0, "h": 191.0, "l": 188.0, "c": 190.4, "v": 1000},
    "prevDay": {"o": 187.0, "h": 189.0, "l": 186.0, "c": 188.0, "v": 1000},
    "min": {"c": 190.45, "t": 1605192840000},
    "lastTrade": {"p": 190.5, "s": 5, "t": 1605192894630916600, "x": 4},
}


@pytest.fixture
def api():
    """Local stand-in for api.massive.com. Records paths; status is settable."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.paths.append(self.path)
            body = json.dumps({"status": "OK", "tickers": [SNAPSHOT]}).encode()
            self.send_response(self.server.status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.paths, server.status = [], 200
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"

    def client(**kwargs):
        return RESTClient(base=base, **kwargs)

    with patch("app.market.massive_client.RESTClient", client):
        yield server
    server.shutdown()
    server.server_close()


async def test_start_requests_correct_url_and_fills_cache(api):
    cache = PriceCache()
    source = MassiveDataSource("key", cache, poll_interval=60)
    await source.start(["aapl"])
    await source.stop()

    assert api.paths[0].startswith("/v2/snapshot/locale/us/markets/stocks/tickers?")
    assert "tickers=AAPL" in api.paths[0]
    update = cache.get("AAPL")
    assert update.price == 190.5
    assert update.timestamp == pytest.approx(1605192894.63)
    assert update.day_change_percent == pytest.approx(1.3298)


@pytest.mark.parametrize("status", [401, 403, 429, 500])
async def test_http_error_is_one_request_and_keeps_last_price(api, status):
    cache = PriceCache()
    source = MassiveDataSource("key", cache, poll_interval=60)
    await source.start(["AAPL"])
    api.paths.clear()
    api.status = status
    await source._poll_once()
    await source.stop()

    assert len(api.paths) == 1
    assert cache.get_price("AAPL") == 190.5


@pytest.mark.parametrize(
    ("missing", "expected"),
    [
        ([], (190.5, 1605192894.63)),
        (["lastTrade"], (190.45, 1605192840.0)),
        (["lastTrade", "min"], (190.4, 1605192894.63)),
        (["lastTrade", "min", "day"], (188.0, 1605192894.63)),
    ],
)
def test_price_fallback_order(missing, expected):
    data = {k: v for k, v in SNAPSHOT.items() if k not in missing}
    assert extract_price(TickerSnapshot.from_dict(data)) == pytest.approx(expected)


def test_zero_day_bar_is_not_a_price():
    snap = TickerSnapshot.from_dict({"ticker": "AAPL", "day": {"c": 0}, "prevDay": {"c": 188.0}})
    assert extract_price(snap) == (188.0, None)


def test_no_price_at_all():
    assert extract_price(TickerSnapshot.from_dict({"ticker": "AAPL"})) is None


async def test_ticker_removed_during_request_stays_removed():
    cache = PriceCache()
    source = MassiveDataSource("key", cache, poll_interval=60)
    source._tickers, source._client = ["AAPL"], object()

    def fetch(client, tickers):
        source._tickers = []  # As if remove_ticker() ran mid-request
        return [TickerSnapshot.from_dict(SNAPSHOT)]

    with patch.object(source, "_fetch_snapshots", fetch):
        await source._poll_once()
    assert cache.get("AAPL") is None
```

### `tests/market/test_massive.py` (excerpt: changes to the existing file)

Replace the mock helper, and change the timestamps from `1707580800000` to `1707580800000000000`:

```python
from massive.rest.models import TickerSnapshot


def _make_snapshot(ticker: str, price: float, timestamp_ns: int) -> TickerSnapshot:
    """Build a real client model, so a wrong field name fails the test."""
    return TickerSnapshot.from_dict(
        {"ticker": ticker, "lastTrade": {"p": price, "t": timestamp_ns}}
    )
```

In `test_malformed_snapshot_skipped`, use `bad_snap = TickerSnapshot.from_dict({"ticker": "BAD"})`.

### `tests/market/test_stream.py` (new)

```python
"""Tests for the SSE generator and router."""

import json
from types import SimpleNamespace
from unittest.mock import patch

from app.market import PriceCache, create_stream_router
from app.market.stream import _generate_events


class FakeRequest:
    client = SimpleNamespace(host="test")

    async def is_disconnected(self):
        return False


def _parse(event: str) -> dict:
    assert event.startswith("data: ") and event.endswith("\n\n")
    return json.loads(event[6:])


async def test_sends_retry_then_prices_then_removal():
    cache = PriceCache()
    cache.update("AAPL", 190.0)
    events = _generate_events(cache, FakeRequest(), interval=0.01)

    assert await anext(events) == "retry: 1000\n\n"
    assert _parse(await anext(events))["AAPL"]["price"] == 190.0
    cache.update("AAPL", 191.0)
    assert _parse(await anext(events))["AAPL"]["direction"] == "up"
    cache.remove("AAPL")
    assert _parse(await anext(events)) == {}
    await events.aclose()


async def test_keepalive_when_idle():
    with patch("app.market.stream.KEEPALIVE_SECONDS", 0.02):
        events = _generate_events(PriceCache(), FakeRequest(), interval=0.01)
        await anext(events)  # retry
        await anext(events)  # initial (empty) snapshot
        assert await anext(events) == ": keep-alive\n\n"
        await events.aclose()


def test_each_router_is_independent():
    assert len(create_stream_router(PriceCache()).routes) == 1
    assert len(create_stream_router(PriceCache()).routes) == 1
```

### `tests/market/test_reference_price.py` (new)

```python
"""Tests for the daily-change baseline and removal versioning."""

from app.market import PriceCache
from app.market.simulator import SimulatorDataSource


def test_first_price_is_the_default_baseline():
    cache = PriceCache()
    cache.update("AAPL", 100.0)
    cache.update("AAPL", 101.0)
    update = cache.update("AAPL", 102.0)
    assert update.change_percent == 0.9901  # vs. previous tick
    assert update.day_change_percent == 2.0  # vs. baseline


def test_explicit_baseline_wins_and_persists():
    cache = PriceCache()
    cache.update("AAPL", 110.0, reference_price=100.0)
    assert cache.update("AAPL", 120.0).day_change_percent == 20.0


def test_remove_bumps_version_only_when_present():
    cache = PriceCache()
    cache.update("AAPL", 100.0)
    before = cache.version
    cache.remove("NOPE")
    assert cache.version == before
    cache.remove("AAPL")
    assert cache.version == before + 1


async def test_simulator_normalizes_tickers():
    cache = PriceCache()
    source = SimulatorDataSource(cache)
    await source.start(["aapl"])
    await source.add_ticker(" pypl ")
    assert source.get_tickers() == ["AAPL", "PYPL"]
    await source.remove_ticker("pypl")
    assert "PYPL" not in cache
    await source.stop()
```

The other existing test files pass unmodified. Run everything with:

```bash
cd backend
uv run --extra dev pytest
```

---

## 12. Configuration

| Setting | Where | Default | Purpose |
|---|---|---|---|
| `MASSIVE_API_KEY` | environment | empty | Non-empty selects Massive |
| `MASSIVE_POLL_INTERVAL` | environment (new, optional) | 15 | Seconds between polls |
| `update_interval` | `SimulatorDataSource` | 0.5 | Seconds between ticks |
| `event_probability` | `SimulatorDataSource` | 0.001 | Chance of an event per ticker per tick |
| `interval` | `_generate_events` | 0.5 | How often the stream checks the cache |
| `KEEPALIVE_SECONDS` | `stream.py` | 15 | Idle time before a keep-alive |

`dt` is fixed for 500ms ticks. If you change `update_interval`, simulated time no longer matches wall-clock time, though prices stay valid.

---

## 13. Failure modes

| Situation | Behavior |
|---|---|
| Invalid key, or plan without snapshots (401/403) | Error logged on every poll; no prices; the SSE connection still looks healthy |
| Rate limited (429) or server error | That poll is skipped; last prices stay; retried at the next interval |
| Network hang | Request times out (5s connect, 10s read); startup is delayed by at most one attempt |
| Market closed | Last known price is used; `timestamp` shows its age |
| Ticker unknown to Massive | Absent from the response, so it never gets a price; trades return 400 |
| Empty watchlist | Simulator and poller idle; the stream sends `{}` and keep-alives |
| Simulator step raises | Logged with traceback; the loop continues |
| Browser disconnects | The generator stops; `EventSource` reconnects after 1s |

---

## 14. Open decisions

1. **Free Massive keys.** They cannot use the snapshot endpoint. This design logs the failure and shows no prices. Recommendation: correct PLAN.md section 6 and the README to say that Massive needs a Starter plan or above. Falling back to the simulator automatically is not recommended, because simulated prices would look real to someone who configured a key.
2. **Validating new tickers.** The simulator accepts any string as a ticker. Recommendation: have `POST /api/watchlist` reject anything that does not match `^[A-Z][A-Z.]{0,9}$`. That bounds junk from users and the LLM, but does not prove that a symbol exists.
