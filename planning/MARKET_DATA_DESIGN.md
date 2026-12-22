# Market Data Backend: Detailed Design

This is the implementation design for `backend/app/market/`: one interface, two data sources (simulator and Massive), a shared price cache, and the SSE stream that feeds the browser.

**Relationship to existing work.** This design is implemented in `backend/app/market/`. It keeps the architecture of the first version and fixes the defects listed in section 2, one of which left the Massive source unable to publish any price. In this document, "current code" means that first version. It supersedes `planning/archive/MARKET_DATA_DESIGN.md`.

**How the code was checked.** The listings in sections 4 to 11 match the code in the repo, except `app/main.py`, which waits for the database layer and was run only as a prototype. 98 tests pass with 98% coverage of `app/market`, `ruff` is clean, and the stream was exercised under a real uvicorn server. The Massive source ran through the real `massive` 2.2.0 SDK against a local fake server. It has **not** been run against the live Massive API, because no key was available.

## Contents

1. [Architecture](#1-architecture)
2. [Changes from the current code](#2-changes-from-the-current-code)
3. [Terms](#3-terms)
4. [Data model and ticker format](#4-data-model-and-ticker-format)
5. [Price cache](#5-price-cache)
6. [Unified interface and factory](#6-unified-interface-and-factory)
7. [Simulator](#7-simulator)
8. [Massive API source](#8-massive-api-source)
9. [SSE stream](#9-sse-stream)
10. [App wiring](#10-app-wiring)
11. [Keeping tickers in sync](#11-keeping-tickers-in-sync)
12. [Using prices in other routes](#12-using-prices-in-other-routes)
13. [Testing](#13-testing)
14. [Configuration and failure behavior](#14-configuration-and-failure-behavior)
15. [Implementation order and open decision](#15-implementation-order-and-open-decision)

---

## 1. Architecture

```
SimulatorDataSource (every 0.5s) ──┐
                                   ├─ writes ─> PriceCache ─ reads ─┬─> SSE /api/stream/prices
MassiveDataSource   (every 15s) ───┘                                ├─> portfolio valuation
        ▲                                                           └─> trade execution
        │ add / remove ticker
sync_tracked_tickers(watchlist + open positions)
```

Three rules hold it together:

1. **Sources write to the cache, and everyone else reads from it.** No route asks a source for a price.
2. **Exactly one source runs per process**, chosen at startup by `MASSIVE_API_KEY`.
3. **The database decides which tickers are tracked**: the watchlist plus every open position.

| File | Contents | Status |
|---|---|---|
| `models.py` | `PriceUpdate` | changed |
| `tickers.py` | `normalize_ticker()` | new |
| `cache.py` | `PriceCache` | changed |
| `interface.py` | `MarketDataSource` | docstrings only |
| `seed_prices.py` | Simulator constants | unchanged |
| `simulator.py` | `GBMSimulator`, `SimulatorDataSource` | changed |
| `massive_client.py` | `MassiveDataSource` | rewritten |
| `factory.py` | `create_market_data_source()` | changed |
| `tracking.py` | `sync_tracked_tickers()` | new |
| `stream.py` | SSE endpoint | changed |
| `__init__.py` | Public exports | changed |

## 2. Changes from the current code

### Defects

| # | Problem in the current code | Effect | Fix |
|---|---|---|---|
| 1 | Reads `last_trade.timestamp`. The SDK field is `sip_timestamp`. | Every snapshot is skipped with a warning, so **Massive mode shows no prices**. Tests miss it because `MagicMock` accepts any attribute name. | Section 8, and real SDK models in tests |
| 2 | Passes `SnapshotMarketType.STOCKS` to the SDK, which formats the enum into the URL. | The request goes to `/locale/global/markets/SnapshotMarketType.STOCKS/tickers`, which is not the documented path. | Pass the string `"stocks"` |
| 3 | Converts trade timestamps from milliseconds. They are nanoseconds. | Times would be wrong by a factor of a million once defect 1 is fixed. | `to_unix_seconds()` |
| 4 | Uses only `last_trade`, which some plans omit. | No price on those plans. | Fall back to minute, day, then previous-day bars |
| 5 | Leaves the SDK's 3 automatic retries on, including for HTTP 429. | One rate-limited poll sends 4 requests against a 5 per minute quota. | `retries=0` |
| 6 | The SDK creates a timeout and never applies it. | A stalled connection would hang the poller. | Set it on the connection pool |
| 7 | A ticker removed during a poll is written back when the poll returns. | It reappears in the stream until restart. | Check the tracked list before writing |
| 8 | `PriceCache.remove()` does not bump the version. | A removed ticker stays on screen until the next price change, up to 15s later on Massive. | Bump on removal, and send empty maps |
| 9 | The SSE router is a module global. | Each `create_stream_router()` call adds another route to the same router. | Create the router inside the function |

### Additions

| Addition | Reason |
|---|---|
| `previous_close`, `day_change`, `day_change_percent` | PLAN.md section 10 requires daily change % in the watchlist. The existing `change_percent` only covers the last tick. |
| `normalize_ticker()` in both sources | The simulator currently treats `aapl` and `AAPL` as different tickers. |
| Stable seed prices for unknown tickers | A held `PYPL` position currently restarts at a new random price each time the app restarts. |
| `MASSIVE_POLL_INTERVAL` | PLAN.md section 6 calls for a configurable interval. |
| SSE heartbeat | Keeps idle connections open when prices are not moving. |

All existing `PriceUpdate` fields and `PriceCache` methods keep their names and meaning.

## 3. Terms

| Term | Meaning |
|---|---|
| SSE (Server-Sent Events) | A long-lived HTTP response the server keeps writing to. Browsers read it with `EventSource`. |
| GBM (geometric Brownian motion) | The standard random-walk model for stock prices. Moves are percentages, so a price can never go below zero. |
| Drift (`mu`) | Expected yearly return. 0.05 is 5%. |
| Volatility (`sigma`) | How widely returns swing over a year. 0.22 is 22%. |
| Correlation | How closely two stocks move together, from 0 (unrelated) to 1 (identical). |
| Cholesky decomposition | A matrix factorization that turns independent random numbers into correlated ones. |
| Previous close | The last price of the prior trading day. Daily change is measured from it. |
| Bar | Summary of trading over a period: open, high, low, close, volume. |

---

## 4. Data model and ticker format

`PriceUpdate` is the only price type that leaves the package. It is frozen, so it can be shared between tasks and threads without copying. Derived values are properties, so they always agree with the stored prices.

There are two separate change measures. `change` and `direction` compare with the previous update and drive the green/red flash. `day_change` compares with the previous close and drives the watchlist's daily % column.

**`backend/app/market/models.py`**

```python
"""Data models for market data."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


def _percent(change: float, base: float) -> float:
    return round(change / base * 100, 4) if base else 0.0


@dataclass(frozen=True, slots=True)
class PriceUpdate:
    """Immutable snapshot of a single ticker's price at a point in time."""

    ticker: str
    price: float
    previous_price: float
    timestamp: float = field(default_factory=time.time)  # Unix seconds
    previous_close: float | None = None  # Baseline for the daily change

    @property
    def change(self) -> float:
        """Absolute change since the previous update (drives the flash)."""
        return round(self.price - self.previous_price, 4)

    @property
    def change_percent(self) -> float:
        """Percentage change since the previous update."""
        return _percent(self.price - self.previous_price, self.previous_price)

    @property
    def direction(self) -> str:
        """'up', 'down', or 'flat' relative to the previous update."""
        if self.price > self.previous_price:
            return "up"
        if self.price < self.previous_price:
            return "down"
        return "flat"

    @property
    def day_change(self) -> float | None:
        """Absolute change since the previous close, or None if unknown."""
        if self.previous_close is None:
            return None
        return round(self.price - self.previous_close, 4)

    @property
    def day_change_percent(self) -> float | None:
        """Percentage change since the previous close, or None if unknown."""
        if self.previous_close is None:
            return None
        return _percent(self.price - self.previous_close, self.previous_close)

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
            "day_change": self.day_change,
            "day_change_percent": self.day_change_percent,
        }
```

All symbols pass through one function. Routes should call it too and turn `ValueError` into HTTP 422. The pattern covers symbols such as `BRK.B`, and it rejects commas, which would otherwise split into extra tickers in the Massive request.

**`backend/app/market/tickers.py`**

```python
"""Ticker symbol normalization shared by every entry point."""

from __future__ import annotations

import re

_TICKER_RE = re.compile(r"[A-Z][A-Z0-9.\-]{0,9}")


def normalize_ticker(raw: str) -> str:
    """Return the canonical form ('  aapl ' -> 'AAPL'). Raises ValueError if invalid."""
    ticker = raw.strip().upper()
    if not _TICKER_RE.fullmatch(ticker):
        raise ValueError(f"Invalid ticker symbol: {raw!r}")
    return ticker
```

## 5. Price cache

The cache holds only the latest price per ticker, so memory use is bounded by the number of tickers. A `threading.Lock` keeps each operation atomic whether the caller is on the event loop or in a worker thread. It is held only for a dictionary operation, so it never meaningfully blocks the loop.

`version` increases on every visible change. `snapshot()` returns the version and prices under one lock. Reading them separately would allow a write to land in between.

**`backend/app/market/cache.py`**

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
        self._version: int = 0  # Bumped on every visible change, removals included

    def update(
        self,
        ticker: str,
        price: float,
        timestamp: float | None = None,
        previous_close: float | None = None,
    ) -> PriceUpdate:
        """Record a new price for a ticker. Returns the created PriceUpdate.

        The first update for a ticker has previous_price == price ('flat').
        If previous_close is omitted, the last known value is carried forward.
        """
        with self._lock:
            prev = self._prices.get(ticker)
            if previous_close is None and prev is not None:
                previous_close = prev.previous_close

            update = PriceUpdate(
                ticker=ticker,
                price=round(price, 2),
                previous_price=prev.price if prev else round(price, 2),
                timestamp=time.time() if timestamp is None else timestamp,
                previous_close=None if previous_close is None else round(previous_close, 2),
            )
            self._prices[ticker] = update
            self._version += 1
            return update

    def get(self, ticker: str) -> PriceUpdate | None:
        """Get the latest price for a single ticker, or None if unknown."""
        with self._lock:
            return self._prices.get(ticker)

    def get_price(self, ticker: str) -> float | None:
        """Convenience: get just the price float, or None."""
        update = self.get(ticker)
        return update.price if update else None

    def get_all(self) -> dict[str, PriceUpdate]:
        """Snapshot of all current prices. Returns a shallow copy."""
        with self._lock:
            return dict(self._prices)

    def snapshot(self) -> tuple[int, dict[str, PriceUpdate]]:
        """Version and prices read atomically, for change detection."""
        with self._lock:
            return self._version, dict(self._prices)

    def remove(self, ticker: str) -> None:
        """Remove a ticker. Bumps the version so SSE clients see it disappear."""
        with self._lock:
            if self._prices.pop(ticker, None) is not None:
                self._version += 1

    @property
    def version(self) -> int:
        """Current version counter."""
        with self._lock:
            return self._version

    def __len__(self) -> int:
        with self._lock:
            return len(self._prices)

    def __contains__(self, ticker: str) -> bool:
        with self._lock:
            return ticker in self._prices
```

Example:

```python
cache = PriceCache()
cache.update("AAPL", 190.00, previous_close=188.00)
update = cache.update("AAPL", 191.00)     # previous_close carries forward

update.direction            # "up"
update.change               # 1.0
update.day_change           # 3.0
update.day_change_percent   # 1.5957
cache.get_price("NOPE")     # None
```

## 6. Unified interface and factory

The interface controls which tickers are tracked and when updates run. It has no `get_price()`, which keeps rule 1 from section 1 enforceable.

**`backend/app/market/interface.py`**

```python
"""Abstract interface for market data sources."""

from __future__ import annotations

from abc import ABC, abstractmethod


class MarketDataSource(ABC):
    """Contract for market data providers.

    Implementations push price updates into a shared PriceCache on their own
    schedule. Downstream code never calls the data source directly for prices;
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
        Calling start() on a running source raises RuntimeError.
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

        The simulator prices it immediately; Massive prices it on the next poll.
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

The two implementations differ in one way callers must handle: when a newly added ticker gets its first price.

| | Simulator | Massive |
|---|---|---|
| Update cadence | 0.5s | 15s by default |
| First price after `add_ticker()` | Immediate | Next successful poll |
| Unknown symbol | Accepted, given an invented price | Accepted, never priced, logged each poll |
| Previous close | The starting price | `prevDay.c` from the API |

**`backend/app/market/factory.py`**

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
```

The factory reads the process environment only. Docker supplies it through `--env-file .env`. For local runs, use `uv run --env-file ../.env uvicorn app.main:app`.

**`backend/app/market/__init__.py`**

```python
"""Market data subsystem for FinAlly.

Public API:
    PriceUpdate         - Immutable price snapshot dataclass
    PriceCache          - Thread-safe in-memory price store
    MarketDataSource    - Abstract interface for data providers
    create_market_data_source - Factory that selects simulator or Massive
    create_stream_router - FastAPI router factory for SSE endpoint
    sync_tracked_tickers - Reconciles the source with watchlist + positions
    normalize_ticker    - Canonical ticker form, raises ValueError if invalid
"""

from .cache import PriceCache
from .factory import create_market_data_source
from .interface import MarketDataSource
from .models import PriceUpdate
from .stream import create_stream_router
from .tickers import normalize_ticker
from .tracking import sync_tracked_tickers

__all__ = [
    "PriceUpdate",
    "PriceCache",
    "MarketDataSource",
    "create_market_data_source",
    "create_stream_router",
    "sync_tracked_tickers",
    "normalize_ticker",
]
```

## 7. Simulator

### The math

Each tick moves every price by:

```
S(t+dt) = S(t) * exp((mu - sigma²/2) * dt + sigma * sqrt(dt) * Z)
```

`dt` is half a second as a fraction of a trading year: `0.5 / (252 days * 6.5 hours * 3600) ≈ 8.48e-8`.

Worked example for AAPL at $190 with `sigma = 0.22`: a typical move is `190 * 0.22 * sqrt(8.48e-8) ≈ $0.012`. That rounds to about a cent, so roughly 70% of ticks change the displayed price (measured over 20,000 ticks) and the rest are flat.

`Z` is a correlated random number. With correlation matrix `C` and `L = cholesky(C)`, multiplying independent draws by `L` gives draws that move together:

| Pair | Correlation |
|---|---|
| Two tech stocks | 0.6 |
| JPM and V | 0.5 |
| TSLA with anything | 0.3 |
| Any other pair | 0.3 |

### Random events

Each ticker has a 0.1% chance per tick of a sudden 2% to 5% jump. With 10 tickers that is about one event every 50 seconds.

These events dominate long-run movement. Over 6.5 hours of running, AAPL's simulated price spread (standard deviation) is about 1.2% to 1.4% from GBM alone and about 23% to 25% with events on. That suits a short demo with visible drama. For realistic daily ranges, pass a smaller `event_probability`; `0` turns events off.

### Previous close

The simulator has no trading calendar, so the starting price serves as the previous close. Daily change % therefore means change since the simulator started (or since the ticker was added), and begins at 0%.

Simulated prices reset to their seeds on restart while positions persist in SQLite, so P&L jumps on restart. This is accepted for a demo.

**`backend/app/market/seed_prices.py`**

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

**`backend/app/market/simulator.py`**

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
from .tickers import normalize_ticker

logger = logging.getLogger(__name__)


def seed_price(ticker: str) -> float:
    """Starting price: the known seed, else a stable pseudo-random $50-$300.

    crc32 is used because it gives the same answer in every process (the
    built-in hash() is salted), so a custom ticker restarts at the same price.
    """
    if ticker in SEED_PRICES:
        return SEED_PRICES[ticker]
    return 50.0 + zlib.crc32(ticker.encode()) % 25_001 / 100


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

        This is the hot path, called every 500ms. Keep it fast.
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
        self._prices[ticker] = seed_price(ticker)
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

        # TSLA is deliberately in no group and gets its own coefficient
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
        if self._task is not None:
            raise RuntimeError("Simulator already started")
        tickers = [normalize_ticker(t) for t in tickers]
        self._sim = GBMSimulator(
            tickers=tickers,
            event_probability=self._event_prob,
        )
        # Seed the cache with initial prices so SSE has data immediately
        for ticker in self._sim.get_tickers():
            self._seed_cache(ticker)
        self._task = asyncio.create_task(self._run_loop(), name="simulator-loop")
        logger.info("Simulator started with %d tickers", len(self.get_tickers()))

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
            self._seed_cache(ticker)  # Tradable right away, no wait for a tick
            logger.info("Simulator: added ticker %s", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        if self._sim:
            self._sim.remove_ticker(ticker)
        self._cache.remove(ticker)
        logger.info("Simulator: removed ticker %s", ticker)

    def get_tickers(self) -> list[str]:
        return self._sim.get_tickers() if self._sim else []

    def _seed_cache(self, ticker: str) -> None:
        """Publish the starting price, which doubles as the 'previous close'."""
        price = self._sim.get_price(ticker)
        self._cache.update(ticker=ticker, price=price, previous_close=price)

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

Notes:

- `GBMSimulator` has no async code or I/O, so its math can be tested directly.
- It keeps full-precision prices internally and rounds only its output. Feeding rounded prices back in would erase the sub-cent moves.
- The loop catches exceptions on each step, so one bad tick cannot stop the feed.
- Adding or removing a ticker rebuilds the matrix. The cost is negligible for the tens of tickers expected here.

## 8. Massive API source

### Request

One call covers every tracked ticker:

```
GET https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,GOOGL
Authorization: Bearer <MASSIVE_API_KEY>
```

A trimmed response, with the SDK attribute for each field we read:

```jsonc
{
  "tickers": [{
    "ticker": "AAPL",                  // snap.ticker
    "updated": 1707580800000000000,    // snap.updated                    (ns)
    "lastTrade": {
      "p": 190.50,                     // snap.last_trade.price
      "t": 1707580800123456789         // snap.last_trade.sip_timestamp   (ns)
    },
    "min": {
      "c": 190.45,                     // snap.min.close
      "t": 1707580740000               // snap.min.timestamp              (ms)
    },
    "day": { "c": 190.40 },            // snap.day.close
    "prevDay": { "c": 189.00 }         // snap.prev_day.close
  }]
}
```

The attribute names come from the SDK source. The timestamp units could not be confirmed against the live field definitions, so `to_unix_seconds()` works the unit out from the size of the number.

### Plans and limits

| Topic | What Massive's published material says | Design consequence |
|---|---|---|
| Free Basic plan | 5 calls per minute. Data is end-of-day, so the current trading day is unavailable. | 15s polling uses 4 calls per minute |
| Snapshot on Basic | "Included in select Stocks plans." **We could not confirm that Basic is one of them.** | A 403 is logged and survived. See the open decision in section 15. |
| `lastTrade` and `lastQuote` | Left out on plans without trade and quote data, such as Starter. | The price fallback order below |
| Starter delay | 15 minutes. | `timestamp` carries the market time, so the UI can show data age |
| Daily reset | Snapshot data is cleared once a day before the new session. The published time has changed recently. | Zero or missing bars are skipped, without depending on a specific time |

Sources: [full market snapshot](https://massive.com/docs/rest/stocks/snapshots/full-market-snapshot), [stocks overview](https://massive.com/docs/rest/stocks/overview), [missing snapshot fields](https://massive.com/knowledge-base/article/does-massive-have-an-endpoint-that-returns-the-latest-trades-quotes-and-aggregates-in-one-request), [Basic plan timing](https://massive.com/knowledge-base/article/on-the-free-basic-plan-when-can-i-pull-the-previous-trading-days-data). These were read through search summaries because the site is blocked from the build environment, so recheck them before choosing a plan.

### Price selection

The first positive value wins:

1. `last_trade.price`
2. `min.close`, the latest minute bar
3. `day.close`
4. `prev_day.close`, which keeps the screen populated before the market opens

**`backend/app/market/massive_client.py`**

```python
"""Massive (formerly Polygon.io) REST client for real market data."""

from __future__ import annotations

import asyncio
import logging

from massive import RESTClient
from massive.rest.models import TickerSnapshot

from .cache import PriceCache
from .interface import MarketDataSource
from .tickers import normalize_ticker

logger = logging.getLogger(__name__)


def to_unix_seconds(ts: float) -> float:
    """Convert a s/ms/us/ns Unix timestamp to seconds, judging unit by magnitude.

    Massive mixes units inside one snapshot: trades and 'updated' are in
    nanoseconds, minute bars are in milliseconds.
    """
    for threshold, divisor in ((1e17, 1e9), (1e14, 1e6), (1e11, 1e3)):
        if ts >= threshold:
            return ts / divisor
    return float(ts)


def extract_price(snap: TickerSnapshot) -> tuple[float, float | None] | None:
    """Return (price, unix_seconds or None) from the freshest usable field.

    Order: last trade, minute bar, day bar, previous day's bar. Trades are only
    present on plans that include trade data, and bars are empty or zero between
    the daily reset and the first trade of the session.
    """
    candidates = (
        (snap.last_trade, "price", "sip_timestamp"),
        (snap.min, "close", "timestamp"),
        (snap.day, "close", None),
        (snap.prev_day, "close", None),
    )
    for source, price_field, ts_field in candidates:
        price = getattr(source, price_field, None)
        if price:
            ts = getattr(source, ts_field, None) if ts_field else snap.updated
            return float(price), to_unix_seconds(ts) if ts else None
    return None


class MassiveDataSource(MarketDataSource):
    """MarketDataSource that polls the full market snapshot endpoint.

    One GET /v2/snapshot/locale/us/markets/stocks/tickers call covers every
    tracked ticker, so the request rate does not depend on watchlist size.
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
        if self._task is not None:
            raise RuntimeError("Massive poller already started")
        self._tickers = list(dict.fromkeys(normalize_ticker(t) for t in tickers))
        self._client = self._create_client()

        await self._poll_once()  # Cache has data before the app serves traffic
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
            logger.info("Massive: added ticker %s (priced on next poll)", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        self._tickers = [t for t in self._tickers if t != ticker]
        self._cache.remove(ticker)
        logger.info("Massive: removed ticker %s", ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- Internals ---

    def _create_client(self) -> RESTClient:
        # retries=0: the SDK retries 429s immediately, spending more of the quota.
        # Our poll loop is the retry mechanism.
        client = RESTClient(api_key=self._api_key, retries=0)
        # The SDK (2.2.0) builds client.timeout but never passes it to urllib3,
        # so a stalled connection would hang the poller forever without this.
        client.client.connection_pool_kw["timeout"] = client.timeout
        return client

    async def _poll_loop(self) -> None:
        """Poll on interval. The first poll already happened in start()."""
        while True:
            await asyncio.sleep(self._interval)
            await self._poll_once()

    async def _poll_once(self) -> None:
        """Fetch one snapshot and publish it. Never raises: the loop must survive."""
        if not self._tickers or not self._client:
            return
        try:
            # The SDK is synchronous, so keep it off the event loop. Pass a copy:
            # the list may change while the thread is running.
            snapshots = await asyncio.to_thread(self._fetch_snapshots, list(self._tickers))
            self._publish(snapshots)
        except Exception as e:  # BadResponse (401/403/429/5xx), network, timeout
            logger.error("Massive poll failed, retrying in %.0fs: %s", self._interval, e)

    def _fetch_snapshots(self, tickers: list[str]) -> list[TickerSnapshot]:
        """Blocking API call. Runs in a worker thread."""
        # Pass the string, not SnapshotMarketType.STOCKS: the SDK formats this
        # value straight into the URL and a plain Enum renders incorrectly.
        return self._client.get_snapshot_all(market_type="stocks", tickers=tickers)

    def _publish(self, snapshots: list[TickerSnapshot]) -> None:
        """Write usable snapshots to the cache. Runs on the event loop."""
        for snap in snapshots:
            # A ticker removed mid-request must not reappear in the cache.
            if snap.ticker not in self._tickers:
                continue
            quote = extract_price(snap)
            if quote is None:
                logger.warning("Massive: no usable price for %s", snap.ticker)
                continue
            price, timestamp = quote
            self._cache.update(
                ticker=snap.ticker,
                price=price,
                timestamp=timestamp,
                previous_close=getattr(snap.prev_day, "close", None) or None,
            )
        missing = [t for t in self._tickers if t not in self._cache]
        if missing:
            logger.warning("Massive: still no price for %s", ", ".join(missing))
```

Notes:

- **Threads.** The network call runs in a worker thread and cache writes run on the event loop. `stop()` cancels the task, so nothing is published after it returns, even if a request is still finishing in its thread.
- **Startup.** `start()` waits for the first poll. A slow API can delay startup by up to about 20s (10s to connect, 10s to read). A failing one does not prevent startup.
- **SDK upgrades.** The timeout line relies on `client.client`, an SDK implementation detail. Recheck it whenever `massive` is upgraded.

## 9. SSE stream

### Contract

`GET /api/stream/prices` returns `text/event-stream`. Each event carries the **full map** of tracked tickers:

```
retry: 1000

data: {"AAPL": {"ticker": "AAPL", "price": 189.98, "previous_price": 189.96,
       "timestamp": 1797901825.97, "change": 0.02, "change_percent": 0.0105,
       "direction": "up", "previous_close": 190.0, "day_change": -0.02,
       "day_change_percent": -0.0105}, "GOOGL": {...}}

: keep-alive
```

(The `data:` payload is a single line on the wire. It is wrapped here for reading.)

- A full map makes reconnects trivial, because the next event is always complete state. A ticker missing from the map has been removed.
- `previous_close`, `day_change` and `day_change_percent` can be `null` when unknown.
- `timestamp` is Unix **seconds**. JavaScript dates need `timestamp * 1000`.
- An event is sent only when the cache version changed. After 15s of silence a comment line is sent, which `EventSource` ignores.
- Updates between two stream reads are merged into the latest one. Clients get current state and may miss intermediate ticks.

**`backend/app/market/stream.py`**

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


def create_stream_router(price_cache: PriceCache) -> APIRouter:
    """Create the SSE router bound to a price cache (no globals)."""
    router = APIRouter(prefix="/api/stream", tags=["streaming"])

    @router.get("/prices")
    async def stream_prices(request: Request) -> StreamingResponse:
        """Stream every tracked price as one JSON object keyed by ticker."""
        return StreamingResponse(
            _generate_events(price_cache, request),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",  # Disable nginx buffering if proxied
            },
        )

    return router


async def _generate_events(
    price_cache: PriceCache,
    request: Request,
    interval: float = 0.5,
    heartbeat: float = 15.0,
) -> AsyncGenerator[str, None]:
    """Yield a full price map whenever the cache changes, until disconnect."""
    yield "retry: 1000\n\n"  # Browser reconnects 1s after a drop

    last_version = -1
    last_sent = time.monotonic()
    while not await request.is_disconnected():
        version, prices = price_cache.snapshot()
        if version != last_version:
            last_version = version
            last_sent = time.monotonic()
            payload = json.dumps({t: u.to_dict() for t, u in prices.items()})
            yield f"data: {payload}\n\n"
        elif time.monotonic() - last_sent >= heartbeat:
            last_sent = time.monotonic()
            yield ": keep-alive\n\n"  # Comment line, ignored by EventSource
        await asyncio.sleep(interval)
    logger.info("SSE client disconnected")
```

### Browser usage

```typescript
interface PriceUpdate {
  ticker: string;
  price: number;
  previous_price: number;
  timestamp: number; // Unix seconds
  change: number;
  change_percent: number;
  direction: "up" | "down" | "flat";
  previous_close: number | null;
  day_change: number | null;
  day_change_percent: number | null;
}

const source = new EventSource("/api/stream/prices");

source.onopen = () => setStatus("connected");
source.onmessage = (event) => {
  const prices: Record<string, PriceUpdate> = JSON.parse(event.data);
  replacePrices(prices); // Replace the whole map so removed tickers disappear
};
source.onerror = () =>
  setStatus(source.readyState === EventSource.CLOSED ? "disconnected" : "reconnecting");
```

On Massive, consecutive events can repeat a price whose market has not moved. Flash on `direction`, which is `"flat"` in that case.

## 10. App wiring

Two ordering rules matter:

- **Register API routers before mounting static files at `/`.** That mount matches every path, so a router added later, including one added inside `lifespan`, is unreachable.
- **Create the cache before the app starts and the source inside `lifespan`.** The router needs the cache at registration time. The source needs a running event loop.

**`backend/app/main.py`** (market data parts; `app.db` is a separate component)

```python
"""FastAPI application: wiring for the market data subsystem."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.db import load_tracked_tickers
from app.market import PriceCache, create_market_data_source, create_stream_router

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def create_app() -> FastAPI:
    price_cache = PriceCache()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        source = create_market_data_source(price_cache)
        app.state.market_source = source
        await source.start(await load_tracked_tickers())
        try:
            yield
        finally:
            await source.stop()

    app = FastAPI(title="FinAlly", lifespan=lifespan)
    app.state.price_cache = price_cache

    # API routers first. The "/" mount matches every path, so anything
    # registered after it is unreachable.
    app.include_router(create_stream_router(price_cache))
    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


app = create_app()
```

`load_tracked_tickers()` belongs to the database layer. It returns the union the source must track:

```sql
SELECT ticker FROM watchlist WHERE user_id = 'default'
UNION
SELECT ticker FROM positions WHERE user_id = 'default' AND quantity > 0;
```

SSE connections never finish by themselves, and uvicorn waits for open connections on shutdown. Give it a limit so `docker stop` is quick:

```dockerfile
CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "3"]
```

Run **one** uvicorn worker. Each worker would have its own cache and its own simulator, so prices would differ between requests.

## 11. Keeping tickers in sync

The tracked set must always equal the watchlist plus open positions. Handling each case separately (remove from the watchlist while holding shares, sell the last share of an unwatched ticker, and so on) is easy to get wrong. One reconcile function covers them all.

**`backend/app/market/tracking.py`**

```python
"""Keeps the active data source in step with the database."""

from __future__ import annotations

from collections.abc import Iterable

from .interface import MarketDataSource


async def sync_tracked_tickers(source: MarketDataSource, wanted: Iterable[str]) -> None:
    """Make the source track exactly `wanted` (watchlist plus open positions)."""
    target = set(wanted)
    current = set(source.get_tickers())
    for ticker in sorted(target - current):
        await source.add_ticker(ticker)
    for ticker in sorted(current - target):
        await source.remove_ticker(ticker)
```

Call it after **every** committed change to the watchlist or positions, whether made by a route or by the AI chat:

```python
await sync_tracked_tickers(source, await load_tracked_tickers())
```

| Event | Result |
|---|---|
| Add PYPL to the watchlist | Starts tracking |
| Remove PYPL while holding shares | Still tracked, so P&L keeps updating |
| Remove PYPL with no shares | Stops tracking and leaves the stream |
| Sell the last share, not on the watchlist | Stops tracking |
| Sell the last share, on the watchlist | Still tracked |

Positions held off the watchlist still appear in the stream. The frontend should list watchlist rows from `GET /api/watchlist` and use the stream only for their prices.

## 12. Using prices in other routes

These are integration sketches for the agents building those routes. Database helper names are placeholders, and this section was not run.

```python
from fastapi import APIRouter, HTTPException, Request

from app.market import normalize_ticker, sync_tracked_tickers

router = APIRouter(prefix="/api")


def parse_ticker(raw: str) -> str:
    try:
        return normalize_ticker(raw)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/watchlist")
async def add_to_watchlist(body: WatchlistAdd, request: Request):
    state = request.app.state
    ticker = parse_ticker(body.ticker)
    await db.add_watchlist_entry(ticker)
    await sync_tracked_tickers(state.market_source, await db.load_tracked_tickers())
    update = state.price_cache.get(ticker)  # None until the next poll on Massive
    return {"ticker": ticker, "price": update.price if update else None}


@router.post("/portfolio/trade")
async def trade(body: TradeRequest, request: Request):
    state = request.app.state
    ticker = parse_ticker(body.ticker)
    await state.market_source.add_ticker(ticker)  # No-op if already tracked
    price = state.price_cache.get_price(ticker)
    if price is None:
        raise HTTPException(409, f"No price for {ticker} yet. Try again in a few seconds.")
    result = await db.execute_trade(ticker, body.side, body.quantity, price)
    await sync_tracked_tickers(state.market_source, await db.load_tracked_tickers())
    return result
```

- **Read the price once per trade** and use that value for the cash check, the position and the trade record. The cache can change between reads.
- **An unpriced ticker stays tracked after a 409**, so a retry works after the next poll. The next sync clears it if the trade never happens.
- **Never value an unpriced position at zero.** Fall back to average cost and flag it, otherwise the total portfolio value and the P&L chart show a false drop:

```python
def market_value(position, cache) -> tuple[float, bool]:
    """Return (value, is_live)."""
    price = cache.get_price(position.ticker)
    if price is None:
        return position.quantity * position.avg_cost, False
    return position.quantity * price, True
```

## 13. Testing

**Principle: build Massive test data from wire-format JSON with the SDK's own `TickerSnapshot.from_dict()`.** The current tests use `MagicMock`, which is how defects 1 and 3 passed 73 tests. Faking HTTP below the SDK also catches wrong URLs (defect 2) and hidden retries (defect 5).

Four tests in the current `test_massive.py` need their fake snapshots replaced. The other 69 pass unchanged:

```python
def _make_snapshot(ticker: str, price: float, timestamp_ms: int) -> TickerSnapshot:
    """Build a real SDK model from wire-format JSON, so wrong field names fail."""
    return TickerSnapshot.from_dict(
        {"ticker": ticker, "lastTrade": {"p": price, "t": timestamp_ms * 1_000_000}}
    )
```

In `test_malformed_snapshot_skipped`, use `bad_snap = TickerSnapshot.from_dict({"ticker": "BAD"})`.

**`backend/tests/market/test_massive_http.py`**

```python
"""MassiveDataSource against a local HTTP server, through the real SDK."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from massive.rest.models import TickerSnapshot

from app.market import PriceCache
from app.market.massive_client import MassiveDataSource, extract_price, to_unix_seconds

AAPL = {
    "ticker": "AAPL",
    "updated": 1707580800000000000,
    "lastTrade": {"p": 190.5, "s": 10, "t": 1707580800123456789},
    "min": {"c": 190.45, "t": 1707580740000},
    "day": {"c": 190.4},
    "prevDay": {"c": 189.0},
}


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            httpd.paths.append(self.path)
            self.send_response(httpd.status)
            self.end_headers()
            self.wfile.write(json.dumps({"tickers": httpd.tickers}).encode())

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    httpd.paths, httpd.status, httpd.tickers = [], 200, [AAPL]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def source(server, monkeypatch):
    src = MassiveDataSource("test-key", PriceCache(), poll_interval=60)
    create = src._create_client

    def create_local():
        client = create()
        client.BASE = f"http://127.0.0.1:{server.server_port}"
        return client

    monkeypatch.setattr(src, "_create_client", create_local)
    return src


async def test_start_requests_stocks_url_and_prices_cache(server, source):
    await source.start(["aapl"])
    await source.stop()
    assert server.paths[0].startswith("/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL")
    update = source._cache.get("AAPL")
    assert update.price == 190.5
    assert update.previous_close == 189.0
    assert update.timestamp == pytest.approx(1707580800.123, abs=0.001)


@pytest.mark.parametrize("status", [401, 403, 429, 500])
async def test_http_error_is_survived_with_one_request(server, source, status):
    server.status = status
    await source.start(["AAPL"])
    await source.stop()
    assert len(server.paths) == 1
    assert source._cache.get("AAPL") is None


async def test_ticker_removed_mid_poll_does_not_return(source):
    source._tickers = ["AAPL"]
    await source.remove_ticker("AAPL")
    source._publish([TickerSnapshot.from_dict(AAPL)])
    assert "AAPL" not in source._cache


@pytest.mark.parametrize(
    ("dropped", "expected"),
    [
        ([], 190.5),
        (["lastTrade"], 190.45),
        (["lastTrade", "min"], 190.4),
        (["lastTrade", "min", "day"], 189.0),
    ],
)
def test_price_fallback_order(dropped, expected):
    raw = {k: v for k, v in AAPL.items() if k not in dropped}
    price, timestamp = extract_price(TickerSnapshot.from_dict(raw))
    assert price == expected
    assert 1707580000 < timestamp < 1707581000


def test_zeroed_bars_are_not_prices():
    raw = {"ticker": "X", "min": {"c": 0, "t": 0}, "day": {"c": 0}, "prevDay": {"c": 12.5}}
    assert extract_price(TickerSnapshot.from_dict(raw)) == (12.5, None)


@pytest.mark.parametrize("ts", [1707580800, 1707580800e3, 1707580800e6, 1707580800e9])
def test_timestamp_units(ts):
    assert to_unix_seconds(ts) == 1707580800
```

**`backend/tests/market/test_stream.py`**

```python
"""SSE generator tests."""

import json
from unittest.mock import AsyncMock, MagicMock

from app.market import PriceCache, create_stream_router
from app.market.stream import _generate_events


def _request():
    return MagicMock(is_disconnected=AsyncMock(return_value=False))


def _data(event: str) -> dict:
    return json.loads(event.removeprefix("data: "))


async def test_sends_prices_then_removal():
    cache = PriceCache()
    cache.update("AAPL", 190.0, previous_close=189.0)
    events = _generate_events(cache, _request(), interval=0.001)
    assert await anext(events) == "retry: 1000\n\n"
    assert _data(await anext(events))["AAPL"]["day_change"] == 1.0
    cache.remove("AAPL")
    assert _data(await anext(events)) == {}
    await events.aclose()


async def test_heartbeat_when_idle():
    events = _generate_events(PriceCache(), _request(), interval=0.001, heartbeat=0.01)
    await anext(events)  # retry
    await anext(events)  # initial (empty) map
    assert await anext(events) == ": keep-alive\n\n"
    await events.aclose()


async def test_stops_on_disconnect():
    request = MagicMock(is_disconnected=AsyncMock(return_value=True))
    assert [e async for e in _generate_events(PriceCache(), request)] == ["retry: 1000\n\n"]


def test_each_router_is_independent():
    assert len(create_stream_router(PriceCache()).routes) == 1
    assert len(create_stream_router(PriceCache()).routes) == 1
```

**`backend/tests/market/test_design_additions.py`**

```python
"""Daily change, normalization, tracking and lifecycle behavior."""

import pytest

from app.market import PriceCache, normalize_ticker, sync_tracked_tickers
from app.market.factory import create_market_data_source
from app.market.simulator import SimulatorDataSource, seed_price


def test_previous_close_is_carried_forward():
    cache = PriceCache()
    cache.update("AAPL", 100.0, previous_close=100.0)
    update = cache.update("AAPL", 103.0)
    assert (update.day_change, update.day_change_percent) == (3.0, 3.0)


def test_remove_bumps_version_only_when_present():
    cache = PriceCache()
    cache.update("AAPL", 100.0)
    cache.remove("AAPL")
    cache.remove("AAPL")
    assert cache.version == 2


def test_normalize_ticker():
    assert normalize_ticker(" brk.b ") == "BRK.B"
    for bad in ("", "   ", "1ABC", "A B", "AAPL,V", "TOOLONGTICKER"):
        with pytest.raises(ValueError):
            normalize_ticker(bad)


def test_unknown_seed_price_is_stable():
    assert seed_price("PYPL") == seed_price("PYPL")
    assert 50 <= seed_price("PYPL") <= 300


async def test_sync_keeps_exactly_the_wanted_set():
    cache = PriceCache()
    source = SimulatorDataSource(cache)
    await source.start(["AAPL", "GOOGL"])
    await sync_tracked_tickers(source, {"AAPL", "PYPL"})
    assert set(source.get_tickers()) == set(cache.get_all()) == {"AAPL", "PYPL"}
    with pytest.raises(RuntimeError):
        await source.start(["AAPL"])
    await source.stop()


def test_factory_poll_interval(monkeypatch):
    monkeypatch.setenv("MASSIVE_API_KEY", "k")
    monkeypatch.setenv("MASSIVE_POLL_INTERVAL", "5")
    assert create_market_data_source(PriceCache())._interval == 5
```

Run them:

```bash
cd backend && uv run --extra dev pytest --cov=app.market
```

With a real key, run this once before relying on Massive mode. It is the one check the prototype could not do:

```bash
cd backend && uv run --env-file ../.env python -c "
import asyncio, logging
from app.market import PriceCache, create_market_data_source
logging.basicConfig(level=logging.INFO)

async def main():
    cache = PriceCache()
    source = create_market_data_source(cache)
    await source.start(['AAPL', 'MSFT'])
    print(cache.get_all())
    await source.stop()

asyncio.run(main())"
```

## 14. Configuration and failure behavior

| Setting | Where | Default |
|---|---|---|
| `MASSIVE_API_KEY` | Environment | Empty, which selects the simulator |
| `MASSIVE_POLL_INTERVAL` | Environment (new, add to `.env.example`) | `15` seconds. Use 2 to 5 on paid plans. |
| `update_interval` | `SimulatorDataSource` | `0.5` seconds |
| `event_probability` | `SimulatorDataSource` | `0.001` per ticker per tick |
| `interval`, `heartbeat` | `_generate_events` | `0.5` and `15` seconds |

The simulator's `dt` assumes 0.5s ticks. If `update_interval` changes, `dt` should be scaled with it to keep the same volatility.

| Failure | Behavior |
|---|---|
| Bad key (401) or plan without access (403) | Error logged on every poll. The app runs with no prices. |
| Rate limited (429), server error, timeout | Error logged, last known prices kept, retried at the next interval |
| One ticker has no usable price | Warning logged, others still update |
| Every ticker removed | The stream sends `{}` and the source idles |
| Browser disconnects | Its generator ends within one interval, and `EventSource` reconnects after 1s |
| Invalid `MASSIVE_POLL_INTERVAL` | Startup fails with an error |

## 15. Implementation order and open decision

Steps 1 to 4 and 7 are done. Steps 5 and 6 remain.

1. Add `tickers.py`, then update `models.py` and `cache.py`.
2. Update `simulator.py`, `interface.py`, `massive_client.py` and `factory.py`.
3. Add `tracking.py`, then update `stream.py` and `__init__.py`.
4. Update `test_massive.py` and add the three new test files. Expect 98 passing tests.
5. Add `app/main.py` once the database layer provides `load_tracked_tickers()`.
6. Run the live check in section 13 if a Massive key is available.
7. Update `backend/CLAUDE.md` and `planning/MARKET_DATA_SUMMARY.md`, which described the old behavior.

**Open decision: what should happen with a free Massive key?** PLAN.md assumes the free tier can poll live prices every 15 seconds. Massive describes Basic as end-of-day data, and snapshot access on it is unconfirmed, so a free key may produce an empty or static terminal. The recommendation is to state in the README that live data needs a paid plan with snapshot access, and that everyone else should leave the key empty and use the simulator. An automatic switch to the simulator is not recommended, because users would see invented prices while believing they are real.
