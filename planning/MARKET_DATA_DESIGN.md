# Market Data Backend — Detailed Design

Implementation-ready design for FinAlly's market data subsystem: the unified API (data model, abstract interface, price cache), the GBM simulator, the Massive (formerly Polygon.io) REST client, the SSE stream, and how the rest of the backend plugs into them.

Everything here lives in `backend/app/market/` and `backend/tests/market/`.

> **Status.** This document supersedes `planning/archive/MARKET_DATA_DESIGN.md`. A first implementation already exists in `backend/app/market/` (see `MARKET_DATA_SUMMARY.md`). This design keeps its structure and public API, and fixes several defects found by reading that code against the real `massive` client. The most serious one is that **Massive mode can never produce a price** (see §14). Every code block below has been run: the modules pass the existing suite plus the new tests in §12 (98 tests; the 2 obsolete tests §12 says to delete are excluded), and the simulator was checked end to end over SSE through FastAPI. §14 lists exactly what changes against the current code.

---

## Table of Contents

1. [Requirements](#1-requirements)
2. [Architecture](#2-architecture)
3. [File Layout](#3-file-layout)
4. [Unified API](#4-unified-api)
5. [Seed Prices & Simulator Parameters](#5-seed-prices--simulator-parameters)
6. [GBM Simulator](#6-gbm-simulator)
7. [Massive API Client](#7-massive-api-client)
8. [Factory](#8-factory)
9. [SSE Streaming Endpoint](#9-sse-streaming-endpoint)
10. [Integrating With the Rest of the Backend](#10-integrating-with-the-rest-of-the-backend)
11. [Frontend Contract](#11-frontend-contract)
12. [Testing](#12-testing)
13. [Edge Cases & Error Handling](#13-edge-cases--error-handling)
14. [Changes From the Current Implementation](#14-changes-from-the-current-implementation)
15. [Configuration Reference](#15-configuration-reference)

---

## 1. Requirements

Drawn from `PLAN.md` §5, §6 and §10:

| # | Requirement |
|---|---|
| R1 | Two sources behind **one interface**: a built-in simulator (default) and the Massive REST API (when `MASSIVE_API_KEY` is set and non-empty). Downstream code must not know which one is running. |
| R2 | Simulator: GBM, ~500 ms ticks, per-ticker drift/volatility, **correlated** moves across tickers, occasional 2–5% "events", realistic seed prices. In-process, no external dependencies. |
| R3 | Massive: REST **polling** (no WebSocket), one call for the union of watched tickers, 15 s on the free tier (5 calls/min), 2–15 s on paid tiers. |
| R4 | One **in-memory price cache** holding latest price, previous price and timestamp per ticker. The single background producer writes to it. SSE, trades and valuation read from it. |
| R5 | `GET /api/stream/prices`: SSE, ~500 ms cadence. Each event carries ticker, price, previous price, timestamp and direction. The browser's `EventSource` handles reconnects. |
| R6 | The watched set changes at runtime (REST and LLM chat both add and remove tickers). |
| R7 | The watchlist shows a **daily change %**, so each price needs a reference ("day open") value, not just the previous tick. |

---

## 2. Architecture

```
                 ┌───────────────────────────────┐
 MASSIVE_API_KEY │ create_market_data_source()    │
 ───────────────▶│   (factory.py)                 │
                 └───────────────┬───────────────┘
                                 │ returns one of
            ┌────────────────────┴────────────────────┐
            ▼                                         ▼
 ┌──────────────────────┐                 ┌───────────────────────┐
 │ SimulatorDataSource  │                 │ MassiveDataSource      │
 │  GBMSimulator.step() │                 │  get_snapshot_all()    │
 │  every 0.5 s         │                 │  every 15 s (thread)   │
 └──────────┬───────────┘                 └───────────┬───────────┘
            │   cache.update(ticker, price, ts, ref)   │
            └────────────────────┬─────────────────────┘
                                 ▼
                 ┌───────────────────────────────┐
                 │ PriceCache  (threading.Lock)   │
                 │  ticker → PriceUpdate          │
                 │  version counter               │
                 └───┬───────────┬───────────┬───┘
                     │           │           │
           SSE stream│   trades  │ portfolio │ LLM chat context
     (/api/stream/prices)  (/api/portfolio/trade)  (/api/chat)
```

**Push model.** Sources write into the cache on their own schedule. Nothing downstream ever asks a source for a price. That is what makes the sources interchangeable: the SSE loop reads the cache every 500 ms whether the cache changes twice a second (simulator) or once every 15 s (Massive).

**Concurrency model.**

| Actor | Runs on | Touches cache via |
|---|---|---|
| Simulator loop | asyncio task on the event loop | `update()` |
| Massive HTTP call | worker thread (`asyncio.to_thread`) | none: returns data to the event loop, which then calls `update()` |
| SSE generators (one per browser tab) | event loop | `version`, `get_all()` |
| Trade / portfolio / chat routes | event loop | `get()`, `get_price()`, `get_all()` |

`PriceCache` uses a `threading.Lock`, not an `asyncio.Lock`. It is safe from any thread, and the critical sections are a couple of dict operations, so holding it on the event loop never blocks noticeably.

---

## 3. File Layout

```
backend/
  app/market/
    __init__.py          # public API re-exports
    models.py            # PriceUpdate, normalize_ticker()
    interface.py         # MarketDataSource (ABC)
    cache.py             # PriceCache
    seed_prices.py       # constants: seed prices, GBM params, correlation groups
    simulator.py         # GBMSimulator (math) + SimulatorDataSource (async wrapper)
    massive_client.py    # parse_snapshot(), MassiveDataSource
    factory.py           # create_market_data_source()
    stream.py            # create_stream_router(), generate_price_events()
  tests/market/
    test_models.py  test_cache.py  test_simulator.py  test_simulator_source.py
    test_factory.py  test_massive_parsing.py  test_stream.py
```

Other backend code imports only from `app.market`, never from its submodules:

```python
from app.market import (
    PriceCache, PriceUpdate, MarketDataSource,
    create_market_data_source, create_stream_router, normalize_ticker,
)
```

---

## 4. Unified API

The unified API has three parts:

- **`PriceUpdate`**: the only data type that leaves the package.
- **`MarketDataSource`**: the contract both sources implement.
- **`PriceCache`**: the meeting point between producers and consumers.

### 4.1 `models.py`: `PriceUpdate` and `normalize_ticker`

**File: `backend/app/market/models.py`**

```python
"""Data models for market data."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

# 1-10 chars: a letter first, then letters, digits, "." or "-" (e.g. "BRK.B", "BF-B").
_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")


def normalize_ticker(raw: str) -> str:
    """Canonical form for a ticker symbol: stripped and upper-cased.

    Raises ValueError for anything that cannot be a US equity symbol, so API
    routes can turn it into a 400 before it reaches a data source.
    """
    ticker = (raw or "").strip().upper()
    if not _TICKER_RE.fullmatch(ticker):
        raise ValueError(f"Invalid ticker symbol: {raw!r}")
    return ticker


@dataclass(frozen=True, slots=True)
class PriceUpdate:
    """Immutable snapshot of a single ticker's price at a point in time."""

    ticker: str
    price: float
    previous_price: float
    timestamp: float = field(default_factory=time.time)  # Unix seconds
    # Baseline for "day change": previous close (Massive) or the session's
    # first price (simulator). None only when constructed directly.
    reference_price: float | None = None

    @property
    def change(self) -> float:
        """Absolute change since the previous update (tick-to-tick)."""
        return round(self.price - self.previous_price, 4)

    @property
    def change_percent(self) -> float:
        """Percent change since the previous update (tick-to-tick)."""
        if self.previous_price == 0:
            return 0.0
        return round((self.price - self.previous_price) / self.previous_price * 100, 4)

    @property
    def direction(self) -> str:
        """'up', 'down', or 'flat' versus the previous update."""
        if self.price > self.previous_price:
            return "up"
        if self.price < self.previous_price:
            return "down"
        return "flat"

    @property
    def day_change(self) -> float | None:
        """Absolute change versus reference_price."""
        if self.reference_price is None:
            return None
        return round(self.price - self.reference_price, 4)

    @property
    def day_change_percent(self) -> float | None:
        """Percent change versus reference_price (the watchlist's 'daily change %')."""
        if not self.reference_price:
            return None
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
            "reference_price": self.reference_price,
            "day_change": self.day_change,
            "day_change_percent": self.day_change_percent,
        }
```

Design notes:

- **Frozen + slots.** A `PriceUpdate` is a value object. It is shared freely between SSE generators and routes without copying, and it can't be mutated by accident.
- **Derived fields are properties.** `change`, `direction` and `day_change_percent` are computed from the stored prices, so they can never disagree with them.
- **Two kinds of change.** `change`/`direction` compare against the *previous update*; the frontend uses them for the green/red flash. `day_change`/`day_change_percent` compare against `reference_price`; the watchlist uses them for the daily change % column (R7). The reference is the previous session's close under Massive, and the first price of the session under the simulator.
- **`normalize_ticker` is the single gate for symbols.** Both sources call it, and so should every route that accepts a ticker. The current code upper-cases in the Massive source but not in the simulator, so `"aapl"` and `"AAPL"` would be two different tickers.

Examples:

```python
>>> u = PriceUpdate("AAPL", price=191.20, previous_price=191.05, timestamp=1765560000.0,
...                 reference_price=190.00)
>>> u.direction, u.change, u.change_percent
('up', 0.15, 0.0785)
>>> u.day_change, u.day_change_percent
(1.2, 0.6316)
>>> normalize_ticker("  brk.b ")
'BRK.B'
>>> normalize_ticker("AAPL; DROP TABLE")
ValueError: Invalid ticker symbol: 'AAPL; DROP TABLE'
```

### 4.2 `interface.py`: `MarketDataSource`

The ABC itself does not change from the current code:

**File: `backend/app/market/interface.py`**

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

The contract that both implementations must honour:

| Method | Contract |
|---|---|
| `start(tickers)` | Normalizes and registers the tickers, then launches **one** background task. Must not block on the network. A second call raises `RuntimeError`. |
| `stop()` | Cancels the task and awaits it. Idempotent. Writes nothing to the cache afterwards. |
| `add_ticker(t)` | Normalizes the symbol; no-op if already tracked. The simulator prices it **immediately**; Massive prices it on the next poll. May be called before `start()`. |
| `remove_ticker(t)` | Normalizes the symbol, stops tracking it, and **removes it from the cache**. No-op if unknown. |
| `get_tickers()` | Returns a copy of the tracked tickers, in insertion order. |

`add_ticker` and `remove_ticker` raise `ValueError` on an invalid symbol (from `normalize_ticker`). API routes should validate first and return a 400 (see §10.3).

### 4.3 `cache.py`: `PriceCache`

**File: `backend/app/market/cache.py`**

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
        self._version: int = 0  # Monotonically increasing; bumped on every write

    def update(
        self,
        ticker: str,
        price: float,
        timestamp: float | None = None,
        reference_price: float | None = None,
    ) -> PriceUpdate:
        """Record a new price for a ticker and return the stored PriceUpdate.

        - First update for a ticker: previous_price == price (direction 'flat').
        - reference_price: if omitted, the ticker keeps its existing reference;
          for a brand-new ticker the first price becomes the reference.
        """
        with self._lock:
            prev = self._prices.get(ticker)
            previous_price = prev.price if prev else price
            if reference_price is None:
                reference_price = prev.reference_price if prev else price

            update = PriceUpdate(
                ticker=ticker,
                price=round(price, 2),
                previous_price=round(previous_price, 2),
                timestamp=time.time() if timestamp is None else timestamp,
                reference_price=round(reference_price, 2),
            )
            self._prices[ticker] = update
            self._version += 1
            return update

    def get(self, ticker: str) -> PriceUpdate | None:
        """Latest PriceUpdate for one ticker, or None if unknown."""
        with self._lock:
            return self._prices.get(ticker)

    def get_all(self) -> dict[str, PriceUpdate]:
        """Shallow copy of all current prices (safe to iterate without the lock)."""
        with self._lock:
            return dict(self._prices)

    def get_price(self, ticker: str) -> float | None:
        """Convenience: just the price float, or None."""
        update = self.get(ticker)
        return update.price if update else None

    def remove(self, ticker: str) -> None:
        """Drop a ticker (e.g. removed from the watchlist with no open position)."""
        with self._lock:
            if self._prices.pop(ticker, None) is not None:
                self._version += 1  # so SSE clients see the removal

    @property
    def version(self) -> int:
        """Change counter for SSE change detection."""
        with self._lock:
            return self._version

    def __len__(self) -> int:
        with self._lock:
            return len(self._prices)

    def __contains__(self, ticker: str) -> bool:
        with self._lock:
            return ticker in self._prices
```

- **`version`** increments on every write *and* every removal. An SSE generator re-sends only when it changes, so with Massive (one write every 15 s) clients don't get 30 identical payloads in a row. Removals bump it too, so clients see a removed ticker disappear. It is read under the lock, which is safe on free-threaded Python as well.
- **`reference_price` stickiness.** A source that knows the real previous close (Massive) passes it on each write. One that doesn't (the simulator) omits it, and the first price seen stays the reference.
- **`timestamp is None`** is checked explicitly. The current `timestamp or time.time()` treats a valid `0.0` as missing.
- Memory is O(tickers): the cache stores only the latest update. History (sparklines, the main chart) is accumulated by the frontend from the stream (PLAN §2).

### 4.4 `__init__.py`

**File: `backend/app/market/__init__.py`**

```python
"""Market data subsystem for FinAlly.

Public API:
    PriceUpdate         - Immutable price snapshot dataclass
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

## 5. Seed Prices & Simulator Parameters

`seed_prices.py` holds constants only. It does not change from the current code:

**File: `backend/app/market/seed_prices.py`**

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

The pairwise correlation rule these constants produce:

| Pair | ρ |
|---|---|
| both in tech (AAPL, GOOGL, MSFT, AMZN, META, NVDA, NFLX) | 0.6 |
| both in finance (JPM, V) | 0.5 |
| TSLA with anything | 0.3 |
| tech × finance, or any unknown (dynamically added) ticker | 0.3 |

Every off-diagonal entry is between 0.3 and 0.6 and the diagonal is 1, so the matrix is positive definite for any number of tickers and `np.linalg.cholesky` always succeeds.

To add a ticker with realistic behaviour, add it to `SEED_PRICES` and `TICKER_PARAMS` (and to a `CORRELATION_GROUPS` set if it belongs to one). Unknown tickers start at a random $50–$300 with σ=0.25 and μ=0.05.

---

## 6. GBM Simulator

### 6.1 The math

Each tick, every ticker advances by exact-discretization GBM:

```
S(t+dt) = S(t) · exp( (μ − σ²/2)·dt + σ·√dt·Z )
```

`dt` is the tick length as a fraction of a trading year (252 days × 6.5 h × 3600 s = 5,896,800 s), so the default 0.5 s tick gives `dt ≈ 8.48e-8` and `√dt ≈ 2.91e-4`.

Correlated draws come from the Cholesky factor `L` of the correlation matrix `C`, where `C = L·Lᵀ`:

```
Z = L · ε,   ε ~ N(0, I)   ⇒   Cov(Z) = C
```

What that means on screen:

| Ticker | σ | 1-σ move per tick | 1-σ move per hour |
|---|---|---|---|
| V | 0.17 | ~0.005% (≈ $0.01) | ~0.42% |
| AAPL | 0.22 | ~0.006% (≈ $0.01) | ~0.54% |
| TSLA | 0.50 | ~0.015% (≈ $0.04) | ~1.24% |

On top of the diffusion, each ticker has a 0.1% chance per tick of a **shock**: an instant ±2–5% jump. With 10 tickers at 2 ticks/s that is 20 draws/s, so a shock lands somewhere about every 50 s. That keeps the demo lively without wrecking the price paths.

Prices can't go negative, because `exp()` is always positive and the worst shock multiplies by 0.95.

### 6.2 `simulator.py`

**File: `backend/app/market/simulator.py`**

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
        seed: int | None = None,
    ) -> None:
        self._dt = dt
        self._event_prob = event_probability
        # Private RNGs: a fixed seed makes runs reproducible (tests, demos)
        self._rng = random.Random(seed)
        self._np_rng = np.random.default_rng(seed)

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
        z_independent = self._np_rng.standard_normal(n)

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
            if self._rng.random() < self._event_prob:
                shock_magnitude = self._rng.uniform(0.02, 0.05)
                shock_sign = self._rng.choice([-1, 1])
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
        self._prices[ticker] = SEED_PRICES.get(ticker) or round(self._rng.uniform(50.0, 300.0), 2)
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
        seed: int | None = None,
    ) -> None:
        self._cache = price_cache
        self._interval = update_interval
        # dt follows the real tick interval so volatility stays calibrated
        # if update_interval is changed.
        self._sim = GBMSimulator(
            tickers=[],
            dt=update_interval / GBMSimulator.TRADING_SECONDS_PER_YEAR,
            event_probability=event_probability,
            seed=seed,
        )
        self._task: asyncio.Task | None = None

    async def start(self, tickers: list[str]) -> None:
        if self._task is not None:
            raise RuntimeError("SimulatorDataSource already started")
        for ticker in tickers:
            await self.add_ticker(ticker)  # seeds the cache immediately
        self._task = asyncio.create_task(self._run_loop(), name="simulator-loop")
        logger.info("Simulator started with %d tickers", len(self._sim.get_tickers()))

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
        if ticker in self._sim.get_tickers():
            return
        self._sim.add_ticker(ticker)
        # Seed the cache now so the ticker is tradable before the next tick
        price = self._sim.get_price(ticker)
        if price is not None:
            self._cache.update(ticker=ticker, price=round(price, 2))
        logger.info("Simulator: added ticker %s", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        self._sim.remove_ticker(ticker)
        self._cache.remove(ticker)
        logger.info("Simulator: removed ticker %s", ticker)

    def get_tickers(self) -> list[str]:
        return self._sim.get_tickers()

    async def _run_loop(self) -> None:
        """Core loop: step the simulation, write to cache, sleep."""
        while True:
            try:
                for ticker, price in self._sim.step().items():
                    self._cache.update(ticker=ticker, price=price)
            except Exception:
                logger.exception("Simulator step failed")
            await asyncio.sleep(self._interval)
```

Changes from the current code:

- **Private, seedable RNGs** (`random.Random(seed)`, `np.random.default_rng(seed)`) instead of the global module state. `SimulatorDataSource(cache, seed=42)` gives a reproducible run for tests and demos, and nothing else in the process can disturb the sequence.
- **`dt` follows `update_interval`.** If someone changes the tick to 1 s, volatility per real second stays calibrated.
- **The simulator is created in `__init__`**, so `add_ticker()` before `start()` works instead of being silently dropped. `start()` reuses `add_ticker()`, which normalizes and seeds the cache.

### 6.3 Example

```python
import asyncio
from app.market import PriceCache
from app.market.simulator import GBMSimulator, SimulatorDataSource

# Pure math, synchronous: handy in a notebook
sim = GBMSimulator(["AAPL", "MSFT", "JPM"], seed=7)
for _ in range(3):
    print(sim.step())          # first step: {'AAPL': 190.0, 'MSFT': 420.01, 'JPM': 195.0}

# As a data source
async def main():
    cache = PriceCache()
    source = SimulatorDataSource(cache, seed=7)
    await source.start(["AAPL", "MSFT"])
    print(cache.get("AAPL"))   # seeded instantly: price == previous_price == 190.0
    await source.add_ticker("pypl")          # normalized -> "PYPL", priced immediately
    await asyncio.sleep(2)
    print({t: u.price for t, u in cache.get_all().items()})
    await source.stop()

asyncio.run(main())
```

---

## 7. Massive API Client

### 7.1 Endpoint

One call per poll covers every watched ticker:

```
GET https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,MSFT,...
Authorization: Bearer <MASSIVE_API_KEY>         (the client adds this)
```

The `massive` Python client exposes it as:

```python
from massive import RESTClient
from massive.rest.models import SnapshotMarketType

client = RESTClient(api_key=key)          # connect/read timeout 10 s, 3 retries
snaps = client.get_snapshot_all(market_type=SnapshotMarketType.STOCKS,
                                tickers=["AAPL", "MSFT"])   # -> list[TickerSnapshot]
```

### 7.2 Response → Python model mapping

This mapping was read from the installed `massive` package (`massive/rest/models/snapshot.py`, `trades.py`, `aggs.py`). It is the source of the main bug in the current code: **`LastTrade` has no `timestamp` attribute.**

| JSON (per ticker) | Python attribute | Used for |
|---|---|---|
| `ticker` | `snap.ticker` | key |
| `lastTrade.p` | `snap.last_trade.price` | **price** (first choice) |
| `lastTrade.t` (ns) | `snap.last_trade.sip_timestamp` | **timestamp** (first choice) |
| `min.c` | `snap.min.close` | price fallback (no trade yet in this snapshot) |
| `day.c` | `snap.day.close` | price fallback |
| `prevDay.c` | `snap.prev_day.close` | **reference_price**; last-resort price (pre-market) |
| `updated` (ns) | `snap.updated` | timestamp fallback |
| `todaysChangePerc` | `snap.todays_change_percent` | not used: we derive day change from `prevDay.c` so both sources compute it the same way |

Every nested object is `Optional` and may be `None`: outside market hours, for thinly traded symbols, and on plans that omit some fields. The parser therefore never assumes any of them exist.

Example response, trimmed to the fields we read:

```json
{
  "status": "OK",
  "tickers": [
    {
      "ticker": "AAPL",
      "todaysChangePerc": 0.83,
      "updated": 1765560000123456789,
      "day":     {"o": 193.1, "h": 195.0, "l": 192.5, "c": 194.8, "v": 41000000},
      "prevDay": {"o": 190.0, "h": 193.5, "l": 189.7, "c": 193.2, "v": 52000000},
      "lastTrade": {"p": 194.81, "s": 100, "x": 4, "t": 1765560000123456789},
      "min": {"c": 194.79, "t": 1765559940000}
    }
  ]
}
```

which `parse_snapshot` turns into

```python
SnapshotQuote(ticker='AAPL', price=194.81, timestamp=1765560000.1234567, reference_price=193.2)
```

**Timestamp units.** Snapshot trade and quote times are nanoseconds; aggregate bar times (`min.t`) are milliseconds. Rather than hard-code either, `to_unix_seconds()` infers the unit from the magnitude (ns > 1e17 > µs > 1e14 > ms > 1e11 > s). That is robust to whichever unit a given field uses. The current code divides by 1000, which would give a date tens of thousands of years in the future even once the attribute name is fixed.

### 7.3 `massive_client.py`

**File: `backend/app/market/massive_client.py`**

```python
"""Massive (formerly Polygon.io) REST client for real market data."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, NamedTuple

from massive import RESTClient
from massive.rest.models import SnapshotMarketType

from .cache import PriceCache
from .interface import MarketDataSource
from .models import normalize_ticker

logger = logging.getLogger(__name__)


class SnapshotQuote(NamedTuple):
    """The fields FinAlly needs from one Massive TickerSnapshot."""

    ticker: str
    price: float
    timestamp: float  # Unix seconds
    reference_price: float | None  # previous session close


def to_unix_seconds(value: int | float | None) -> float | None:
    """Convert a Massive epoch timestamp to Unix seconds.

    Snapshot fields use nanoseconds (lastTrade.t, updated) while aggregate
    bars use milliseconds, so the unit is inferred from the magnitude.
    """
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    if value > 1e17:  # nanoseconds
        return value / 1e9
    if value > 1e14:  # microseconds
        return value / 1e6
    if value > 1e11:  # milliseconds
        return value / 1e3
    return float(value)  # already seconds


def _positive(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and value > 0 else None


def parse_snapshot(snap: Any) -> SnapshotQuote | None:
    """Extract price data from a massive TickerSnapshot. None if unusable.

    Price, best first: last trade -> latest minute bar close -> today's
    close -> previous close (pre-market, before any trade today).
    """
    ticker = getattr(snap, "ticker", None)
    if not ticker:
        return None

    last_trade = getattr(snap, "last_trade", None)
    minute = getattr(snap, "min", None)
    day = getattr(snap, "day", None)
    prev_day = getattr(snap, "prev_day", None)

    price = (
        _positive(getattr(last_trade, "price", None))
        or _positive(getattr(minute, "close", None))
        or _positive(getattr(day, "close", None))
        or _positive(getattr(prev_day, "close", None))
    )
    if price is None:
        return None

    timestamp = (
        to_unix_seconds(getattr(last_trade, "sip_timestamp", None))
        or to_unix_seconds(getattr(snap, "updated", None))
        or time.time()
    )
    reference = _positive(getattr(prev_day, "close", None))
    return SnapshotQuote(ticker.upper(), price, timestamp, reference)


class MassiveDataSource(MarketDataSource):
    """MarketDataSource backed by the Massive REST snapshot endpoint.

    One GET /v2/snapshot/locale/us/markets/stocks/tickers?tickers=... call per
    cycle covers every watched ticker, which keeps the free tier (5 req/min)
    workable at a 15 s interval.
    """

    def __init__(
        self,
        api_key: str,
        price_cache: PriceCache,
        poll_interval: float = 15.0,
        max_backoff: float = 120.0,
        client: Any = None,  # injectable for tests
    ) -> None:
        self._api_key = api_key
        self._cache = price_cache
        self._interval = poll_interval
        self._max_backoff = max_backoff
        self._client = client
        self._tickers: list[str] = []
        self._task: asyncio.Task | None = None
        self._failures = 0

    async def start(self, tickers: list[str]) -> None:
        if self._task is not None:
            raise RuntimeError("MassiveDataSource already started")
        if self._client is None:
            self._client = RESTClient(api_key=self._api_key)
        for ticker in tickers:
            await self.add_ticker(ticker)
        # The loop polls immediately, so startup never blocks on the network.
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
        logger.info("Massive poller stopped")

    async def add_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        if ticker not in self._tickers:
            self._tickers.append(ticker)
            logger.info("Massive: added %s (priced on next poll)", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        self._tickers = [t for t in self._tickers if t != ticker]
        self._cache.remove(ticker)
        logger.info("Massive: removed %s", ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- Internal ---

    def _next_delay(self) -> float:
        """Normal interval, or exponential backoff after consecutive failures."""
        if self._failures == 0:
            return self._interval
        return min(self._interval * 2**self._failures, self._max_backoff)

    async def _poll_loop(self) -> None:
        while True:
            await self._poll_once()
            await asyncio.sleep(self._next_delay())

    async def _poll_once(self) -> bool:
        """One poll cycle. Returns True on success. Never raises."""
        tickers = list(self._tickers)  # snapshot: the list may change mid-request
        if not tickers or self._client is None:
            return True

        try:
            # RESTClient is synchronous (urllib3) -> run it off the event loop
            snapshots = await asyncio.to_thread(self._fetch_snapshots, tickers)
        except Exception as e:  # BadResponse (401/403/...), network errors
            self._failures += 1
            logger.error(
                "Massive poll failed (%d in a row, next try in %.0fs): %s",
                self._failures,
                self._next_delay(),
                e,
            )
            return False

        self._failures = 0
        watched = set(self._tickers)  # re-read: skip tickers removed during the call
        seen: set[str] = set()
        for snap in snapshots:
            quote = parse_snapshot(snap)
            if quote is None:
                logger.warning("Skipping unusable snapshot: %r", getattr(snap, "ticker", snap))
                continue
            if quote.ticker not in watched:
                continue
            self._cache.update(
                ticker=quote.ticker,
                price=quote.price,
                timestamp=quote.timestamp,
                reference_price=quote.reference_price,
            )
            seen.add(quote.ticker)

        missing = set(tickers) - seen
        if missing:
            logger.warning("Massive returned no data for: %s", ", ".join(sorted(missing)))
        return True

    def _fetch_snapshots(self, tickers: list[str]) -> list:
        """Blocking call to the Massive API. Runs in a worker thread."""
        return self._client.get_snapshot_all(
            market_type=SnapshotMarketType.STOCKS,
            tickers=tickers,
        )
```

Key behaviours:

- **Startup never blocks.** `start()` creates the task, and the loop polls immediately. The current code awaits the first poll inside `start()`, so a slow or unreachable API holds up FastAPI startup for up to ~40 s (10 s timeouts × retries).
- **A snapshot of the ticker list goes to the thread.** `add_ticker` mutates `self._tickers` in place while the request is in flight, and the current code hands the live list to the worker thread.
- **A removal during the request wins.** Results are filtered against the watch set *as it is after the call*, so a ticker removed mid-request is not written back into the cache.
- **Backoff.** Consecutive failures double the delay (15 → 30 → 60 → 120 s cap) and the first success resets it. The client itself also retries 429/5xx three times with urllib3 backoff and honours `Retry-After`.
- **Injectable client** (`client=`) lets tests pass a fake with a `get_snapshot_all` method instead of patching module globals.

### 7.4 Rate limits and plans

| Plan | Limit | Suggested `MASSIVE_POLL_INTERVAL` |
|---|---|---|
| Free | 5 requests/min | 15 (default) |
| Paid | effectively unlimited | 2–5 |

One poll is one request regardless of ticker count, so the watchlist size doesn't affect the rate.

> **Unverified:** whether the free plan includes the full-market snapshot endpoint, and whether its data is real-time or delayed. The Massive docs could not be fetched from this environment. If the plan lacks the endpoint, every poll fails with `BadResponse` (HTTP 403). The poller logs the error, backs off to 120 s, and the UI shows no prices. The fix is to unset `MASSIVE_API_KEY` (use the simulator) or upgrade the plan. Confirm this against the Massive pricing page before relying on Massive mode.

### 7.5 Errors

| Situation | Raised by client | Poller behaviour | User sees |
|---|---|---|---|
| Invalid key (401) / plan lacks endpoint (403) | `BadResponse` | log error, back off (max 120 s), keep trying | no prices; SSE still connected |
| Rate limited (429) | retried inside the client, then `BadResponse` | back off | prices update less often |
| Network down / timeout | `urllib3` / `MaxRetryError` | back off | last prices stay (stale but present) |
| Unknown symbol (e.g. typo `APPL`) | nothing: it is simply missing from `tickers` | `warning` "no data for APPL" each poll | ticker shows "—"; trading it returns 400 |
| Snapshot with no usable price | none | skip that ticker with a warning | last price kept |

---

## 8. Factory

**File: `backend/app/market/factory.py`**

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

DEFAULT_MASSIVE_POLL_INTERVAL = 15.0  # seconds; safe for the free tier (5 req/min)


def create_market_data_source(price_cache: PriceCache) -> MarketDataSource:
    """Pick the data source from the environment. Returns it unstarted.

    - MASSIVE_API_KEY set and non-empty -> MassiveDataSource
      (MASSIVE_POLL_INTERVAL optionally overrides the 15 s poll interval)
    - otherwise                          -> SimulatorDataSource
    """
    api_key = os.environ.get("MASSIVE_API_KEY", "").strip()
    if not api_key:
        logger.info("Market data source: GBM simulator")
        return SimulatorDataSource(price_cache=price_cache)

    raw_interval = os.environ.get("MASSIVE_POLL_INTERVAL", "").strip()
    try:
        interval = float(raw_interval) if raw_interval else DEFAULT_MASSIVE_POLL_INTERVAL
    except ValueError:
        logger.warning("Ignoring invalid MASSIVE_POLL_INTERVAL=%r", raw_interval)
        interval = DEFAULT_MASSIVE_POLL_INTERVAL
    interval = max(interval, 1.0)

    logger.info("Market data source: Massive API (poll every %.1fs)", interval)
    return MassiveDataSource(api_key=api_key, price_cache=price_cache, poll_interval=interval)
```

`MASSIVE_POLL_INTERVAL` is an optional addition to the `PLAN.md` §5 variables. It implements the plan's "configurable interval" for paid tiers. Add it to `.env.example` commented out:

```bash
# Optional: seconds between Massive polls (default 15; paid tiers can use 2-5)
# MASSIVE_POLL_INTERVAL=15
```

```python
>>> os.environ.pop("MASSIVE_API_KEY", None); type(create_market_data_source(PriceCache())).__name__
'SimulatorDataSource'
>>> os.environ["MASSIVE_API_KEY"] = "abc"; os.environ["MASSIVE_POLL_INTERVAL"] = "5"
>>> create_market_data_source(PriceCache())._interval
5.0
```

---

## 9. SSE Streaming Endpoint

**File: `backend/app/market/stream.py`**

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

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",  # disable proxy buffering (nginx etc.)
}


def create_stream_router(price_cache: PriceCache) -> APIRouter:
    """Build a fresh router bound to this PriceCache (safe to call repeatedly)."""
    router = APIRouter(prefix="/api/stream", tags=["streaming"])

    @router.get("/prices")
    async def stream_prices(request: Request) -> StreamingResponse:
        """Long-lived SSE stream. Each `data:` event is a JSON object keyed by ticker."""
        return StreamingResponse(
            generate_price_events(price_cache, request),
            media_type="text/event-stream",
            headers=SSE_HEADERS,
        )

    return router


async def generate_price_events(
    price_cache: PriceCache,
    request: Request,
    interval: float = 0.5,
    heartbeat: float = 15.0,
) -> AsyncGenerator[str, None]:
    """Yield SSE frames: the full price map whenever the cache changes.

    Checked every `interval` seconds. When nothing changes (Massive between
    polls, or an empty watchlist) a comment line is sent every `heartbeat`
    seconds so proxies and the browser keep the connection open.
    """
    yield "retry: 1000\n\n"  # EventSource reconnects after 1 s if the connection drops

    last_version = -1
    last_sent = time.monotonic()
    client = request.client.host if request.client else "unknown"
    logger.info("SSE client connected: %s", client)

    try:
        while not await request.is_disconnected():
            version = price_cache.version
            if version != last_version:
                last_version = version
                data = {t: u.to_dict() for t, u in price_cache.get_all().items()}
                yield f"data: {json.dumps(data)}\n\n"
                last_sent = time.monotonic()
            elif time.monotonic() - last_sent >= heartbeat:
                yield ": keep-alive\n\n"
                last_sent = time.monotonic()
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        pass
    finally:
        logger.info("SSE client disconnected: %s", client)
```

Changes from the current code:

- **A new `APIRouter` per call.** The current code decorates a module-level `router`, so a second `create_stream_router()` call (in tests, or a second app instance) registers `/api/stream/prices` twice on the same object. This was verified against the current code.
- **Heartbeat.** With Massive the cache changes only every 15 s. A `: keep-alive` comment line (which `EventSource` ignores) goes out after 15 s of silence, so idle-timeout proxies (App Runner, Render, nginx) don't cut the connection.
- **An empty map is sent.** The current code skips the frame when the cache is empty, so a client never learns the last ticker was removed.
- `generate_price_events` is public, so it can be tested directly without an ASGI server.

### Wire format

```
retry: 1000

data: {"AAPL":{"ticker":"AAPL","price":190.01,"previous_price":190.02,"timestamp":1765560000.03,"change":-0.01,"change_percent":-0.0053,"direction":"down","reference_price":190.0,"day_change":0.01,"day_change_percent":0.0053},"GOOGL":{...}}

: keep-alive

```

That frame is copied from the smoke test (only the timestamp was shortened). Each `data:` event is the **full** map of tracked tickers. It is not a diff, so a client that reconnects is fully up to date after one event.

---

## 10. Integrating With the Rest of the Backend

Code in this section is the contract for the backend agent. Database helpers such as `db.get_watchlist_tickers()` are placeholders for whatever the DB layer provides.

### 10.1 Lifespan (`backend/app/main.py`)

```python
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from app.market import MarketDataSource, PriceCache, create_market_data_source, create_stream_router
from app import db


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()                                    # lazy create + seed (PLAN §7)

    price_cache = PriceCache()
    source = create_market_data_source(price_cache)

    # Track the watchlist AND every held position, so portfolio valuation
    # still has prices for holdings that were removed from the watchlist.
    tickers = dict.fromkeys(db.get_watchlist_tickers() + db.get_position_tickers())
    await source.start(list(tickers))

    app.state.price_cache = price_cache
    app.state.market_source = source
    app.include_router(create_stream_router(price_cache))
    try:
        yield
    finally:
        await source.stop()


app = FastAPI(title="FinAlly", lifespan=lifespan)


# Dependencies for routes
def get_price_cache(request: Request) -> PriceCache:
    return request.app.state.price_cache


def get_market_source(request: Request) -> MarketDataSource:
    return request.app.state.market_source
```

Mount the static frontend **after** the API routers, so `/api/*` is never shadowed by the catch-all static mount.

### 10.2 Tracked set = watchlist ∪ open positions

| Event | Data source call |
|---|---|
| watchlist add | `add_ticker(t)` |
| watchlist remove, **no** position held | `remove_ticker(t)` |
| watchlist remove, position held | none: keep pricing it |
| sell closes a position, ticker **not** on watchlist | `remove_ticker(t)` |
| buy of a ticker not on the watchlist | `add_ticker(t)` *before* pricing the trade (see §10.4) |

### 10.3 Watchlist routes

```python
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.market import MarketDataSource, PriceCache, normalize_ticker

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


class WatchlistAdd(BaseModel):
    ticker: str


def parse_ticker(raw: str) -> str:
    try:
        return normalize_ticker(raw)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("")
async def add_ticker(body: WatchlistAdd,
                     source: MarketDataSource = Depends(get_market_source),
                     cache: PriceCache = Depends(get_price_cache)):
    ticker = parse_ticker(body.ticker)
    db.add_watchlist_ticker(ticker)              # idempotent (UNIQUE user_id, ticker)
    await source.add_ticker(ticker)
    update = cache.get(ticker)                   # simulator: present now; Massive: after next poll
    return {"ticker": ticker, "price": update.to_dict() if update else None}


@router.delete("/{ticker}")
async def remove_ticker(ticker: str, source: MarketDataSource = Depends(get_market_source)):
    ticker = parse_ticker(ticker)
    db.remove_watchlist_ticker(ticker)
    if not db.has_position(ticker):
        await source.remove_ticker(ticker)
    return {"ticker": ticker, "removed": True}
```

The LLM chat flow (PLAN §9) must call the **same** functions for `watchlist_changes`. It must not touch the DB or the source directly.

### 10.4 Trade execution reads the cache

```python
async def execute_trade(ticker: str, side: str, quantity: float,
                        source: MarketDataSource, cache: PriceCache) -> dict:
    ticker = normalize_ticker(ticker)
    if ticker not in source.get_tickers():
        await source.add_ticker(ticker)          # simulator prices it immediately
    price = cache.get_price(ticker)
    if price is None:                            # Massive: unknown symbol or not polled yet
        raise TradeError(f"No price available for {ticker} yet. Try again in a few seconds.")
    # ... cash / share validation, update positions, append trades row,
    #     record a portfolio snapshot (PLAN §7) ...
```

Fills happen at `cache.get_price()`, the same number the user sees streaming, so there is no price discrepancy between the UI and the fill.

### 10.5 Portfolio valuation and LLM context

```python
def portfolio_value(positions, cash: float, cache: PriceCache) -> float:
    prices = cache.get_all()                     # one consistent snapshot
    return cash + sum(
        p.quantity * (prices[p.ticker].price if p.ticker in prices else p.avg_cost)
        for p in positions
    )
```

If a holding has no price yet (Massive, before the first poll), fall back to `avg_cost`, so totals never drop to zero. The 30 s snapshot task and the chat context builder (`/api/chat`) use the same function. The chat context can also include `day_change_percent` per ticker from `cache.get_all()`.

---

## 11. Frontend Contract

```ts
// frontend: types/market.ts
export interface PriceUpdate {
  ticker: string;
  price: number;
  previous_price: number;
  timestamp: number;                 // Unix seconds (float)
  change: number;                    // vs previous update
  change_percent: number;
  direction: "up" | "down" | "flat";
  reference_price: number | null;    // prev close (Massive) / session start (simulator)
  day_change: number | null;
  day_change_percent: number | null; // watchlist "daily change %"
}
export type PriceMap = Record<string, PriceUpdate>;
```

```ts
const es = new EventSource("/api/stream/prices");
es.onopen = () => setStatus("connected");                 // green dot
es.onerror = () => setStatus(es.readyState === EventSource.CLOSED ? "disconnected"   // red
                                                                  : "reconnecting"); // yellow
es.onmessage = (e) => {
  const prices: PriceMap = JSON.parse(e.data);
  for (const [ticker, u] of Object.entries(prices)) {
    const last = lastPrice.get(ticker);
    if (last !== undefined && u.price !== last) flash(ticker, u.price > last ? "up" : "down");
    lastPrice.set(ticker, u.price);
    appendSparkline(ticker, u.timestamp, u.price);   // dedupe on timestamp
  }
};
```

- Flash by comparing against the **client's own** last price, not `direction`. Every event carries every ticker, and `direction` describes that ticker's last server-side update, which may be the same one the client already rendered.
- Under Massive, consecutive events can repeat a ticker with the same `timestamp`. Skip those points when appending to sparklines.

---

## 12. Testing

The existing six test modules stay. Two tests in `test_massive.py` change behaviour:

- `test_timestamp_conversion` (asserts the wrong ms attribute)
- `test_start_immediate_poll` (asserts the blocking first poll)

Delete those two. Rewrite the rest of that file's MagicMock-based snapshot tests on top of the helpers below: MagicMock invents any attribute it is asked for, which is exactly how `last_trade.timestamp` passed CI. Add these two new modules.

### 12.1 `tests/market/test_massive_parsing.py`

**File: `backend/tests/market/test_massive_parsing.py`**

```python
"""Massive parsing tests against the real massive model classes (no MagicMock).

MagicMock invents any attribute you ask for, which is how a parser reading a
non-existent `last_trade.timestamp` passed every test. These tests build
snapshots with TickerSnapshot.from_dict from API-shaped JSON instead.
"""

import time

from massive.rest.models import TickerSnapshot

from app.market.cache import PriceCache
from app.market.massive_client import MassiveDataSource, parse_snapshot, to_unix_seconds

NS = 1_765_560_000_123_456_789  # nanosecond SIP timestamp


def snapshot(ticker="AAPL", **overrides) -> TickerSnapshot:
    raw = {
        "ticker": ticker,
        "todaysChange": 1.61,
        "todaysChangePerc": 0.83,
        "updated": NS,
        "day": {"o": 193.1, "h": 195.0, "l": 192.5, "c": 194.8, "v": 41_000_000},
        "prevDay": {"o": 190.0, "h": 193.5, "l": 189.7, "c": 193.2, "v": 52_000_000},
        "lastTrade": {"p": 194.81, "s": 100, "x": 4, "t": NS},
        "min": {"c": 194.79, "t": 1_765_559_940_000},
    }
    raw.update(overrides)
    return TickerSnapshot.from_dict(raw)


class FakeClient:
    def __init__(self, snapshots=None, error=None):
        self.snapshots, self.error, self.calls = snapshots or [], error, []

    def get_snapshot_all(self, market_type, tickers):
        self.calls.append(list(tickers))
        if self.error:
            raise self.error
        return self.snapshots


class TestToUnixSeconds:
    def test_units_inferred_from_magnitude(self):
        assert to_unix_seconds(NS) == NS / 1e9
        assert to_unix_seconds(1_765_560_000_123) == 1_765_560_000.123
        assert to_unix_seconds(1_765_560_000) == 1_765_560_000.0

    def test_missing_or_zero(self):
        assert to_unix_seconds(None) is None
        assert to_unix_seconds(0) is None


class TestParseSnapshot:
    def test_full_snapshot(self):
        q = parse_snapshot(snapshot())
        assert q.ticker == "AAPL"
        assert q.price == 194.81
        assert q.timestamp == NS / 1e9
        assert q.reference_price == 193.2

    def test_premarket_without_trade_falls_back_to_minute_bar(self):
        q = parse_snapshot(snapshot(lastTrade={}))
        assert q.price == 194.79

    def test_only_previous_close(self):
        snap = TickerSnapshot.from_dict({"ticker": "AAPL", "prevDay": {"c": 193.2}})
        q = parse_snapshot(snap)
        assert q.price == 193.2
        assert abs(q.timestamp - time.time()) < 5

    def test_no_price_anywhere(self):
        assert parse_snapshot(TickerSnapshot.from_dict({"ticker": "ZZZZ"})) is None


class TestMassivePoll:
    async def test_poll_writes_cache(self):
        cache = PriceCache()
        client = FakeClient([snapshot("AAPL"), snapshot("MSFT")])
        source = MassiveDataSource("key", cache, client=client)
        source._tickers = ["AAPL", "MSFT"]
        assert await source._poll_once() is True
        u = cache.get("AAPL")
        assert u.price == 194.81
        assert u.reference_price == 193.2
        assert u.day_change_percent == round((194.81 - 193.2) / 193.2 * 100, 4)

    async def test_failure_backs_off_then_recovers(self):
        cache = PriceCache()
        source = MassiveDataSource("key", cache, poll_interval=15, client=FakeClient(error=RuntimeError("429")))
        source._tickers = ["AAPL"]
        assert await source._poll_once() is False
        assert source._next_delay() == 30
        assert await source._poll_once() is False
        assert source._next_delay() == 60
        source._client = FakeClient([snapshot()])
        assert await source._poll_once() is True
        assert source._next_delay() == 15

    async def test_backoff_is_capped(self):
        source = MassiveDataSource("key", PriceCache(), poll_interval=15, max_backoff=120)
        source._failures = 10
        assert source._next_delay() == 120

    async def test_unwatched_ticker_in_response_is_ignored(self):
        cache = PriceCache()
        source = MassiveDataSource("key", cache, client=FakeClient([snapshot("TSLA")]))
        source._tickers = ["AAPL"]
        await source._poll_once()
        assert "TSLA" not in cache

    async def test_start_and_tickers_are_normalized(self):
        client = FakeClient([snapshot("AAPL")])
        source = MassiveDataSource("key", PriceCache(), poll_interval=60, client=client)
        await source.start([" aapl ", "AAPL"])
        assert source.get_tickers() == ["AAPL"]
        await source.stop()
```

### 12.2 `tests/market/test_stream.py`

**File: `backend/tests/market/test_stream.py`**

```python
"""SSE generator and router tests (no ASGI server needed)."""

import asyncio
import json

from app.market.cache import PriceCache
from app.market.stream import create_stream_router, generate_price_events


class FakeRequest:
    """Minimal stand-in for starlette Request: disconnects after N checks."""

    def __init__(self, checks_before_disconnect: int = 100):
        self.client = None
        self._left = checks_before_disconnect

    async def is_disconnected(self) -> bool:
        self._left -= 1
        return self._left < 0


async def collect(gen, n):
    out = []
    async for frame in gen:
        out.append(frame)
        if len(out) == n:
            break
    return out


async def test_first_frames_are_retry_then_prices():
    cache = PriceCache()
    cache.update("AAPL", 190.0)
    frames = await collect(generate_price_events(cache, FakeRequest(), interval=0.01), 2)
    assert frames[0] == "retry: 1000\n\n"
    payload = json.loads(frames[1].removeprefix("data: "))
    assert payload["AAPL"]["price"] == 190.0
    assert payload["AAPL"]["direction"] == "flat"


async def test_unchanged_cache_sends_heartbeat_not_data():
    cache = PriceCache()
    cache.update("AAPL", 190.0)
    gen = generate_price_events(cache, FakeRequest(), interval=0.01, heartbeat=0.03)
    frames = await asyncio.wait_for(collect(gen, 3), timeout=2)
    assert frames[2] == ": keep-alive\n\n"


async def test_stops_when_client_disconnects():
    cache = PriceCache()
    frames = [f async for f in generate_price_events(cache, FakeRequest(2), interval=0.01)]
    # An empty cache still sends one empty map, then the generator ends
    assert frames == ["retry: 1000\n\n", "data: {}\n\n"]


def test_each_router_is_independent():
    r1 = create_stream_router(PriceCache())
    r2 = create_stream_router(PriceCache())
    assert r1 is not r2
    assert [r.path for r in r2.routes] == ["/api/stream/prices"]
```

### 12.3 Additional cases to add to existing modules

```python
# test_models.py
def test_day_change_percent():
    u = PriceUpdate("AAPL", 191.9, 191.0, reference_price=190.0)
    assert u.day_change == 1.9 and u.day_change_percent == 1.0

@pytest.mark.parametrize("raw", ["", "  ", "1ABC", "TOOLONGTICKER", "AA PL", "$AAPL"])
def test_normalize_rejects(raw):
    with pytest.raises(ValueError):
        normalize_ticker(raw)

# test_cache.py
def test_reference_price_sticks_until_overridden():
    c = PriceCache()
    c.update("AAPL", 190.0)
    assert c.update("AAPL", 191.0).reference_price == 190.0
    assert c.update("AAPL", 192.0, reference_price=189.0).reference_price == 189.0

def test_remove_bumps_version():
    c = PriceCache(); c.update("AAPL", 190.0); v = c.version
    c.remove("AAPL"); assert c.version == v + 1
    c.remove("AAPL"); assert c.version == v + 1   # unknown ticker: no bump

# test_simulator.py
def test_seeded_runs_are_reproducible():
    a, b = GBMSimulator(["AAPL", "TSLA"], seed=1), GBMSimulator(["AAPL", "TSLA"], seed=1)
    assert [a.step() for _ in range(50)] == [b.step() for _ in range(50)]

def test_full_default_watchlist_cholesky():
    sim = GBMSimulator(list(SEED_PRICES))          # all 10 defaults
    assert sim._cholesky.shape == (10, 10)

# test_simulator_source.py
async def test_add_before_start_and_normalization():
    cache = PriceCache()
    src = SimulatorDataSource(cache)
    await src.add_ticker(" aapl ")
    assert src.get_tickers() == ["AAPL"] and "AAPL" in cache
```

### 12.4 Run

```bash
cd backend
uv run --extra dev pytest -q
uv run --extra dev pytest --cov=app.market --cov-report=term-missing
uv run --extra dev ruff check app tests
```

---

## 13. Edge Cases & Error Handling

| Case | Behaviour |
|---|---|
| Empty watchlist at startup | `start([])` is fine. SSE sends `data: {}` once, then heartbeats. |
| Duplicate / lower-case add (`"aapl"` twice) | Normalized to `AAPL`; the second add is a no-op. |
| Invalid symbol (`"AA PL"`, `"$X"`) | `normalize_ticker` raises `ValueError`; routes return **400**. |
| Trade on a ticker with no price | `400` "No price available … yet" (Massive only; the simulator always seeds). |
| Ticker removed from watchlist while held | Stays tracked (§10.2); valuation keeps working. |
| Ticker removed while a Massive request is in flight | The result for it is discarded and not written back. |
| Simulator step raises (shouldn't happen) | Logged with traceback; the loop continues on the next tick. |
| Massive outage | Last prices remain in the cache (stale beats blank); backoff up to 120 s; recovers automatically. |
| Many browser tabs | Each runs its own generator doing O(tickers) work every 500 ms. That is trivial at this scale. |
| Container restart | The cache is in-memory and rebuilt at startup from the watchlist ∪ positions in SQLite. Simulator prices restart from the seed values; that's acceptable for a simulated market. |

---

## 14. Changes From the Current Implementation

Severity reflects user impact. Items 1 and 2 were reproduced against the current code.

| # | Severity | Where | Problem | Fix (this doc) |
|---|---|---|---|---|
| 1 | **Critical** | `massive_client.py` `_poll_once` | Reads `snap.last_trade.timestamp`, which doesn't exist on `massive`'s `LastTrade` (it has `sip_timestamp`, in **ns**). Every snapshot raises `AttributeError` and is skipped, so **Massive mode never populates the cache**. Tests pass only because MagicMock fakes the attribute. | `parse_snapshot()` + `to_unix_seconds()` (§7.2–7.3); real-model tests (§12.1) |
| 2 | High | `stream.py` | A module-level `router` is reused, so each `create_stream_router()` call adds a duplicate route. | Router created inside the factory (§9) |
| 3 | High | `massive_client.py` | No fallback when `last_trade` is missing (pre-market, thin symbols). | Price fallback chain (§7.2) |
| 4 | Medium | `massive_client.py` `start()` | Awaits the first poll, which can block app startup for ~40 s if the API is unreachable. | Loop polls immediately (§7.3) |
| 5 | Medium | models / cache / SSE | No daily-change baseline; PLAN asks for "daily change %" in the watchlist. | `reference_price`, `day_change_percent` (§4) |
| 6 | Medium | simulator vs Massive | Ticker normalization is inconsistent (simulator: none), and there is no symbol validation. | `normalize_ticker()` used everywhere (§4.1) |
| 7 | Medium | `stream.py` | No heartbeat; idle proxies may drop the stream under Massive. An empty cache sends nothing. | `: keep-alive`, empty map (§9) |
| 8 | Low | `massive_client.py` | The live ticker list is passed to the worker thread; removals during a request are re-added to the cache; no backoff. | List copy, post-filter, backoff (§7.3) |
| 9 | Low | `simulator.py` | Global RNG (not reproducible); `dt` is fixed even if `update_interval` changes; `add_ticker()` before `start()` is dropped. | Seeded private RNGs, derived `dt`, simulator built in `__init__` (§6.2) |
| 10 | Low | `cache.py` | `timestamp or time.time()` treats `0.0` as missing; `remove()` doesn't bump `version`; `version` read without the lock. | §4.3 |
| 11 | Low | `factory.py` | Poll interval not configurable. | `MASSIVE_POLL_INTERVAL` (§8) |

The public API (`PriceCache`, `PriceUpdate`, `MarketDataSource`, `create_market_data_source`, `create_stream_router`) is unchanged and only extended, so no downstream code needs to change. The new `PriceUpdate.to_dict()` keys are additive for the frontend.

---

## 15. Configuration Reference

| Setting | Where | Default | Notes |
|---|---|---|---|
| `MASSIVE_API_KEY` | env | empty | Non-empty selects Massive; otherwise the simulator. |
| `MASSIVE_POLL_INTERVAL` | env | `15` | Seconds, minimum 1. Free tier: keep 15. |
| `update_interval` | `SimulatorDataSource(...)` | `0.5` s | Tick length; `dt` derives from it. |
| `event_probability` | `SimulatorDataSource(...)` | `0.001` | Shock chance per ticker per tick. |
| `seed` | `SimulatorDataSource(...)` / `GBMSimulator(...)` | `None` | Set for reproducible runs. |
| `max_backoff` | `MassiveDataSource(...)` | `120` s | Cap for the failure backoff. |
| SSE `interval` | `generate_price_events` | `0.5` s | Cache check cadence. |
| SSE `heartbeat` | `generate_price_events` | `15` s | Keep-alive comment after this much silence. |
| SSE `retry` | first frame | `1000` ms | `EventSource` reconnect delay. |
| `RESTClient` timeouts / retries | `massive` defaults | 10 s / 3 | Retries 413/429/499/5xx with backoff. |
