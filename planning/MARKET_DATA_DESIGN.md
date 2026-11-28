# Market Data Backend — Detailed Design (v2)

Implementation-ready design for the FinAlly market data subsystem: the unified
data-source interface, the shared price cache, the GBM simulator, the Massive
(Polygon.io) REST poller, the SSE stream, and how all of it plugs into the
FastAPI app and the rest of the backend (watchlist, trades, portfolio).

Everything in this document lives under `backend/app/market/` unless stated
otherwise. Every code block headed **File:** is a complete module, ready to copy.

> **Relationship to existing docs.** A first version of this subsystem is already
> in `backend/app/market/` (summarized in `MARKET_DATA_SUMMARY.md`; the original
> design is in `archive/MARKET_DATA_DESIGN.md`). This v2 design keeps the same
> architecture and public API. It fixes one bug that stops real market data from
> working, closes the open items from `archive/MARKET_DATA_REVIEW.md`, and adds
> the "daily change %" the watchlist needs (PLAN.md §10). §2 lists every change.

---

## Table of Contents

1. [Architecture](#1-architecture)
2. [Changes from the Current Implementation](#2-changes-from-the-current-implementation)
3. [File Layout & Public API](#3-file-layout--public-api)
4. [Data Model — `models.py`](#4-data-model--modelspy)
5. [Price Cache — `cache.py`](#5-price-cache--cachepy)
6. [Unified Interface — `interface.py`](#6-unified-interface--interfacepy)
7. [Seed Data — `seed_prices.py`](#7-seed-data--seed_pricespy)
8. [GBM Simulator — `simulator.py`](#8-gbm-simulator--simulatorpy)
9. [Massive API Client — `massive_client.py`](#9-massive-api-client--massive_clientpy)
10. [Factory — `factory.py`](#10-factory--factorypy)
11. [SSE Stream — `stream.py`](#11-sse-stream--streampy)
12. [FastAPI Integration](#12-fastapi-integration)
13. [Using Market Data from Other Backend Code](#13-using-market-data-from-other-backend-code)
14. [Frontend Contract](#14-frontend-contract)
15. [Testing](#15-testing)
16. [Error Handling & Edge Cases](#16-error-handling--edge-cases)
17. [Configuration Reference](#17-configuration-reference)
18. [Implementation Checklist](#18-implementation-checklist)

---

## 1. Architecture

```
                 ┌─────────────────────────── MarketDataSource (ABC) ───────────────────────────┐
                 │  start(tickers)  stop()  add_ticker(t)  remove_ticker(t)  get_tickers()      │
                 └──────────────┬───────────────────────────────────────────┬──────────────────┘
                                │                                           │
                 SimulatorDataSource                             MassiveDataSource
                 (default: no API key)                           (MASSIVE_API_KEY set)
                 GBMSimulator.step() every 0.5s                  GET /v2/snapshot/... every 15s
                                │                                           │
                                └──────────────── writes ───────────────────┘
                                                    ▼
                                    PriceCache  (thread-safe, in-memory,
                                                 latest PriceUpdate per ticker,
                                                 monotonic version counter)
                                                    │ reads
              ┌─────────────────────────┬───────────┴────────────┬──────────────────────────┐
              ▼                         ▼                        ▼                          ▼
   GET /api/stream/prices     POST /api/portfolio/trade   GET /api/portfolio        POST /api/chat
   (SSE, every ~0.5s when     (execution price)           GET /api/watchlist        (LLM context)
    version changed)                                       (valuation, prices)
```

Rules:

1. **One producer, many consumers.** Exactly one `MarketDataSource` runs per
   process. It is the only thing that writes to the `PriceCache`. Every consumer
   reads only from the cache and never calls the data source for prices.
2. **Sources are interchangeable.** Nothing outside `factory.py` knows which
   source is running. Both sources produce the same `PriceUpdate` objects.
3. **The source's ticker set = watchlist ∪ open positions.** The watchlist
   service and trade service keep it in sync (§13), so held positions can
   always be valued.
4. **Async-friendly, thread-safe.** Producers run as asyncio tasks. The Massive
   HTTP call runs in a worker thread through `asyncio.to_thread`. The cache uses a
   `threading.Lock`, so it is safe from both the event loop and worker threads.

---

## 2. Changes from the Current Implementation

| # | Area | Current behavior | v2 design | Why |
|---|------|------------------|-----------|-----|
| 1 | **Massive parsing (bug)** | Reads `snap.last_trade.timestamp` | Reads `last_trade.sip_timestamp` (**nanoseconds**), with fallbacks | `massive`'s `LastTrade` model has no `timestamp` attribute. Every real snapshot raises `AttributeError` and is skipped, so **the cache never receives a real price**. The unit tests use `MagicMock`, which accepts any attribute, so they hide the bug. Confirmed with real `TickerSnapshot.from_dict` objects. |
| 2 | Massive price fallback | `last_trade.price` only | `last_trade.price` → `min.close` → `day.close` → `prev_day.close` | Before the market opens the snapshot can be missing a last trade |
| 3 | Daily change | Only tick-to-tick `change_percent` | New `session_open` field + `day_change` / `day_change_percent` | PLAN §10: the watchlist shows "daily change %" |
| 4 | Ticker normalization | Massive uppercases; simulator doesn't | `normalize_ticker()` validates at the API boundary; both sources uppercase | `"aapl"` and `"AAPL"` would otherwise be tracked as two different tickers |
| 5 | Cache removal | `remove()` doesn't bump `version` | `remove()` bumps `version` | Otherwise SSE clients keep showing a removed ticker until the next price tick (up to 15s with Massive) |
| 6 | `version` read | Read without lock | Read under lock; new atomic `snapshot()` | Review §3.4; correct on free-threaded Python |
| 7 | SSE router | Module-level `router` that the factory mutates | Router created inside `create_stream_router()` | Review §3.6: calling it twice registered the route twice |
| 8 | SSE keep-alive | Silent while nothing changes | `: keep-alive` comment every 15s | With Massive, prices change only every 15s; proxies may drop idle connections |
| 9 | SSE cancellation | Catches `CancelledError` and swallows it | Lets it propagate (logging in `finally`) | Swallowing cancellation breaks clean server shutdown |
| 10 | Simulator `dt` | Fixed to 0.5s even if `update_interval` changes | `dt = update_interval / TRADING_SECONDS_PER_YEAR` | Keeps volatility correct for any tick rate |
| 11 | Simulator randomness | Global `random` / `np.random` | Injected `np.random.Generator` (`seed=` param) | Deterministic unit tests |
| 12 | Unknown-ticker seed price | `random.uniform(50, 300)` | Deterministic from a CRC32 hash of the symbol | The same ticker starts at the same price after a restart |
| 13 | Cholesky failure | Would raise `LinAlgError` | Falls back to uncorrelated draws, logs a warning | A bad correlation table can never crash the price loop |
| 14 | Massive mid-poll removal | A ticker removed during an in-flight poll is re-added to the cache | Results for tickers no longer tracked are dropped | Prevents "zombie" tickers |
| 15 | Massive unchanged data | Every poll bumps `version` | Skips identical (price, timestamp) | No pointless SSE pushes when the market is closed |
| 16 | Massive failures | Fixed 15s retry | Exponential backoff (×2, capped at ×8) on consecutive failures; `RESTClient(retries=1)` | Respects the free-tier rate limit (5/min) after HTTP 429 |
| 17 | Poll interval | Hard-coded 15s | `MASSIVE_POLL_INTERVAL` env var (default 15, min 1) | PLAN §6: "configurable interval" for paid tiers |
| 18 | Double `start()` | Undefined | Raises `RuntimeError` | Fail fast |

The public import surface (`from app.market import ...`) only gains names. The
existing call sites in `MARKET_DATA_SUMMARY.md` keep working unchanged.

---

## 3. File Layout & Public API

```
backend/app/market/
  __init__.py         # Public re-exports (below)
  models.py           # PriceUpdate, normalize_ticker
  cache.py            # PriceCache
  interface.py        # MarketDataSource ABC
  seed_prices.py      # DEFAULT_TICKERS, SEED_PRICES, TICKER_PARAMS, correlations, seed_price_for()
  simulator.py        # GBMSimulator + SimulatorDataSource
  massive_client.py   # parse_snapshot() + MassiveDataSource
  factory.py          # create_market_data_source()
  stream.py           # create_stream_router(), generate_price_events()
```

**File: `backend/app/market/__init__.py`**

```python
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
```

Other backend packages import **only** from `app.market`, never from its submodules.

---

## 4. Data Model — `models.py`

`PriceUpdate` is the only data structure that leaves the market data layer.

Two kinds of "change" are exposed:

| Field | Meaning | Used for |
|---|---|---|
| `change`, `change_percent`, `direction` | Since the **previous tick** | Green/red price flash animation |
| `day_change`, `day_change_percent` | Since `session_open` | "Daily change %" column in the watchlist |

`session_open` is the reference price for the trading session:
- **Simulator:** the price the ticker had when the simulator started tracking it
  (its seed price).
- **Massive:** the previous trading day's close (`prev_day.close`), which is what
  brokerages show as "today's change".

**File: `backend/app/market/models.py`**

```python
"""Data models for market data."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

# 1-10 chars, starts with a letter; allows class shares like "BRK.B" or "BF-B".
_TICKER_RE = re.compile(r"[A-Z][A-Z0-9.\-]{0,9}")


def normalize_ticker(raw: str) -> str:
    """Strip + uppercase a ticker symbol and validate its shape.

    Raises ValueError for anything that can't be a US equity symbol.
    API routes call this at the boundary; data sources can assume clean input.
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
    session_open: float | None = None  # Reference price for "daily change"

    # --- Tick-to-tick (drives the flash animation) ---

    @property
    def change(self) -> float:
        """Absolute change since the previous update."""
        return round(self.price - self.previous_price, 4)

    @property
    def change_percent(self) -> float:
        """Percent change since the previous update."""
        if self.previous_price == 0:
            return 0.0
        return round((self.price - self.previous_price) / self.previous_price * 100, 4)

    @property
    def direction(self) -> str:
        """'up', 'down', or 'flat' relative to the previous update."""
        if self.price > self.previous_price:
            return "up"
        if self.price < self.previous_price:
            return "down"
        return "flat"

    # --- Session (drives the "daily change %" column) ---

    @property
    def day_change(self) -> float | None:
        if not self.session_open:
            return None
        return round(self.price - self.session_open, 4)

    @property
    def day_change_percent(self) -> float | None:
        if not self.session_open:
            return None
        return round((self.price - self.session_open) / self.session_open * 100, 4)

    def to_dict(self) -> dict:
        """Serialize for JSON / SSE. The single serialization point."""
        return {
            "ticker": self.ticker,
            "price": self.price,
            "previous_price": self.previous_price,
            "timestamp": self.timestamp,
            "change": self.change,
            "change_percent": self.change_percent,
            "direction": self.direction,
            "session_open": self.session_open,
            "day_change": self.day_change,
            "day_change_percent": self.day_change_percent,
        }
```

Example:

```python
>>> u = PriceUpdate("AAPL", price=191.20, previous_price=191.15,
...                 timestamp=1764340000.5, session_open=190.00)
>>> u.direction, u.change, u.day_change_percent
('up', 0.05, 0.6316)
>>> normalize_ticker("  brk.b ")
'BRK.B'
>>> normalize_ticker("$$$")
ValueError: Invalid ticker symbol: '$$$'
```

Design notes:
- `frozen=True` makes updates immutable value objects, so they can be shared across
  tasks and threads without copying. `slots=True` saves memory: we create ~20 per second.
- All derived values are properties, so they can never disagree with `price`.
- `session_open` is optional with a default, so existing
  `PriceUpdate(ticker, price, previous_price)` calls keep working.

---

## 5. Price Cache — `cache.py`

The cache stores the latest `PriceUpdate` per ticker plus a monotonically
increasing `version`. The version is bumped on every write *and* removal. SSE
streams compare versions to decide whether there's anything new to push.

**File: `backend/app/market/cache.py`**

```python
"""Thread-safe in-memory price cache."""

from __future__ import annotations

import math
import time
from threading import Lock

from .models import PriceUpdate


class PriceCache:
    """Latest price per ticker. One writer (the active data source), many readers.

    Thread-safe: the Massive poller may write from a worker thread while SSE
    streams and API routes read on the event loop.
    """

    def __init__(self) -> None:
        self._prices: dict[str, PriceUpdate] = {}
        self._lock = Lock()
        self._version = 0

    # --- Writes ---

    def update(
        self,
        ticker: str,
        price: float,
        timestamp: float | None = None,
        session_open: float | None = None,
    ) -> PriceUpdate:
        """Record a new price and return the resulting PriceUpdate.

        - previous_price is the last cached price (== price on first update, so
          the first update is always 'flat').
        - session_open, if omitted, is carried over from the previous update.
        - Prices are rounded to cents; sources keep full precision internally.
        """
        if not math.isfinite(price) or price <= 0:
            raise ValueError(f"Invalid price for {ticker}: {price!r}")

        with self._lock:
            prev = self._prices.get(ticker)
            if session_open is None and prev is not None:
                session_open = prev.session_open

            update = PriceUpdate(
                ticker=ticker,
                price=round(price, 2),
                previous_price=prev.price if prev else round(price, 2),
                timestamp=time.time() if timestamp is None else timestamp,
                session_open=None if session_open is None else round(session_open, 2),
            )
            self._prices[ticker] = update
            self._version += 1
            return update

    def remove(self, ticker: str) -> None:
        """Drop a ticker. Bumps version so SSE clients see the removal promptly."""
        with self._lock:
            if self._prices.pop(ticker, None) is not None:
                self._version += 1

    # --- Reads ---

    def get(self, ticker: str) -> PriceUpdate | None:
        with self._lock:
            return self._prices.get(ticker)

    def get_price(self, ticker: str) -> float | None:
        update = self.get(ticker)
        return update.price if update else None

    def get_all(self) -> dict[str, PriceUpdate]:
        """Shallow copy of all prices (PriceUpdate objects are immutable)."""
        with self._lock:
            return dict(self._prices)

    def snapshot(self) -> tuple[int, dict[str, PriceUpdate]]:
        """Atomically read (version, all prices). Used by the SSE stream."""
        with self._lock:
            return self._version, dict(self._prices)

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def __len__(self) -> int:
        with self._lock:
            return len(self._prices)

    def __contains__(self, ticker: object) -> bool:
        with self._lock:
            return ticker in self._prices
```

Example:

```python
cache = PriceCache()
cache.update("AAPL", 190.0, session_open=190.0)   # flat, version=1
u = cache.update("AAPL", 190.1234)                 # up,   version=2
assert (u.price, u.previous_price, u.session_open) == (190.12, 190.0, 190.0)
version, prices = cache.snapshot()                  # (2, {"AAPL": PriceUpdate(...)})
cache.remove("AAPL")                                # version=3
```

Why a version counter instead of an asyncio.Event or pub/sub? The SSE loop
already wakes every 500ms. An integer comparison is the cheapest possible change
check, needs no per-client subscription bookkeeping, and works the same for
both sources.

---

## 6. Unified Interface — `interface.py`

The contract is unchanged from v1. The docstrings are tightened.

**File: `backend/app/market/interface.py`**

```python
"""Abstract interface for market data sources."""

from __future__ import annotations

from abc import ABC, abstractmethod


class MarketDataSource(ABC):
    """Contract for market data providers.

    Implementations push PriceUpdates into a shared PriceCache on their own
    schedule. Downstream code never asks a source for prices; it reads the cache.

    Lifecycle:
        source = create_market_data_source(cache)
        await source.start(["AAPL", "GOOGL", ...])   # cache is populated on return*
        await source.add_ticker("PYPL")
        await source.remove_ticker("GOOGL")
        await source.stop()

    * Simulator: always. Massive: after the first poll succeeds.
    """

    @abstractmethod
    async def start(self, tickers: list[str]) -> None:
        """Begin producing updates for `tickers`. Raises RuntimeError if already started."""

    @abstractmethod
    async def stop(self) -> None:
        """Stop the background task. Idempotent. No cache writes after it returns."""

    @abstractmethod
    async def add_ticker(self, ticker: str) -> None:
        """Start tracking a ticker. No-op if already tracked.

        Simulator: the price is in the cache when this returns.
        Massive: the price appears after the next poll.
        """

    @abstractmethod
    async def remove_ticker(self, ticker: str) -> None:
        """Stop tracking a ticker and remove it from the cache. No-op if absent."""

    @abstractmethod
    def get_tickers(self) -> list[str]:
        """Currently tracked tickers, in insertion order."""
```

Why the source writes to the cache instead of returning prices: the two sources
have very different rhythms (2 Hz vs. every 15s). Having them push into a cache
separates the production rate from the consumption rate. The SSE stream, trade
execution and portfolio valuation always see "the latest known price" without
knowing or caring how it got there.

---

## 7. Seed Data — `seed_prices.py`

**File: `backend/app/market/seed_prices.py`**

```python
"""Seed prices and per-ticker parameters for the market simulator."""

from __future__ import annotations

import zlib

# The default watchlist (PLAN.md §7), in display order.
DEFAULT_TICKERS: list[str] = [
    "AAPL", "GOOGL", "MSFT", "AMZN", "TSLA", "NVDA", "META", "JPM", "V", "NFLX",
]

# Realistic starting prices for the default watchlist.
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

# Per-ticker GBM parameters.
#   sigma: annualized volatility (higher = more movement)
#   mu:    annualized drift (expected return)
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

# Parameters for tickers not listed above (added dynamically).
DEFAULT_PARAMS: dict[str, float] = {"sigma": 0.25, "mu": 0.05}

# Sector groups for correlated moves.
CORRELATION_GROUPS: dict[str, set[str]] = {
    "tech": {"AAPL", "GOOGL", "MSFT", "AMZN", "META", "NVDA", "NFLX"},
    "finance": {"JPM", "V"},
}

INTRA_TECH_CORR = 0.6  # Tech stocks move together
INTRA_FINANCE_CORR = 0.5  # Finance stocks move together
CROSS_GROUP_CORR = 0.3  # Between sectors / unknown tickers
TSLA_CORR = 0.3  # TSLA does its own thing

# Range for synthesized seed prices of unknown tickers.
_UNKNOWN_MIN, _UNKNOWN_MAX = 50.0, 300.0


def seed_price_for(ticker: str) -> float:
    """Starting price for a ticker.

    Known tickers use SEED_PRICES. Unknown tickers get a deterministic
    pseudo-random price in [$50, $300), derived from a hash of the symbol,
    so "PYPL" always starts at the same price, even across restarts.
    """
    if ticker in SEED_PRICES:
        return SEED_PRICES[ticker]
    span_cents = int((_UNKNOWN_MAX - _UNKNOWN_MIN) * 100)
    return _UNKNOWN_MIN + (zlib.crc32(ticker.encode()) % span_cents) / 100.0
```

(`zlib.crc32` is used rather than `hash()` because Python randomizes string
hashes per process.)

---

## 8. GBM Simulator — `simulator.py`

### 8.1 The math

Each tick, every price evolves by Geometric Brownian Motion:

```
S(t+dt) = S(t) · exp( (μ − σ²/2)·dt + σ·√dt·Z )
```

- `dt` = tick length as a fraction of a trading year:
  `0.5 s / (252 days × 6.5 h × 3600 s) ≈ 8.48e-8`
- `Z` = a **correlated** standard normal draw: `Z = L · z`, where `z ~ N(0, I)` and
  `L` is the Cholesky factor of the sector correlation matrix `C` (`C = L·Lᵀ`).
- Shock events: each ticker, each tick, with probability `p = 0.001`, multiply
  by `1 ± U(2%, 5%)`.

What that produces at 0.5s ticks (one standard deviation per tick ≈ `S·σ·√dt`):

| Ticker | Price | σ | Typical tick move | GBM-only move over 1 hour (7200 ticks) |
|---|---|---|---|---|
| V | $280 | 0.17 | ±1.4¢ | ±$1.18 (0.42%) |
| AAPL | $190 | 0.22 | ±1.2¢ | ±$1.03 (0.54%) |
| TSLA | $250 | 0.50 | ±3.6¢ | ±$3.10 (1.24%) |
| NVDA | $800 | 0.40 | ±9.3¢ | ±$7.91 (0.99%) |

Shock frequency: 10 tickers × 2 ticks/s × 0.001 ≈ one shock somewhere every
~50s, enough to keep the dashboard lively.

**Shocks dominate long-run movement.** Each ticker averages ~7 shocks per hour
(7200 × 0.001) of ±2–5% (RMS ≈ 3.6%). That adds a random walk of about
√7.2 × 3.6% ≈ **±10% per hour**, much larger than the GBM diffusion above. This
is deliberate demo drama, and the v1 default is kept. If long sessions drift too
far, lower `event_probability` to `0.0002` (~±4%/hour, one shock somewhere every
~4 minutes).

Properties: prices stay strictly positive (`exp` > 0, and shocks are at most
−5%). Correlation makes the tech names visibly move together. Drift is
negligible over a session (μ·dt ≈ 4e-9 per tick).

### 8.2 Correlation matrix

Pairwise ρ:

| Pair | ρ |
|---|---|
| Either is TSLA | 0.3 |
| Both tech | 0.6 |
| Both finance | 0.5 |
| Anything else (cross-sector, unknown tickers) | 0.3 |

Example for `[AAPL, MSFT, JPM, TSLA]`:

```
        AAPL  MSFT  JPM   TSLA
AAPL  [ 1.0   0.6   0.3   0.3 ]
MSFT  [ 0.6   1.0   0.3   0.3 ]
JPM   [ 0.3   0.3   1.0   0.3 ]
TSLA  [ 0.3   0.3   0.3   1.0 ]
```

This structure is positive definite for any number of tickers (every
off-diagonal entry is between 0.3 and 0.6 and blocks are uniform), so Cholesky
succeeds. A defensive fallback to uncorrelated draws protects against future
edits to the table. The matrix is rebuilt on every add/remove: O(n³) but
n < 50, so it takes microseconds.

### 8.3 Code

**File: `backend/app/market/simulator.py`**

```python
"""GBM-based market simulator."""

from __future__ import annotations

import asyncio
import logging
import math

import numpy as np

from .cache import PriceCache
from .interface import MarketDataSource
from .seed_prices import (
    CORRELATION_GROUPS,
    CROSS_GROUP_CORR,
    DEFAULT_PARAMS,
    INTRA_FINANCE_CORR,
    INTRA_TECH_CORR,
    TICKER_PARAMS,
    TSLA_CORR,
    seed_price_for,
)

logger = logging.getLogger(__name__)


class GBMSimulator:
    """Correlated Geometric Brownian Motion for a dynamic set of tickers.

    Pure computation: no asyncio, no cache. step() advances one tick and
    returns {ticker: price rounded to cents}; full precision is kept internally.
    """

    TRADING_SECONDS_PER_YEAR = 252 * 6.5 * 3600  # 5,896,800
    DEFAULT_DT = 0.5 / TRADING_SECONDS_PER_YEAR  # ~8.48e-8 (one 500ms tick)

    def __init__(
        self,
        tickers: list[str],
        dt: float = DEFAULT_DT,
        event_probability: float = 0.001,
        rng: np.random.Generator | None = None,
    ) -> None:
        self._dt = dt
        self._sqrt_dt = math.sqrt(dt)
        self._event_prob = event_probability
        self._rng = rng if rng is not None else np.random.default_rng()

        self._tickers: list[str] = []
        self._prices: dict[str, float] = {}
        self._params: dict[str, dict[str, float]] = {}
        self._cholesky: np.ndarray | None = None

        for ticker in tickers:
            self._add_ticker_internal(ticker)
        self._rebuild_cholesky()

    # --- Public API ---

    def step(self) -> dict[str, float]:
        """Advance every ticker by one tick. Hot path: called every 500ms."""
        n = len(self._tickers)
        if n == 0:
            return {}

        z = self._rng.standard_normal(n)
        if self._cholesky is not None:
            z = self._cholesky @ z
        shock_mask = self._rng.random(n) < self._event_prob

        result: dict[str, float] = {}
        for i, ticker in enumerate(self._tickers):
            mu = self._params[ticker]["mu"]
            sigma = self._params[ticker]["sigma"]

            drift = (mu - 0.5 * sigma * sigma) * self._dt
            diffusion = sigma * self._sqrt_dt * z[i]
            price = self._prices[ticker] * math.exp(drift + diffusion)

            if shock_mask[i]:
                magnitude = self._rng.uniform(0.02, 0.05)
                sign = 1.0 if self._rng.random() < 0.5 else -1.0
                price *= 1.0 + sign * magnitude
                logger.debug("Shock on %s: %+.1f%%", ticker, sign * magnitude * 100)

            self._prices[ticker] = price
            result[ticker] = round(price, 2)
        return result

    def add_ticker(self, ticker: str) -> None:
        if ticker in self._prices:
            return
        self._add_ticker_internal(ticker)
        self._rebuild_cholesky()

    def remove_ticker(self, ticker: str) -> None:
        if ticker not in self._prices:
            return
        self._tickers.remove(ticker)
        del self._prices[ticker]
        del self._params[ticker]
        self._rebuild_cholesky()

    def get_price(self, ticker: str) -> float | None:
        return self._prices.get(ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- Internals ---

    def _add_ticker_internal(self, ticker: str) -> None:
        """Add without rebuilding Cholesky (used for batch init)."""
        if ticker in self._prices:
            return
        self._tickers.append(ticker)
        self._prices[ticker] = seed_price_for(ticker)
        self._params[ticker] = dict(TICKER_PARAMS.get(ticker, DEFAULT_PARAMS))

    def _rebuild_cholesky(self) -> None:
        n = len(self._tickers)
        if n <= 1:
            self._cholesky = None
            return

        corr = np.eye(n)
        for i in range(n):
            for j in range(i + 1, n):
                rho = self._pairwise_correlation(self._tickers[i], self._tickers[j])
                corr[i, j] = corr[j, i] = rho

        try:
            self._cholesky = np.linalg.cholesky(corr)
        except np.linalg.LinAlgError:
            logger.warning("Correlation matrix not positive definite; using independent moves")
            self._cholesky = None

    @staticmethod
    def _pairwise_correlation(t1: str, t2: str) -> float:
        if t1 == "TSLA" or t2 == "TSLA":  # In the tech set, but trades on its own story
            return TSLA_CORR
        tech, finance = CORRELATION_GROUPS["tech"], CORRELATION_GROUPS["finance"]
        if t1 in tech and t2 in tech:
            return INTRA_TECH_CORR
        if t1 in finance and t2 in finance:
            return INTRA_FINANCE_CORR
        return CROSS_GROUP_CORR


class SimulatorDataSource(MarketDataSource):
    """MarketDataSource that drives a GBMSimulator from an asyncio task."""

    def __init__(
        self,
        price_cache: PriceCache,
        update_interval: float = 0.5,
        event_probability: float = 0.001,
        seed: int | None = None,
    ) -> None:
        self._cache = price_cache
        self._interval = update_interval
        self._event_prob = event_probability
        self._seed = seed
        self._sim: GBMSimulator | None = None
        self._task: asyncio.Task | None = None

    async def start(self, tickers: list[str]) -> None:
        if self._task is not None:
            raise RuntimeError("SimulatorDataSource already started")

        clean = list(dict.fromkeys(t.strip().upper() for t in tickers))  # dedupe, keep order
        self._sim = GBMSimulator(
            tickers=clean,
            dt=self._interval / GBMSimulator.TRADING_SECONDS_PER_YEAR,
            event_probability=self._event_prob,
            rng=np.random.default_rng(self._seed),
        )
        # Seed the cache so the first SSE event and any trade have prices immediately.
        for ticker in clean:
            self._seed_cache(ticker)

        self._task = asyncio.create_task(self._run_loop(), name="simulator-loop")
        logger.info("Simulator started: %d tickers, %.2fs interval", len(clean), self._interval)

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        logger.info("Simulator stopped")

    async def add_ticker(self, ticker: str) -> None:
        ticker = ticker.strip().upper()
        if self._sim is None:
            raise RuntimeError("add_ticker() called before start()")
        if ticker in self._sim.get_tickers():
            return
        self._sim.add_ticker(ticker)
        self._seed_cache(ticker)  # price available immediately
        logger.info("Simulator: added %s", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = ticker.strip().upper()
        if self._sim is not None:
            self._sim.remove_ticker(ticker)
        self._cache.remove(ticker)
        logger.info("Simulator: removed %s", ticker)

    def get_tickers(self) -> list[str]:
        return self._sim.get_tickers() if self._sim else []

    # --- Internals ---

    def _seed_cache(self, ticker: str) -> None:
        price = self._sim.get_price(ticker) if self._sim else None
        if price is not None:
            self._cache.update(ticker, price, session_open=price)

    async def _run_loop(self) -> None:
        while True:
            try:
                if self._sim is not None:
                    for ticker, price in self._sim.step().items():
                        self._cache.update(ticker, price)
            except Exception:  # never let one bad tick kill the feed
                logger.exception("Simulator step failed")
            await asyncio.sleep(self._interval)
```

Concurrency note: `add_ticker`/`remove_ticker` and `_run_loop` all run on the
event loop, and `step()` contains no `await`. So the simulator's internal lists
are never changed in the middle of a step, and no lock is needed inside
`GBMSimulator`.

Example (deterministic, as used in tests):

```python
sim = GBMSimulator(["AAPL", "MSFT"], rng=np.random.default_rng(42))
sim.step()  # {'AAPL': 190.0, 'MSFT': 419.98}  — ~1-2¢ moves per tick
for _ in range(7200):
    prices = sim.step()
prices      # {'AAPL': 166.36, 'MSFT': 479.44}  — after one hour, shocks included
```

---

## 9. Massive API Client — `massive_client.py`

### 9.1 Endpoint & response

One call fetches every tracked ticker. This matters for the 5 req/min free tier.

```
GET https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,MSFT
Authorization: Bearer <MASSIVE_API_KEY>
```

```python
from massive import RESTClient
from massive.rest.models import SnapshotMarketType

client = RESTClient(api_key=key)
snaps = client.get_snapshot_all(market_type=SnapshotMarketType.STOCKS, tickers=["AAPL", "MSFT"])
# -> list[TickerSnapshot]
```

Raw JSON (abridged) and how the `massive` package maps it. **Use these
attribute names. They were checked against the installed package's models.**

```jsonc
{
  "tickers": [{
    "ticker": "AAPL",                       // snap.ticker
    "todaysChange": 1.2,                    // snap.todays_change
    "todaysChangePerc": 0.63,               // snap.todays_change_percent
    "updated": 1764340000000000000,         // snap.updated            (ns)
    "day":     {"o": 189.0, "h": 191.0, "l": 188.4, "c": 190.5, "v": 5.1e7},  // snap.day.{open,high,low,close,volume}
    "min":     {"c": 190.52, "t": 1764339960000},                             // snap.min.close (minute bar)
    "prevDay": {"c": 189.3},                // snap.prev_day.close   ← session_open
    "lastTrade": {"p": 190.55, "s": 100,    // snap.last_trade.price, .size
                  "t": 1764340000000000000} // snap.last_trade.sip_timestamp (ns!)
  }]
}
```

Pitfalls:
- `LastTrade` has **no** `.timestamp`. It is `.sip_timestamp`, in **nanoseconds**
  for snapshots. (`Agg.timestamp` / `MinuteSnapshot.timestamp` are milliseconds.)
- `Agg` (used for `day` and `prev_day`) has **no** `previous_close` or
  `change_percent`. Use `prev_day.close` and `snap.todays_change_percent`.
- Any sub-object can be `None`, for example `last_trade` before the market opens
  or when the plan doesn't include trades. Unknown symbols are simply missing
  from the response.
- Snapshot data is cleared at 12am ET and refills from ~4am ET. Fields may be
  zero in that window. Treat `0` as missing.

### 9.2 Code

Parsing is a pure module-level function (`parse_snapshot`), so it can be
unit-tested with real `TickerSnapshot.from_dict(...)` objects. Tests should not
use `MagicMock` here, because a mock would hide wrong attribute names (§2, item 1).

**File: `backend/app/market/massive_client.py`**

```python
"""Massive (Polygon.io) REST poller for real market data."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from massive import RESTClient
from massive.rest.models import SnapshotMarketType

from .cache import PriceCache
from .interface import MarketDataSource

logger = logging.getLogger(__name__)

MAX_BACKOFF_MULTIPLIER = 8


@dataclass(frozen=True, slots=True)
class ParsedQuote:
    ticker: str
    price: float
    timestamp: float  # Unix seconds
    session_open: float | None  # previous close


def _to_seconds(ts: int | float | None) -> float | None:
    """Convert a Massive epoch timestamp to seconds, detecting its unit by size.

    Snapshot trade/updated timestamps are nanoseconds; bar timestamps are ms.
    """
    if not ts or ts <= 0:
        return None
    if ts > 1e17:  # ns  (~1.7e18 today)
        return ts / 1e9
    if ts > 1e14:  # µs  (~1.7e15)
        return ts / 1e6
    if ts > 1e11:  # ms  (~1.7e12)
        return ts / 1e3
    return float(ts)  # s


def _positive(*values: Any) -> float | None:
    """First value that is a positive number, else None."""
    for v in values:
        if isinstance(v, (int, float)) and v > 0:
            return float(v)
    return None


def parse_snapshot(snap: Any) -> ParsedQuote | None:
    """Extract (ticker, price, timestamp, session_open) from a TickerSnapshot.

    Returns None when the snapshot has no usable price.
    """
    ticker = getattr(snap, "ticker", None)
    if not ticker:
        return None

    last_trade = getattr(snap, "last_trade", None)
    minute = getattr(snap, "min", None)
    day = getattr(snap, "day", None)
    prev_day = getattr(snap, "prev_day", None)

    price = _positive(
        getattr(last_trade, "price", None),
        getattr(minute, "close", None),
        getattr(day, "close", None),
        getattr(prev_day, "close", None),
    )
    if price is None:
        return None

    timestamp = (
        _to_seconds(getattr(last_trade, "sip_timestamp", None))
        or _to_seconds(getattr(snap, "updated", None))
        or time.time()
    )
    session_open = _positive(getattr(prev_day, "close", None))
    return ParsedQuote(ticker.upper(), price, timestamp, session_open)


class MassiveDataSource(MarketDataSource):
    """Polls the Massive snapshot endpoint for all tracked tickers in one call.

    Rate limits: free tier 5 req/min → 15s default interval.
    Paid tiers can use MASSIVE_POLL_INTERVAL=2..5.
    """

    def __init__(
        self,
        api_key: str,
        price_cache: PriceCache,
        poll_interval: float = 15.0,
        client: Any | None = None,  # injectable for tests
    ) -> None:
        self._api_key = api_key
        self._cache = price_cache
        self._interval = poll_interval
        self._client = client
        self._tickers: list[str] = []
        self._task: asyncio.Task | None = None
        self._failures = 0
        self._warned_missing: set[str] = set()

    async def start(self, tickers: list[str]) -> None:
        if self._task is not None:
            raise RuntimeError("MassiveDataSource already started")
        if self._client is None:
            # retries=1: our own loop retries; extra urllib3 retries burn rate limit
            self._client = RESTClient(api_key=self._api_key, retries=1, read_timeout=10.0)
        self._tickers = list(dict.fromkeys(t.strip().upper() for t in tickers))

        await self._poll_once()  # populate the cache before the app serves requests
        self._task = asyncio.create_task(self._poll_loop(), name="massive-poller")
        logger.info(
            "Massive poller started: %d tickers, %.1fs interval", len(self._tickers), self._interval
        )

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        logger.info("Massive poller stopped")

    async def add_ticker(self, ticker: str) -> None:
        ticker = ticker.strip().upper()
        if ticker not in self._tickers:
            self._tickers.append(ticker)
            logger.info("Massive: added %s (price arrives on next poll)", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = ticker.strip().upper()
        self._tickers = [t for t in self._tickers if t != ticker]
        self._warned_missing.discard(ticker)
        self._cache.remove(ticker)
        logger.info("Massive: removed %s", ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- Internals ---

    async def _poll_loop(self) -> None:
        while True:
            backoff = min(2**self._failures, MAX_BACKOFF_MULTIPLIER)
            await asyncio.sleep(self._interval * backoff)
            await self._poll_once()

    async def _poll_once(self) -> None:
        tickers = list(self._tickers)  # copy: the worker thread must not see mutations
        if not tickers or self._client is None:
            return

        try:
            snapshots = await asyncio.to_thread(self._fetch_snapshots, tickers)
        except Exception as exc:  # 401 bad key, 429 rate limit, network, 5xx...
            self._failures += 1
            log = logger.error if self._failures == 1 else logger.warning
            log("Massive poll failed (%d in a row): %s", self._failures, exc)
            return
        self._failures = 0

        active = set(self._tickers)  # re-read: tickers may have been removed mid-poll
        seen: set[str] = set()
        for snap in snapshots:
            quote = parse_snapshot(snap)
            if quote is None:
                logger.debug("Skipping unusable snapshot: %r", getattr(snap, "ticker", None))
                continue
            seen.add(quote.ticker)
            if quote.ticker not in active:
                continue
            current = self._cache.get(quote.ticker)
            if (
                current is not None
                and current.timestamp == quote.timestamp
                and current.price == round(quote.price, 2)
            ):
                continue  # unchanged (e.g. market closed): don't bump version
            self._cache.update(
                quote.ticker, quote.price, timestamp=quote.timestamp,
                session_open=quote.session_open,
            )

        for missing in set(tickers) - seen - self._warned_missing:
            logger.warning("Massive returned no data for %s (unknown symbol?)", missing)
            self._warned_missing.add(missing)

    def _fetch_snapshots(self, tickers: list[str]) -> list:
        """Blocking HTTP call. Runs in a worker thread via asyncio.to_thread."""
        return self._client.get_snapshot_all(
            market_type=SnapshotMarketType.STOCKS,
            tickers=tickers,
        )
```

Error-handling philosophy: the poller **never raises** out of its loop. A bad
key (401) or rate limit (429) is logged once at ERROR, then at WARNING with
growing backoff (15s → 30s → 60s → 120s max). The app keeps serving the last
known prices. If the very first poll fails, the cache starts empty for those
tickers. The SSE stream simply has nothing to send yet, and trades on them
return "price unavailable" (§13.3) until a poll succeeds.

---

## 10. Factory — `factory.py`

**File: `backend/app/market/factory.py`**

```python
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
```

```python
create_market_data_source(cache, env={})                                   # SimulatorDataSource
create_market_data_source(cache, env={"MASSIVE_API_KEY": "  "})            # SimulatorDataSource
create_market_data_source(cache, env={"MASSIVE_API_KEY": "k",
                                      "MASSIVE_POLL_INTERVAL": "5"})       # MassiveDataSource, 5s
```

---

## 11. SSE Stream — `stream.py`

### 11.1 Wire format

`GET /api/stream/prices` → `Content-Type: text/event-stream`

```
retry: 1000

id: 42
data: {"AAPL":{"ticker":"AAPL","price":190.12,"previous_price":190.1,"timestamp":1764340000.51,"change":0.02,"change_percent":0.0105,"direction":"up","session_open":190.0,"day_change":0.12,"day_change_percent":0.0632},"MSFT":{...}}

id: 43
data: {...}

: keep-alive

```

- First frame: `retry: 1000` tells `EventSource` to reconnect 1s after a drop.
- Each `data:` frame is a **full snapshot** of every tracked ticker (a JSON
  object keyed by ticker), sent only when `cache.version` changed since the
  previous frame. With the simulator that is every ~500ms. With Massive it is
  only when a poll brought new data.
- Because every frame is complete, the client **replaces** its price map on
  each frame. A ticker that disappears from the map was removed. Reconnects need
  no replay: `Last-Event-ID` is ignored, and the next frame is complete.
- `: keep-alive` comment lines (ignored by `EventSource`) are sent after 15s
  without data, so proxies and load balancers don't drop idle connections.
- Payload size: ~250 bytes per ticker → ~2.5 KB per frame for 10 tickers →
  ~5 KB/s per client. That's fine for a single user.

### 11.2 Code

The generator takes an `is_disconnected` callable instead of a `Request`, so
tests can drive it without an ASGI server.

**File: `backend/app/market/stream.py`**

```python
"""SSE streaming endpoint for live price updates."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from .cache import PriceCache

logger = logging.getLogger(__name__)

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",  # disable proxy buffering (nginx etc.)
}


def create_stream_router(
    price_cache: PriceCache,
    interval: float = 0.5,
    heartbeat: float = 15.0,
) -> APIRouter:
    """Build a fresh router exposing GET /api/stream/prices."""
    router = APIRouter(prefix="/api/stream", tags=["streaming"])

    @router.get("/prices")
    async def stream_prices(request: Request) -> StreamingResponse:
        client = request.client.host if request.client else "unknown"
        return StreamingResponse(
            generate_price_events(
                price_cache, request.is_disconnected, interval, heartbeat, client
            ),
            media_type="text/event-stream",
            headers=SSE_HEADERS,
        )

    return router


async def generate_price_events(
    price_cache: PriceCache,
    is_disconnected: Callable[[], Awaitable[bool]],
    interval: float = 0.5,
    heartbeat: float = 15.0,
    client: str = "unknown",
) -> AsyncGenerator[str, None]:
    """Yield SSE frames: a full price snapshot whenever the cache version changes."""
    logger.info("SSE client connected: %s", client)
    yield "retry: 1000\n\n"

    last_version = -1
    last_sent = time.monotonic()
    try:
        while not await is_disconnected():
            version, prices = price_cache.snapshot()
            now = time.monotonic()
            if version != last_version:
                last_version = version
                payload = json.dumps(
                    {t: u.to_dict() for t, u in prices.items()}, separators=(",", ":")
                )
                yield f"id: {version}\ndata: {payload}\n\n"
                last_sent = now
            elif now - last_sent >= heartbeat:
                yield ": keep-alive\n\n"
                last_sent = now
            await asyncio.sleep(interval)
    finally:  # runs on disconnect, cancellation (server shutdown) and errors
        logger.info("SSE client disconnected: %s", client)
```

Why poll-and-push (check the version every 500ms) rather than waking on each
write? Writes arrive as 10 separate `update()` calls per tick. Polling batches
them into one frame per tick for free, caps the frame rate at 2 Hz no matter
how many tickers there are, and needs no per-client queues.

---

## 12. FastAPI Integration

The app factory owns exactly one cache and one source. Routers are wired at
construction. The source is started and stopped in the lifespan.

**File: `backend/app/main.py`** (market-data parts only; other routers elided)

```python
"""FinAlly FastAPI application."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.market import DEFAULT_TICKERS, PriceCache, create_market_data_source, create_stream_router

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def load_tracked_tickers() -> list[str]:
    """Watchlist ∪ open positions from SQLite (owned by the DB layer).

    Placeholder until app/db exists; the DB layer seeds DEFAULT_TICKERS on first run.
    """
    try:
        from app.db import get_tracked_tickers  # watchlist ∪ positions, user_id="default"

        return get_tracked_tickers() or list(DEFAULT_TICKERS)
    except ImportError:
        return list(DEFAULT_TICKERS)


def create_app() -> FastAPI:
    price_cache = PriceCache()
    market_source = create_market_data_source(price_cache)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await market_source.start(load_tracked_tickers())
        try:
            yield
        finally:
            await market_source.stop()

    app = FastAPI(title="FinAlly", lifespan=lifespan)
    app.state.price_cache = price_cache
    app.state.market_source = market_source

    app.include_router(create_stream_router(price_cache))
    # app.include_router(portfolio_router); app.include_router(watchlist_router); ...

    @app.get("/api/health")
    async def health() -> dict:
        return {
            "status": "ok",
            "market_source": type(market_source).__name__,
            "tickers_tracked": len(market_source.get_tickers()),
            "tickers_priced": len(price_cache),
        }

    if STATIC_DIR.is_dir():  # mount last so /api/* wins
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


app = create_app()  # uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Dependencies for route handlers:

**File: `backend/app/dependencies.py`**

```python
from fastapi import Request

from app.market import MarketDataSource, PriceCache


def get_price_cache(request: Request) -> PriceCache:
    return request.app.state.price_cache


def get_market_source(request: Request) -> MarketDataSource:
    return request.app.state.market_source
```

Startup order matters: `create_market_data_source()` reads `os.environ` when
`create_app()` runs. In Docker, `--env-file .env` sets the variables before the
process starts. For local runs outside Docker, export them or load `.env` before
importing `app.main`. Run a **single** uvicorn worker. Each worker would run its
own simulator, with its own diverging prices.

---

## 13. Using Market Data from Other Backend Code

### 13.1 Watchlist routes

```python
from fastapi import APIRouter, Depends, HTTPException

from app.dependencies import get_market_source, get_price_cache
from app.market import MarketDataSource, PriceCache, normalize_ticker

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


@router.get("")
async def list_watchlist(cache: PriceCache = Depends(get_price_cache)):
    tickers = db.get_watchlist()                       # ordered by added_at
    return [
        {"ticker": t, **(u.to_dict() if (u := cache.get(t)) else {"price": None})}
        for t in tickers
    ]


@router.post("", status_code=201)
async def add_to_watchlist(
    body: AddTickerRequest,
    source: MarketDataSource = Depends(get_market_source),
    cache: PriceCache = Depends(get_price_cache),
):
    try:
        ticker = normalize_ticker(body.ticker)
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.add_watchlist(ticker)                           # INSERT OR IGNORE
    await source.add_ticker(ticker)                    # idempotent
    u = cache.get(ticker)                              # simulator: present; Massive: maybe None
    return {"ticker": ticker, **(u.to_dict() if u else {"price": None})}


@router.delete("/{ticker}", status_code=204)
async def remove_from_watchlist(ticker: str, source: MarketDataSource = Depends(get_market_source)):
    ticker = ticker.strip().upper()
    db.remove_watchlist(ticker)
    if not db.has_position(ticker):                    # keep pricing held positions
        await source.remove_ticker(ticker)
```

The LLM chat's `watchlist_changes` call the same two service functions, not the
HTTP routes.

### 13.2 Tracked-set invariant

| Event | Source call |
|---|---|
| Ticker added to watchlist | `add_ticker` |
| Ticker removed from watchlist, **no** position | `remove_ticker` |
| Ticker removed from watchlist, position held | *(keep tracking)* |
| Buy of a ticker not tracked | `add_ticker` (before pricing; §13.3) |
| Sell closes a position, ticker not on watchlist | `remove_ticker` |
| App start | `start(watchlist ∪ positions)` |

### 13.3 Trade execution price

```python
class PriceUnavailableError(Exception):
    pass


async def get_execution_price(ticker: str, cache: PriceCache, source: MarketDataSource) -> float:
    """Current market price for a fill. Raises PriceUnavailableError (→ HTTP 400)."""
    update = cache.get(ticker)
    if update is None:
        await source.add_ticker(ticker)  # simulator prices it instantly
        update = cache.get(ticker)
    if update is None:  # Massive: first price comes with the next poll
        raise PriceUnavailableError(
            f"No price available for {ticker} yet; try again in a few seconds"
        )
    return update.price
```

The chat flow catches the same error and reports it in its action results, so
the LLM can tell the user.

### 13.4 Portfolio valuation & LLM context

```python
prices = cache.get_all()  # one consistent snapshot for the whole calculation
positions_value = sum(
    p.quantity * (prices[p.ticker].price if p.ticker in prices else p.avg_cost)
    for p in positions
)  # fall back to avg_cost so a missing price never crashes valuation
total_value = cash + positions_value
```

For the LLM prompt, use `to_dict()` fields per watchlist ticker: `price`,
`day_change_percent`. The 30s `portfolio_snapshots` background task uses the
same calculation.

---

## 14. Frontend Contract

```ts
// Matches PriceUpdate.to_dict()
export interface PriceUpdate {
  ticker: string;
  price: number;
  previous_price: number;
  timestamp: number;            // Unix seconds (float)
  change: number;               // vs previous tick
  change_percent: number;
  direction: "up" | "down" | "flat";
  session_open: number | null;
  day_change: number | null;    // vs session open — show in watchlist
  day_change_percent: number | null;
}
export type PriceSnapshot = Record<string, PriceUpdate>;

const es = new EventSource("/api/stream/prices");
es.onopen = () => setStatus("connected");                       // green dot
es.onerror = () => setStatus(es.readyState === EventSource.CLOSED ? "disconnected" : "reconnecting");
es.onmessage = (e) => {
  const snapshot: PriceSnapshot = JSON.parse(e.data);
  setPrices(snapshot);                                          // replace, don't merge
  for (const u of Object.values(snapshot)) {
    if (u.direction !== "flat") flash(u.ticker, u.direction);   // ~500ms CSS fade
    appendSparkline(u.ticker, u.timestamp, u.price);            // dedupe on timestamp
  }
};
```

Notes for the frontend engineer:
- With Massive, frames arrive about every 15s. Deduplicate sparkline points on
  `timestamp` so the same price isn't plotted twice.
- Show "—" for a watchlist ticker that isn't in the snapshot yet (Massive, just added).
- `direction` is relative to the previous **tick**. Use the sign of `day_change`
  to color the daily-change column.

---

## 15. Testing

Layout (`backend/tests/market/`), run with `uv run --extra dev pytest`:

| File | Key cases |
|---|---|
| `test_models.py` | direction up/down/flat; `change_percent` with 0 previous; `day_change*` None without `session_open`; `to_dict` keys; `normalize_ticker` valid (`brk.b`→`BRK.B`) and invalid (`""`, `"$$$"`, 11 chars) |
| `test_cache.py` | first update flat; previous_price carried; `session_open` carried over; rounding; version bumps on update **and** remove (not on removing an absent ticker); `snapshot()` atomic; rejects `0`, negative, `nan`; concurrent writers from threads |
| `test_seed_prices.py` | `seed_price_for` known vs unknown; deterministic; within [50, 300) |
| `test_simulator.py` | seeded determinism; prices always positive over 10k steps; Cholesky exists for all 10 defaults; correlation table values; add/remove rebuilds; shock with `event_probability=1.0` moves 2–5%; `dt` follows `update_interval` |
| `test_simulator_source.py` | `start` seeds cache with `session_open`; double `start` raises; `add_ticker` priced immediately and idempotent; `remove_ticker` clears cache; `stop` idempotent and no writes after |
| `test_massive.py` | `parse_snapshot` with **real** `TickerSnapshot.from_dict`; ns→s; fallbacks; ticker removed mid-poll not resurrected; unchanged data doesn't bump version; failure backoff counter; missing-symbol warning |
| `test_factory.py` | env selection; blank key; poll interval parse/min/invalid |
| `test_stream.py` | first frame `retry`; data frame on version change; no duplicate frame; keep-alive; stops on disconnect; route registered once per router |

Representative tests:

```python
# test_massive.py — regression test for the v1 attribute bug
from massive.rest.models import TickerSnapshot

from app.market.cache import PriceCache
from app.market.massive_client import MassiveDataSource, parse_snapshot

RAW = {
    "ticker": "AAPL",
    "updated": 1764340000000000000,
    "day": {"o": 189.0, "c": 190.5},
    "prevDay": {"c": 189.3},
    "lastTrade": {"p": 190.55, "s": 100, "t": 1764340000123456789},
}


def test_parse_real_snapshot():
    q = parse_snapshot(TickerSnapshot.from_dict(RAW))
    assert q.ticker == "AAPL" and q.price == 190.55 and q.session_open == 189.3
    assert abs(q.timestamp - 1764340000.123456789) < 1e-6


def test_parse_premarket_falls_back_to_prev_close():
    q = parse_snapshot(TickerSnapshot.from_dict({"ticker": "AAPL", "prevDay": {"c": 189.3}}))
    assert q.price == 189.3


def test_parse_no_price_returns_none():
    assert parse_snapshot(TickerSnapshot.from_dict({"ticker": "ZZZZ"})) is None


class FakeClient:
    def __init__(self, payloads):
        self.payloads = payloads
        self.calls = []

    def get_snapshot_all(self, market_type, tickers):
        self.calls.append(list(tickers))
        return [TickerSnapshot.from_dict(p) for p in self.payloads]


async def test_poll_updates_cache_and_skips_unchanged():
    cache = PriceCache()
    src = MassiveDataSource("k", cache, poll_interval=60, client=FakeClient([RAW]))
    await src.start(["AAPL"])
    assert cache.get("AAPL").day_change_percent == round((190.55 - 189.3) / 189.3 * 100, 4)
    v = cache.version
    await src._poll_once()                 # identical data
    assert cache.version == v
    await src.stop()


async def test_removed_mid_poll_not_resurrected():
    cache = PriceCache()
    src = MassiveDataSource("k", cache, poll_interval=60, client=FakeClient([RAW]))
    src._tickers = ["AAPL"]
    src._client.get_snapshot_all = lambda **kw: (src._tickers.clear(), [TickerSnapshot.from_dict(RAW)])[1]
    await src._poll_once()
    assert "AAPL" not in cache
```

```python
# test_simulator.py
import numpy as np

from app.market.seed_prices import DEFAULT_TICKERS
from app.market.simulator import GBMSimulator


def test_seeded_runs_are_identical():
    a = GBMSimulator(DEFAULT_TICKERS, rng=np.random.default_rng(7))
    b = GBMSimulator(DEFAULT_TICKERS, rng=np.random.default_rng(7))
    assert [a.step() for _ in range(100)] == [b.step() for _ in range(100)]


def test_full_default_set_has_cholesky_and_stays_positive():
    sim = GBMSimulator(DEFAULT_TICKERS, rng=np.random.default_rng(0), event_probability=0.05)
    assert sim._cholesky is not None
    for _ in range(10_000):
        assert all(p > 0 for p in sim.step().values())


def test_shock_size():
    sim = GBMSimulator(["AAPL"], dt=1e-12, event_probability=1.0, rng=np.random.default_rng(1))
    move = abs(sim.step()["AAPL"] / 190.0 - 1)
    assert 0.0199 <= move <= 0.0501
```

```python
# test_stream.py
import json

from app.market.cache import PriceCache
from app.market.stream import create_stream_router, generate_price_events


async def test_stream_frames():
    cache = PriceCache()
    cache.update("AAPL", 190.0, session_open=190.0)
    checks = iter([False, False, True])           # connected for two loop turns

    async def is_disconnected():
        return next(checks)

    frames = [f async for f in generate_price_events(cache, is_disconnected, interval=0)]
    assert frames[0] == "retry: 1000\n\n"
    assert len(frames) == 2                       # version unchanged on 2nd turn → no dup
    data = json.loads(frames[1].split("data: ", 1)[1])
    assert data["AAPL"]["price"] == 190.0


async def test_keepalive_when_idle():
    cache = PriceCache()
    checks = iter([False, False, True])

    async def is_disconnected():
        return next(checks)

    frames = [f async for f in generate_price_events(cache, is_disconnected, interval=0, heartbeat=0)]
    assert ": keep-alive\n\n" in frames


def test_router_factory_is_independent():
    r1, r2 = create_stream_router(PriceCache()), create_stream_router(PriceCache())
    assert len(r1.routes) == len(r2.routes) == 1
```

E2E (`test/`, Playwright, simulator mode): prices visible within 2s of load;
at least one flash within 5s; adding `PYPL` shows a price immediately; removing
it drops it from the stream; killing and restarting the container makes the
status dot go yellow, then green.

---

## 16. Error Handling & Edge Cases

| Situation | Behavior |
|---|---|
| Empty watchlist at startup | Sources start with `[]`; SSE sends `{}` once; adding a ticker resumes updates |
| Invalid ticker string (`"$$$"`) | `normalize_ticker` → HTTP 400 at the route; never reaches a source |
| Valid-looking but unknown symbol | Simulator: invents a deterministic price (acceptable in sim). Massive: logged once, no price, watchlist shows "—", trades rejected |
| Trade on a ticker with no cached price | `PriceUnavailableError` → HTTP 400 / chat action error |
| Massive 401 (bad key) | ERROR log, backoff up to 120s, app keeps running (prices missing). `/api/health` shows `tickers_priced: 0` |
| Massive 429 | Backoff ×2 per consecutive failure, cap ×8; reset on success |
| Market closed / weekend | Massive returns the last trade; unchanged polls are skipped; prices freeze (correct) |
| Snapshot reset window (12–4am ET) | Zero fields treated as missing → falls back to `prev_day.close` |
| Ticker removed while poll in flight | Results for it are dropped |
| Exception inside `step()` | Logged with traceback; loop continues next tick |
| Client disconnect | `is_disconnected()` ends the generator within ≤0.5s |
| Server shutdown with open SSE | Task cancellation propagates; `finally` logs; `source.stop()` cancels the producer |
| Free-threaded Python (3.13t+) | All cache state, including `version`, is read under the lock |
| Simulator precision | Internal floats unrounded; cache rounds to cents, so tiny moves show as `flat` until they add up to a cent |

---

## 17. Configuration Reference

| Env var | Default | Effect |
|---|---|---|
| `MASSIVE_API_KEY` | *(empty)* | Non-blank → Massive poller; else simulator |
| `MASSIVE_POLL_INTERVAL` | `15` | Seconds between Massive polls (min 1). Free tier: keep ≥ 12 |

| Constant | Where | Value |
|---|---|---|
| Simulator tick | `SimulatorDataSource(update_interval=)` | 0.5s |
| Shock probability | `SimulatorDataSource(event_probability=)` | 0.001 per ticker per tick |
| Shock size | `GBMSimulator.step` | ±2–5% |
| SSE check interval | `create_stream_router(interval=)` | 0.5s |
| SSE keep-alive | `create_stream_router(heartbeat=)` | 15s |
| SSE client retry | first frame | 1000ms |
| Massive HTTP | `RESTClient(retries=1, read_timeout=10)` | — |
| Max backoff | `MAX_BACKOFF_MULTIPLIER` | ×8 (120s at default interval) |

Dependencies (`backend/pyproject.toml`, already present): `fastapi`,
`uvicorn[standard]`, `numpy`, `massive`. The dev extras are `pytest`,
`pytest-asyncio` (`asyncio_mode = "auto"`), `pytest-cov` and `ruff`.

---

## 18. Implementation Checklist

**Status: all steps are done.** `backend/app/market/` matches this document, and step 11
is wired into `backend/app/main.py` with the DB, portfolio and watchlist API
(see `backend/CLAUDE.md`).

Apply these changes to the existing `backend/app/market/` package, in this order.
Each step keeps the test suite green.

1. **`massive_client.py`**: add `parse_snapshot` / `_to_seconds`, switch to
   `sip_timestamp`, add the price fallbacks. Rewrite `test_massive.py` to use real
   `TickerSnapshot.from_dict` payloads. *(Fixes the real-data bug; highest priority.)*
2. **`models.py`**: add `session_open`, `day_change*`, `normalize_ticker`;
   extend `to_dict`.
3. **`cache.py`**: `session_open` param and carry-over, price validation,
   `remove()` bumps version, locked `version`, `snapshot()`.
4. **`seed_prices.py`**: `DEFAULT_TICKERS`, `seed_price_for`.
5. **`simulator.py`**: injected RNG/`seed`, `dt` from interval, `seed_price_for`,
   Cholesky fallback, uppercase and dedupe tickers, double-start guard, `session_open` seeding.
6. **`massive_client.py`** (rest): injectable client, mid-poll removal guard,
   unchanged-skip, backoff, missing-symbol warning, double-start guard.
7. **`factory.py`**: `env` param, `MASSIVE_POLL_INTERVAL`.
8. **`stream.py`**: router inside the factory, `generate_price_events` with
   `is_disconnected`, `snapshot()`, `id:` lines, keep-alive, no swallowed
   cancellation. Add `test_stream.py`.
9. **`__init__.py`**: export `normalize_ticker`, `DEFAULT_TICKERS`.
10. Update `backend/CLAUDE.md` and `planning/MARKET_DATA_SUMMARY.md` with the
    new fields (`session_open`, `day_change*`) and the env var.
11. Wire into `app/main.py` as in §12 when the API layer is built.
