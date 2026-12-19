# Market Data Backend — Detailed Design (v2)

**Scope:** everything under `backend/app/market/`: the unified market data API, the GBM simulator, the Massive (Polygon.io) REST client, the SSE stream, and how the rest of the FastAPI backend plugs into them.

**Status of the code this describes:** the subsystem is built and its 73 tests pass (`uv run --extra dev pytest`). This document replaces `planning/archive/MARKET_DATA_DESIGN.md`. It is the reference for the code as it stands, plus a small set of changes (marked **[CHANGE]**) found while checking that code against the real `massive` SDK (v2.2.0) and against PLAN.md. Section 12 has the ordered implementation checklist.

Labels used below:

| Label | Meaning |
|---|---|
| **[BUILT]** | Exists in the repo today; the snippet matches the code. |
| **[CHANGE]** | Edit to an existing module: a bug fix or a gap against PLAN.md. |
| **[NEW]** | New module or function that the rest of the backend needs. |

---

## Table of Contents

1. [Requirements](#1-requirements)
2. [Architecture](#2-architecture)
3. [File Layout](#3-file-layout)
4. [The Unified API](#4-the-unified-api)
5. [Simulator](#5-simulator)
6. [Massive API Client](#6-massive-api-client)
7. [SSE Streaming](#7-sse-streaming)
8. [Integrating with the FastAPI App](#8-integrating-with-the-fastapi-app)
9. [Testing](#9-testing)
10. [Edge Cases & Failure Modes](#10-edge-cases--failure-modes)
11. [Configuration](#11-configuration)
12. [Implementation Checklist](#12-implementation-checklist)

---

## 1. Requirements

From PLAN.md §5, §6, §8, §10:

| # | Requirement | Where it is met |
|---|---|---|
| R1 | Two implementations behind one interface; downstream code is agnostic to the source | `MarketDataSource` ABC (§4.3) |
| R2 | `MASSIVE_API_KEY` set and non-empty → Massive; otherwise → simulator | `create_market_data_source()` (§4.5) |
| R3 | Simulator: GBM, ~500 ms ticks, correlated moves, random 2–5% events, realistic seed prices, in-process | `GBMSimulator` + `SimulatorDataSource` (§5) |
| R4 | Massive: REST polling of all watched tickers in one call; 15 s on free tier, 2–15 s on paid tiers | `MassiveDataSource` (§6) |
| R5 | Shared in-memory cache with latest price, previous price, and timestamp per ticker | `PriceCache` (§4.2) |
| R6 | `GET /api/stream/prices`: SSE pushes about every 500 ms with ticker, price, previous price, timestamp, direction | `create_stream_router()` (§7) |
| R7 | Watchlist shows **daily change %** | `reference_price` **[CHANGE]** (§4.1) |
| R8 | Tickers added or removed at runtime (manually or by the LLM) | `add_ticker` / `remove_ticker`, `MarketDataService.sync` **[NEW]** (§4.6) |
| R9 | Trades fill instantly at the current price; portfolio is valued live | `MarketDataService.require_price()` **[NEW]** (§8.4) |

---

## 2. Architecture

```
                    ┌──────────────────────────────────────────────┐
                    │        MarketDataSource (ABC)                │
                    │  start · stop · add_ticker · remove_ticker   │
                    │  get_tickers                                 │
                    └──────────────┬───────────────────────────────┘
                     implements    │    implements
              ┌────────────────────┴─────────────────────┐
              ▼                                          ▼
   SimulatorDataSource                          MassiveDataSource
   asyncio task, every 0.5 s                    asyncio task, every 15 s
   GBMSimulator.step()                          to_thread(get_snapshot_all)
              │                                          │
              └──────────────► PriceCache ◄──────────────┘
                     (thread-safe; one writer at a time;
                      version counter bumps on every write)
                                   │ read-only
         ┌─────────────────────────┼──────────────────────────┐
         ▼                         ▼                          ▼
  SSE /api/stream/prices   Trade execution            Portfolio valuation,
  (polls cache.version     (require_price)            snapshots, watchlist GET,
   every 0.5 s)                                       LLM context
         ▲
         │ owned and driven by
  MarketDataService [NEW]: the facade route handlers use.
  Holds cache + source and keeps the tracked set equal to
  watchlist ∪ open positions.
```

### Design rules

1. **Producers write, consumers read.** No route ever calls the simulator or Massive directly for a price. Everything reads `PriceCache`. Swapping sources changes nothing downstream.
2. **One writer at a time.** Exactly one `MarketDataSource` is alive per process.
3. **Everything runs on one event loop.** The simulator loop, the Massive loop (except the blocking HTTP call, which runs in a worker thread through `asyncio.to_thread`), the SSE generators, and the route handlers all share uvicorn's loop. The cache's `threading.Lock` guards against the worker thread and keeps the cache safe if it is ever written from elsewhere.
4. **Source failures never crash the app.** Both loops catch every exception, log it, and try again on the next tick. The cache keeps serving the last known prices.
5. **The market package knows nothing about the database.** It takes ticker lists in. Working out *which* tickers to track (watchlist ∪ positions) is the job of the code that calls it (§8).

---

## 3. File Layout

```
backend/app/market/
├── __init__.py        [BUILT]  public exports
├── models.py          [BUILT→CHANGE]  PriceUpdate (+ reference_price, day change)
├── cache.py           [BUILT→CHANGE]  PriceCache (+ reference_price)
├── interface.py       [BUILT]  MarketDataSource ABC
├── tickers.py         [NEW]    normalize_ticker() / InvalidTicker
├── seed_prices.py     [BUILT]  seed prices, GBM params, correlation groups
├── simulator.py       [BUILT→CHANGE]  GBMSimulator + SimulatorDataSource (+ reference price)
├── massive_client.py  [BUILT→CHANGE]  MassiveDataSource (timestamp bug, fallbacks, backoff, race)
├── factory.py         [BUILT→CHANGE]  create_market_data_source (+ MASSIVE_POLL_INTERVAL)
├── service.py         [NEW]    MarketDataService facade
└── stream.py          [BUILT→CHANGE]  SSE router (router per call, heartbeat)

backend/tests/market/
├── test_models.py, test_cache.py, test_simulator.py,
├── test_simulator_source.py, test_factory.py, test_massive.py   [BUILT]
├── test_massive_real_models.py   [NEW]  parses real massive SDK objects
├── test_service.py               [NEW]
└── test_stream.py                [NEW]
```

---

## 4. The Unified API

Downstream code imports only from the package root:

```python
from app.market import (
    PriceUpdate, PriceCache, MarketDataSource,
    MarketDataService, PriceUnavailable,          # [NEW]
    normalize_ticker, InvalidTicker,              # [NEW]
    create_market_data_source, create_stream_router,
)
```

### 4.1 `PriceUpdate`: the one data shape (`models.py`)

**[BUILT]** An immutable frozen, slotted dataclass. Every source produces it (through the cache) and every consumer reads it.

**[CHANGE]** PLAN.md §10 asks the watchlist for a *daily change %*. The current `change` / `change_percent` are tick-to-tick (versus the previous update), which is right for the green/red flash but not for "today". The change adds one optional field, `reference_price`, meaning "the price this session's change is measured from":

* Massive: `prev_day.close`, the same base Polygon uses for `todaysChangePerc`.
* Simulator: the price when the ticker was first tracked, so "change since launch".

```python
# backend/app/market/models.py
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
    reference_price: float | None = None  # [CHANGE] session baseline (prev close / sim start)

    # --- tick-to-tick (drives the flash animation) ---
    @property
    def change(self) -> float:
        return round(self.price - self.previous_price, 4)

    @property
    def change_percent(self) -> float:
        if self.previous_price == 0:
            return 0.0
        return round((self.price - self.previous_price) / self.previous_price * 100, 4)

    @property
    def direction(self) -> str:
        if self.price > self.previous_price:
            return "up"
        if self.price < self.previous_price:
            return "down"
        return "flat"

    # --- session (drives "daily change %") [CHANGE] ---
    @property
    def day_change(self) -> float | None:
        if not self.reference_price:
            return None
        return round(self.price - self.reference_price, 4)

    @property
    def day_change_percent(self) -> float | None:
        if not self.reference_price:
            return None
        return round((self.price - self.reference_price) / self.reference_price * 100, 4)

    def to_dict(self) -> dict:
        return {
            "ticker": self.ticker,
            "price": self.price,
            "previous_price": self.previous_price,
            "timestamp": self.timestamp,
            "change": self.change,
            "change_percent": self.change_percent,
            "direction": self.direction,
            "reference_price": self.reference_price,      # [CHANGE]
            "day_change": self.day_change,                # [CHANGE]
            "day_change_percent": self.day_change_percent,  # [CHANGE]
        }
```

The new field has a default, so every existing constructor call and test still works. The SSE payload only gains keys; it loses none.

Example:

```python
>>> u = PriceUpdate("AAPL", price=191.20, previous_price=191.05,
...                 timestamp=1766150000.0, reference_price=190.00)
>>> u.direction, u.change, u.change_percent
('up', 0.15, 0.0785)
>>> u.day_change, u.day_change_percent
(1.2, 0.6316)
```

### 4.2 `PriceCache`: single point of truth (`cache.py`)

**[BUILT]** A dict `ticker → PriceUpdate` behind a `threading.Lock`, plus a version counter that goes up on every write. The SSE loop compares versions, so it only serializes when something changed.

Behaviour that downstream code relies on:

| Call | Behaviour |
|---|---|
| `update(t, p, ts=None)` | `previous_price` = the last stored price, or `p` itself on the first write (so `direction="flat"`). Prices are rounded to 2 dp. `ts` defaults to `time.time()`. Version +1. Returns the new `PriceUpdate`. |
| `get(t)` / `get_price(t)` | `PriceUpdate` / `float`, or `None` if unknown |
| `get_all()` | shallow-copy dict, safe to iterate without the lock |
| `remove(t)` | drops the ticker; no-op if absent |
| `version` | monotonically increasing `int` |
| `len(cache)`, `t in cache` | size and membership |

**[CHANGE]** `update()` gains `reference_price`. When it is omitted, the stored baseline is kept, so the simulator sets it once and never has to send it again:

```python
# backend/app/market/cache.py  (update() only; rest unchanged)
def update(
    self,
    ticker: str,
    price: float,
    timestamp: float | None = None,
    reference_price: float | None = None,
) -> PriceUpdate:
    with self._lock:
        ts = timestamp or time.time()
        prev = self._prices.get(ticker)
        previous_price = prev.price if prev else price
        if reference_price is None and prev is not None:
            reference_price = prev.reference_price  # keep the session baseline

        update = PriceUpdate(
            ticker=ticker,
            price=round(price, 2),
            previous_price=round(previous_price, 2),
            timestamp=ts,
            reference_price=round(reference_price, 2) if reference_price else None,
        )
        self._prices[ticker] = update
        self._version += 1
        return update
```

Example:

```python
cache = PriceCache()
cache.update("AAPL", 190.00, reference_price=190.00)  # first write: flat, baseline 190
u = cache.update("AAPL", 190.37)                      # baseline carried forward
assert (u.previous_price, u.direction, u.day_change) == (190.00, "up", 0.37)
v = cache.version                                     # e.g. 2
cache.remove("AAPL")
assert cache.get("AAPL") is None
```

### 4.3 `MarketDataSource`: the contract (`interface.py`)

**[BUILT]** No change.

```python
class MarketDataSource(ABC):
    @abstractmethod
    async def start(self, tickers: list[str]) -> None: ...
    """Seed the cache if possible, then start the background task. Call once."""

    @abstractmethod
    async def stop(self) -> None: ...
    """Cancel the task. Idempotent. The cache is never written afterwards."""

    @abstractmethod
    async def add_ticker(self, ticker: str) -> None: ...
    """No-op if present. Included from the next cycle (the simulator seeds it at once)."""

    @abstractmethod
    async def remove_ticker(self, ticker: str) -> None: ...
    """No-op if absent. Also removes the ticker from the PriceCache."""

    @abstractmethod
    def get_tickers(self) -> list[str]: ...
```

Contract details every implementation must meet (enforced by tests in §9):

* `start()` must not raise because of a network failure. Massive logs the error and the cache stays empty until the next good poll.
* After `remove_ticker(t)` returns, `t` must **never** reappear in the cache unless it is added again. The Massive client breaks this today; see §6.5.
* Tickers are passed in already normalized (§4.4). Sources may normalize again, but must not depend on it.

### 4.4 Ticker normalization **[NEW]** (`tickers.py`)

Today the Massive source upper-cases tickers and the simulator does not, so `"aapl"` and `"AAPL"` would be two simulated tickers. Normalize once at the edge: watchlist routes, trade routes, and LLM actions.

```python
# backend/app/market/tickers.py
"""Ticker symbol normalization and validation."""

from __future__ import annotations

import re

# US equities: 1-5 letters, optionally a class suffix (BRK.B, BF-B). Max 10 chars total.
_TICKER_RE = re.compile(r"^[A-Z]{1,5}([.\-][A-Z]{1,2})?$")


class InvalidTicker(ValueError):
    """Raised when a string is not a plausible ticker symbol."""


def normalize_ticker(raw: str) -> str:
    """Upper-case, strip, and validate a ticker. Raises InvalidTicker."""
    ticker = (raw or "").strip().upper()
    if not _TICKER_RE.fullmatch(ticker):
        raise InvalidTicker(f"Invalid ticker symbol: {raw!r}")
    return ticker
```

```python
>>> normalize_ticker(" aapl ")
'AAPL'
>>> normalize_ticker("brk.b")
'BRK.B'
>>> normalize_ticker("DROP TABLE")
InvalidTicker: Invalid ticker symbol: 'DROP TABLE'
```

This checks the *format* only. Whether the symbol actually trades is a source concern: the simulator accepts any symbol, and Massive simply returns no snapshot for an unknown one (§10).

### 4.5 Factory (`factory.py`)

**[BUILT]** Picks the source from `MASSIVE_API_KEY`. **[CHANGE]** Reads an optional `MASSIVE_POLL_INTERVAL` so paid-tier users can poll faster without a code change. The value is clamped to a safe floor.

```python
# backend/app/market/factory.py
"""Factory for creating market data sources."""

from __future__ import annotations

import logging
import os

from .cache import PriceCache
from .interface import MarketDataSource
from .massive_client import MassiveDataSource
from .simulator import SimulatorDataSource

logger = logging.getLogger(__name__)

DEFAULT_MASSIVE_POLL_INTERVAL = 15.0  # free tier: 5 req/min -> 4 req/min, leaves headroom
MIN_MASSIVE_POLL_INTERVAL = 2.0


def _poll_interval_from_env() -> float:
    raw = os.environ.get("MASSIVE_POLL_INTERVAL", "").strip()
    if not raw:
        return DEFAULT_MASSIVE_POLL_INTERVAL
    try:
        return max(MIN_MASSIVE_POLL_INTERVAL, float(raw))
    except ValueError:
        logger.warning("Ignoring invalid MASSIVE_POLL_INTERVAL=%r", raw)
        return DEFAULT_MASSIVE_POLL_INTERVAL


def create_market_data_source(price_cache: PriceCache) -> MarketDataSource:
    """MASSIVE_API_KEY set and non-empty -> Massive; otherwise -> simulator.

    Returns an unstarted source. Caller must await source.start(tickers).
    """
    api_key = os.environ.get("MASSIVE_API_KEY", "").strip()
    if api_key:
        interval = _poll_interval_from_env()
        logger.info("Market data source: Massive API (poll every %.1fs)", interval)
        return MassiveDataSource(api_key=api_key, price_cache=price_cache, poll_interval=interval)

    logger.info("Market data source: GBM simulator")
    return SimulatorDataSource(price_cache=price_cache)
```

| Env | Result |
|---|---|
| `MASSIVE_API_KEY` unset / `""` / `"   "` | `SimulatorDataSource` |
| `MASSIVE_API_KEY=abc` | `MassiveDataSource(poll_interval=15.0)` |
| `MASSIVE_API_KEY=abc MASSIVE_POLL_INTERVAL=3` | `MassiveDataSource(poll_interval=3.0)` |
| `MASSIVE_API_KEY=abc MASSIVE_POLL_INTERVAL=0.5` | clamped to `2.0` |

### 4.6 `MarketDataService`: the facade route handlers use **[NEW]** (`service.py`)

The source and cache are low-level. Route handlers need three more things:

1. **Track the right set.** Prices are needed for the watchlist **and** for every open position. Otherwise, removing a held ticker from the watchlist would make the portfolio unpriceable. The tracked set is always `watchlist ∪ positions`.
2. **A price or a clear error** for trade execution.
3. **One object** to put on `app.state`.

```python
# backend/app/market/service.py
"""Facade that owns the price cache and the active market data source."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable

from .cache import PriceCache
from .interface import MarketDataSource
from .models import PriceUpdate
from .tickers import normalize_ticker

logger = logging.getLogger(__name__)


class PriceUnavailable(LookupError):
    """No price is cached for the ticker yet (unknown symbol, or first poll pending)."""


class MarketDataService:
    """Single entry point for the rest of the backend.

    The tracked ticker set is kept equal to whatever the caller passes to
    sync(): in FinAlly that is watchlist ∪ open positions.
    """

    def __init__(self, cache: PriceCache, source: MarketDataSource) -> None:
        self.cache = cache
        self.source = source
        self._lock = asyncio.Lock()  # serializes add/remove against each other
        self._started = False

    @property
    def source_name(self) -> str:
        return type(self.source).__name__  # "SimulatorDataSource" | "MassiveDataSource"

    # --- lifecycle ---------------------------------------------------------

    async def start(self, tickers: Iterable[str]) -> None:
        initial = sorted({normalize_ticker(t) for t in tickers})
        await self.source.start(initial)
        self._started = True
        logger.info("Market data started (%s): %s", self.source_name, initial)

    async def stop(self) -> None:
        if self._started:
            await self.source.stop()
            self._started = False

    # --- tracked set -------------------------------------------------------

    async def sync(self, desired: Iterable[str]) -> tuple[set[str], set[str]]:
        """Make the tracked set equal `desired`. Returns (added, removed)."""
        want = {normalize_ticker(t) for t in desired}
        async with self._lock:
            have = set(self.source.get_tickers())
            added, removed = want - have, have - want
            for t in sorted(added):
                await self.source.add_ticker(t)
            for t in sorted(removed):
                await self.source.remove_ticker(t)
        if added or removed:
            logger.info("Market data sync: +%s -%s", sorted(added), sorted(removed))
        return added, removed

    async def track(self, ticker: str) -> None:
        async with self._lock:
            await self.source.add_ticker(normalize_ticker(ticker))

    async def untrack(self, ticker: str) -> None:
        async with self._lock:
            await self.source.remove_ticker(normalize_ticker(ticker))

    def tracked(self) -> list[str]:
        return self.source.get_tickers()

    # --- reads -------------------------------------------------------------

    def get(self, ticker: str) -> PriceUpdate | None:
        return self.cache.get(ticker.upper())

    def get_price(self, ticker: str) -> float | None:
        return self.cache.get_price(ticker.upper())

    def require_price(self, ticker: str) -> float:
        """Current price, or raise PriceUnavailable. Use for trade fills."""
        price = self.cache.get_price(ticker.upper())
        if price is None:
            raise PriceUnavailable(ticker.upper())
        return price

    def snapshot(self) -> dict[str, PriceUpdate]:
        return self.cache.get_all()
```

Typical use:

```python
cache = PriceCache()
market = MarketDataService(cache, create_market_data_source(cache))

await market.start(["AAPL", "GOOGL", "MSFT"])
await market.sync({"AAPL", "MSFT", "PYPL"})   # -> ({'PYPL'}, {'GOOGL'})
market.require_price("AAPL")                  # 190.12
market.require_price("ZZZZ")                  # raises PriceUnavailable
await market.stop()
```

---

## 5. Simulator

### 5.1 The math

Each ticker follows geometric Brownian motion, discretized exactly (log-normal step, so prices can never go negative):

```
S(t+Δt) = S(t) · exp( (μ − σ²/2)·Δt + σ·√Δt·Z )
```

| Symbol | Meaning | Value |
|---|---|---|
| μ | annualized drift | 0.03–0.08 per ticker |
| σ | annualized volatility | 0.17 (V) … 0.50 (TSLA) |
| Δt | tick length as a fraction of a trading year | 0.5 s / (252 · 6.5 · 3600 s) = **8.48 × 10⁻⁸** |
| Z | standard normal, **correlated** across tickers | from Cholesky (§5.3) |

What this produces (AAPL, σ = 0.22, $190): one-tick σ ≈ **$0.012**, one-hour σ ≈ **0.54%**. Moves are sub-cent to a few cents per tick and visibly trend over minutes, which is what a live terminal should look like. The simulated clock runs in real time; it is not accelerated.

### 5.2 Seed prices and parameters (`seed_prices.py`) **[BUILT]**

| Ticker | Seed | σ | μ | Group |
|---|---|---|---|---|
| AAPL | 190 | 0.22 | 0.05 | tech |
| GOOGL | 175 | 0.25 | 0.05 | tech |
| MSFT | 420 | 0.20 | 0.05 | tech |
| AMZN | 185 | 0.28 | 0.05 | tech |
| TSLA | 250 | 0.50 | 0.03 | independent |
| NVDA | 800 | 0.40 | 0.08 | tech |
| META | 500 | 0.30 | 0.05 | tech |
| JPM | 195 | 0.18 | 0.04 | finance |
| V | 280 | 0.17 | 0.04 | finance |
| NFLX | 600 | 0.35 | 0.05 | tech |
| *any other* | U(50, 300) | 0.25 | 0.05 | cross |

To add a well-known ticker with a realistic seed, add one line to `SEED_PRICES` and `TICKER_PARAMS` (and to a `CORRELATION_GROUPS` set if it belongs to one). Nothing else changes.

### 5.3 Correlation

The pairwise correlation ρ(i, j) comes from sector membership:

| Pair | ρ |
|---|---|
| tech × tech | 0.6 |
| finance × finance | 0.5 |
| TSLA × anything | 0.3 |
| everything else (cross-sector, unknown tickers) | 0.3 |

Build the n×n matrix C (ones on the diagonal), factor it once as C = L·Lᵀ, and on every tick draw z ~ N(0, I) and use `L @ z`. Its covariance is exactly C. The factor is rebuilt (O(n³), trivial for n < 50) only when a ticker is added or removed. This structure is positive-definite for the default 10 tickers plus 40 arbitrary extras (checked); keep any new group's ρ ≥ the cross-group ρ so that stays true.

```python
# GBMSimulator._rebuild_cholesky  [BUILT]
corr = np.eye(n)
for i in range(n):
    for j in range(i + 1, n):
        rho = self._pairwise_correlation(self._tickers[i], self._tickers[j])
        corr[i, j] = corr[j, i] = rho
self._cholesky = np.linalg.cholesky(corr)   # None when n <= 1
```

### 5.4 Random events

After the GBM step, each ticker gets a shock with probability `p = 0.001` per tick: price ×= 1 ± U(0.02, 0.05). With 10 tickers at 2 ticks/s that is about **one event every 50 s** somewhere on the board, enough for drama without wrecking the random walk.

### 5.5 `GBMSimulator.step()`: the hot path **[BUILT]**

```python
def step(self) -> dict[str, float]:
    n = len(self._tickers)
    if n == 0:
        return {}
    z = np.random.standard_normal(n)
    if self._cholesky is not None:
        z = self._cholesky @ z

    result: dict[str, float] = {}
    for i, ticker in enumerate(self._tickers):
        mu, sigma = self._params[ticker]["mu"], self._params[ticker]["sigma"]
        drift = (mu - 0.5 * sigma**2) * self._dt
        diffusion = sigma * math.sqrt(self._dt) * z[i]
        self._prices[ticker] *= math.exp(drift + diffusion)

        if random.random() < self._event_prob:            # ~0.1% per tick
            shock = random.uniform(0.02, 0.05) * random.choice([-1, 1])
            self._prices[ticker] *= 1 + shock

        result[ticker] = round(self._prices[ticker], 2)
    return result
```

Internal prices stay at full float precision. Only the returned or cached value is rounded, so rounding error never compounds.

### 5.6 `SimulatorDataSource`: the async wrapper

**[BUILT]** Creates the simulator in `start()`, seeds the cache so the first SSE frame isn't empty, then loops `step()` → `cache.update()` → `sleep(0.5)`. Exceptions inside a step are logged and the loop continues.

**[CHANGE]** Pass the seed as `reference_price` the first time a ticker enters the cache. That gives "change since launch" for the daily-change column.

```python
# backend/app/market/simulator.py  (SimulatorDataSource, changed methods)
async def start(self, tickers: list[str]) -> None:
    self._sim = GBMSimulator(tickers=tickers, event_probability=self._event_prob)
    for ticker in tickers:
        self._seed_cache(ticker)
    self._task = asyncio.create_task(self._run_loop(), name="simulator-loop")
    logger.info("Simulator started with %d tickers", len(tickers))

async def add_ticker(self, ticker: str) -> None:
    if self._sim:
        self._sim.add_ticker(ticker)
        self._seed_cache(ticker)  # price is visible immediately, no wait for a tick
        logger.info("Simulator: added ticker %s", ticker)

def _seed_cache(self, ticker: str) -> None:
    price = self._sim.get_price(ticker) if self._sim else None
    if price is not None:
        self._cache.update(ticker=ticker, price=price, reference_price=price)

async def _run_loop(self) -> None:          # unchanged
    while True:
        try:
            if self._sim:
                for ticker, price in self._sim.step().items():
                    self._cache.update(ticker=ticker, price=price)
        except Exception:
            logger.exception("Simulator step failed")
        await asyncio.sleep(self._interval)
```

There is no `await` between the cache writes in one step, so an SSE reader always sees a complete tick, never half of one.

### 5.7 Example: the simulator on its own

```python
import asyncio
from app.market import PriceCache
from app.market.simulator import SimulatorDataSource

async def main():
    cache = PriceCache()
    sim = SimulatorDataSource(cache, update_interval=0.5)
    await sim.start(["AAPL", "TSLA", "JPM"])
    await sim.add_ticker("PYPL")                  # random seed in [50, 300]
    for _ in range(4):
        await asyncio.sleep(0.5)
        print({t: (u.price, u.direction) for t, u in cache.get_all().items()})
    await sim.stop()

asyncio.run(main())
# {'AAPL': (190.01, 'up'), 'TSLA': (249.93, 'down'), 'JPM': (195.0, 'flat'), 'PYPL': (131.62, 'up')}
```

The Rich dashboard `uv run market_data_demo.py` shows the same thing live.

---

## 6. Massive API Client

### 6.1 Endpoint

One request per poll covers every tracked ticker:

```
GET https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,MSFT,...
Authorization: Bearer $MASSIVE_API_KEY
```

The `massive` SDK (`RESTClient.get_snapshot_all`) wraps it and returns `list[TickerSnapshot]`. The client is **synchronous** (urllib3), so it always runs through `asyncio.to_thread`. It retries 5xx responses itself; 4xx responses raise `massive.exceptions.BadResponse`, and a missing key raises `AuthError`.

### 6.2 Response fields: verified against massive 2.2.0

```json
{
  "ticker": "AAPL",
  "todaysChange": 1.23, "todaysChangePerc": 0.65,
  "updated": 1766150000123456789,
  "day":     { "o": 189.1, "h": 191.4, "l": 188.7, "c": 190.9, "v": 51234567, "vw": 190.2 },
  "prevDay": { "o": 188.0, "h": 190.0, "l": 187.5, "c": 189.67, "v": 48000000 },
  "min":     { "o": 190.8, "h": 191.0, "l": 190.7, "c": 190.95, "t": 1766150000000 },
  "lastTrade": { "p": 190.92, "s": 100, "x": 4, "t": 1766150000123456789 },
  "lastQuote": { "p": 190.91, "P": 190.93, "s": 3, "S": 2, "t": 1766150000120000000 }
}
```

How the SDK maps these: `TickerSnapshot.ticker`, `.last_trade: LastTrade | None`, `.min: MinuteSnapshot | None`, `.day: Agg | None`, `.prev_day: Agg | None`, `.updated`, `.todays_change_percent`.

> **Bug in the current code (high severity).** `massive_client.py` reads `snap.last_trade.timestamp`. The SDK's `LastTrade` has **no `timestamp` attribute**; the trade time is `last_trade.sip_timestamp`, and it is in **nanoseconds**, not milliseconds. With real SDK objects, every snapshot raises `AttributeError`, is caught, and is skipped with a warning, so **in Massive mode the cache is never filled**. The existing tests don't catch it because they build snapshots with `MagicMock`, which invents any attribute it is asked for. Reproduce with:
>
> ```python
> from massive.rest.models import TickerSnapshot
> s = TickerSnapshot.from_dict({"ticker": "AAPL", "lastTrade": {"p": 190.5, "t": 1766150000123456789}})
> s.last_trade.timestamp   # AttributeError: 'LastTrade' object has no attribute 'timestamp'
> s.last_trade.sip_timestamp  # 1766150000123456789 (ns)
> ```

Field choice, from most to least preferred:

| Value | Primary | Fallbacks | Notes |
|---|---|---|---|
| price | `last_trade.price` | `min.close` → `day.close` → `prev_day.close` | Some plans omit `lastTrade`; `day.close` can be `0` pre-market, so treat 0 as missing |
| timestamp | `last_trade.sip_timestamp` (ns) | `updated` (ns) → `min.timestamp` (ms) → `time.time()` | Normalize units by size (§6.3) |
| reference_price | `prev_day.close` | none (`None`) | Matches `todaysChangePerc` |

### 6.3 Parsing: a pure, separately tested function **[CHANGE]**

```python
# backend/app/market/massive_client.py  (module-level helpers)
import time
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Quote:
    ticker: str
    price: float
    timestamp: float               # Unix seconds
    reference_price: float | None  # previous close


def _to_seconds(ts: int | float | None) -> float | None:
    """Massive mixes ns (trades, `updated`) and ms (aggregates). Normalize by size."""
    if not ts:
        return None
    if ts > 1e17:   # nanoseconds
        return ts / 1e9
    if ts > 1e14:   # microseconds
        return ts / 1e6
    if ts > 1e11:   # milliseconds
        return ts / 1e3
    return float(ts)


def _positive(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and x > 0 else None


def snapshot_to_quote(snap) -> Quote | None:
    """Turn a massive TickerSnapshot into a Quote, or None if it has no usable price."""
    ticker = (getattr(snap, "ticker", None) or "").upper()
    if not ticker:
        return None

    lt, minute, day, prev = snap.last_trade, snap.min, snap.day, snap.prev_day
    price = (
        _positive(lt and lt.price)
        or _positive(minute and minute.close)
        or _positive(day and day.close)
        or _positive(prev and prev.close)
    )
    if price is None:
        return None

    ts = (
        _to_seconds(lt and lt.sip_timestamp)
        or _to_seconds(snap.updated)
        or _to_seconds(minute and minute.timestamp)
        or time.time()
    )
    return Quote(ticker, price, ts, _positive(prev and prev.close))
```

Example:

```python
snap = TickerSnapshot.from_dict({
    "ticker": "AAPL",
    "lastTrade": {"p": 190.92, "t": 1766150000123456789},
    "prevDay": {"c": 189.67},
})
snapshot_to_quote(snap)
# Quote(ticker='AAPL', price=190.92, timestamp=1766150000.1234567, reference_price=189.67)

snapshot_to_quote(TickerSnapshot.from_dict({"ticker": "AAPL", "day": {"c": 0}}))
# None  (no usable price; the ticker keeps its previous cached value)
```

### 6.4 Rate budget

| Plan | Limit | Recommended `MASSIVE_POLL_INTERVAL` | Calls/min |
|---|---|---|---|
| Free | 5 req/min | **15** (default) | 4 |
| Starter / Developer | unlimited* | 5 | 12 |
| Advanced+ | unlimited* | 2 | 30 |

\*Massive asks clients to stay under ~100 req/s. One call covers all tickers, so the budget doesn't depend on watchlist size. The SSE stream still ticks every 500 ms and resends the same prices between polls. The UI flashes only when the price actually changes.

**Why `add_ticker` doesn't trigger an immediate fetch:** on the free tier, 4 of the 5 calls per minute are already spoken for, and an extra fetch for every watchlist add (the LLM can add several in one reply) would cause 429s. The new ticker shows a price on the next poll, ≤ 15 s later. Until then the watchlist API returns `price: null` and the UI shows "—".

### 6.5 Poller **[CHANGE]**

Three changes to the built class:

1. Parse with `snapshot_to_quote` (fixes the timestamp bug, adds fallbacks and `reference_price`).
2. **Ghost-ticker race.** `_fetch_snapshots` runs in a thread, and `remove_ticker` can run on the loop while the HTTP call is in flight. When the response lands, the current code writes the removed ticker back into the cache, where it then sits stale forever. Fix: snapshot the ticker list before the call and, after it, write only tickers that are **still** tracked.
3. **Backoff.** After consecutive failures (429, network), double the wait up to 2 minutes, so a rate-limited free key recovers instead of being hammered.

```python
# backend/app/market/massive_client.py
"""Massive (Polygon.io) API client for real market data."""

from __future__ import annotations

import asyncio
import logging

from massive import RESTClient
from massive.rest.models import SnapshotMarketType

from .cache import PriceCache
from .interface import MarketDataSource

logger = logging.getLogger(__name__)

MAX_BACKOFF_SECONDS = 120.0

# Quote, _to_seconds, _positive, snapshot_to_quote as in §6.3


class MassiveDataSource(MarketDataSource):
    """Polls the Massive snapshot endpoint for all tracked tickers in one call."""

    def __init__(self, api_key: str, price_cache: PriceCache, poll_interval: float = 15.0) -> None:
        self._api_key = api_key
        self._cache = price_cache
        self._interval = poll_interval
        self._tickers: list[str] = []
        self._task: asyncio.Task | None = None
        self._client: RESTClient | None = None
        self._consecutive_failures = 0

    async def start(self, tickers: list[str]) -> None:
        self._client = RESTClient(api_key=self._api_key)
        self._tickers = [t.upper().strip() for t in tickers]
        await self._poll_once()  # fill the cache before the first SSE frame
        self._task = asyncio.create_task(self._poll_loop(), name="massive-poller")
        logger.info("Massive poller started: %d tickers, %.1fs interval",
                    len(self._tickers), self._interval)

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
        ticker = ticker.upper().strip()
        if ticker not in self._tickers:
            self._tickers.append(ticker)
            logger.info("Massive: added %s (price on next poll)", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = ticker.upper().strip()
        self._tickers = [t for t in self._tickers if t != ticker]
        self._cache.remove(ticker)
        logger.info("Massive: removed %s", ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- internals ---------------------------------------------------------

    def _next_delay(self) -> float:
        if self._consecutive_failures == 0:
            return self._interval
        return min(self._interval * 2 ** self._consecutive_failures, MAX_BACKOFF_SECONDS)

    async def _poll_loop(self) -> None:
        while True:
            await asyncio.sleep(self._next_delay())
            await self._poll_once()

    async def _poll_once(self) -> None:
        if not self._tickers or not self._client:
            return
        requested = list(self._tickers)
        try:
            snapshots = await asyncio.to_thread(self._fetch_snapshots, requested)
        except Exception as e:  # BadResponse (401/403/429), AuthError, network errors
            self._consecutive_failures += 1
            logger.error("Massive poll failed (%d in a row, next try in %.0fs): %s",
                         self._consecutive_failures, self._next_delay(), e)
            return

        self._consecutive_failures = 0
        still_tracked = set(self._tickers)  # re-read AFTER the await: fixes ghost race
        updated = 0
        for snap in snapshots:
            quote = snapshot_to_quote(snap)
            if quote is None or quote.ticker not in still_tracked:
                continue
            self._cache.update(quote.ticker, quote.price, quote.timestamp,
                               reference_price=quote.reference_price)
            updated += 1

        missing = set(requested) - {(getattr(s, "ticker", "") or "").upper() for s in snapshots}
        if missing:
            logger.debug("Massive returned no snapshot for: %s", sorted(missing))
        logger.debug("Massive poll: updated %d/%d tickers", updated, len(requested))

    def _fetch_snapshots(self, tickers: list[str]) -> list:
        """Blocking HTTP call; runs in a worker thread."""
        return self._client.get_snapshot_all(
            market_type=SnapshotMarketType.STOCKS,
            tickers=tickers,
        )
```

### 6.6 Error behaviour

| Failure | What the user sees | What the logs say |
|---|---|---|
| Bad key (401) | Prices never appear; SSE sends heartbeats only | `Massive poll failed … NOT_AUTHORIZED`, every poll, with backoff |
| Plan lacks the endpoint (403) | Same | `NOT_AUTHORIZED` / `forbidden` |
| Rate limited (429) | Prices freeze, then resume | Failure count climbs; backoff 30 → 60 → 120 s |
| Network down | Prices freeze, then resume | Connection errors; backoff |
| Unknown ticker | That ticker shows "—"; the others are fine | `no snapshot for: ['ZZZZ']` (debug) |
| Market closed | Last trade price, no movement | Nothing unusual |

A bad key is a configuration error, and the factory can't detect it without spending a call, so it isn't checked at startup. `/api/health` reports `source` and the cache size, so a 401 loop shows up as `"tickers_priced": 0` (§8.6).

### 6.7 Example: Massive on its own

```python
import asyncio, os
from app.market import PriceCache
from app.market.massive_client import MassiveDataSource

async def main():
    cache = PriceCache()
    src = MassiveDataSource(os.environ["MASSIVE_API_KEY"], cache, poll_interval=15)
    await src.start(["AAPL", "MSFT", "NVDA"])     # first poll happens here
    for t, u in cache.get_all().items():
        print(f"{t:5} {u.price:>9.2f}  day {u.day_change_percent:+.2f}%")
    await src.stop()

asyncio.run(main())
# AAPL     190.92  day +0.66%
# MSFT     421.10  day -0.12%
# NVDA     802.35  day +1.41%
```

---

## 7. SSE Streaming

### 7.1 Wire format **[BUILT]**

```
retry: 1000

data: {"AAPL":{"ticker":"AAPL","price":190.12,"previous_price":190.05,"timestamp":1766150000.5,"change":0.07,"change_percent":0.0368,"direction":"up","reference_price":190.0,"day_change":0.12,"day_change_percent":0.0632},"MSFT":{...}}

data: {...}

: keepalive

```

* One `data:` frame holds **every** tracked ticker, keyed by symbol. A client that connects mid-stream gets the full board in its first frame. The payload is small (~250 B per ticker, so ~12 KB for 50 tickers every 0.5 s).
* A frame is sent only when `cache.version` has moved since the last one. With the simulator that is every 500 ms; with Massive, roughly every poll.
* `retry: 1000` tells `EventSource` to reconnect 1 s after a drop.
* Headers: `Content-Type: text/event-stream`, `Cache-Control: no-cache`, `X-Accel-Buffering: no`.

### 7.2 Router **[CHANGE]**

Two fixes:

1. **Router per call.** `stream.py` creates `router` at module level and registers `/prices` on it each time `create_stream_router()` runs. A second call (for example a second test app) registers the route twice on a shared object. Create the router inside the factory instead.
2. **Heartbeat.** With Massive, nothing changes for 15 s, and some proxies and load balancers (App Runner, nginx) close idle streams after 30–60 s. Send an SSE comment line every 15 s of silence. `EventSource` ignores comment lines.

```python
# backend/app/market/stream.py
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

PUSH_INTERVAL = 0.5
HEARTBEAT_INTERVAL = 15.0


def create_stream_router(price_cache: PriceCache) -> APIRouter:
    router = APIRouter(prefix="/api/stream", tags=["streaming"])  # [CHANGE] fresh per call

    @router.get("/prices")
    async def stream_prices(request: Request) -> StreamingResponse:
        return StreamingResponse(
            _generate_events(price_cache, request),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return router


async def _generate_events(
    price_cache: PriceCache,
    request: Request,
    interval: float = PUSH_INTERVAL,
    heartbeat: float = HEARTBEAT_INTERVAL,
) -> AsyncGenerator[str, None]:
    yield "retry: 1000\n\n"
    last_version = -1
    last_sent = time.monotonic()
    client = request.client.host if request.client else "unknown"
    logger.info("SSE client connected: %s", client)
    try:
        while not await request.is_disconnected():
            version = price_cache.version
            if version != last_version:
                last_version = version
                prices = price_cache.get_all()
                if prices:
                    payload = json.dumps({t: u.to_dict() for t, u in prices.items()})
                    yield f"data: {payload}\n\n"
                    last_sent = time.monotonic()
            if time.monotonic() - last_sent >= heartbeat:  # [CHANGE]
                yield ": keepalive\n\n"
                last_sent = time.monotonic()
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        pass
    finally:
        logger.info("SSE client disconnected: %s", client)
```

**Why poll the version instead of pushing on every write?** It caps the frame rate at 2/s no matter how fast the source writes, keeps one `asyncio` sleep per client (no fan-out queues to manage or leak), and a slow client can never fall behind or back-pressure the producer. It only ever sees the latest state.

### 7.3 Frontend consumer (the contract for the Frontend agent)

```ts
// frontend: lib/prices.ts
export type Direction = "up" | "down" | "flat";
export interface PriceUpdate {
  ticker: string;
  price: number;
  previous_price: number;
  timestamp: number;              // Unix seconds
  change: number;
  change_percent: number;
  direction: Direction;
  reference_price: number | null;
  day_change: number | null;
  day_change_percent: number | null;
}
export type PriceFrame = Record<string, PriceUpdate>;

export function connectPrices(
  onFrame: (f: PriceFrame) => void,
  onStatus: (s: "connected" | "reconnecting" | "disconnected") => void,
): () => void {
  const es = new EventSource("/api/stream/prices");
  es.onopen = () => onStatus("connected");
  es.onmessage = (e) => onFrame(JSON.parse(e.data) as PriceFrame);
  es.onerror = () =>
    onStatus(es.readyState === EventSource.CLOSED ? "disconnected" : "reconnecting");
  return () => es.close();
}
```

Flash rule: compare each incoming `price` with the price **the client last rendered**, not with `previous_price`. With Massive, the server resends an unchanged price between polls with `direction: "flat"`, and the client should do nothing for those. Sparklines append a point only when `timestamp` changes.

### 7.4 Try it

```bash
cd backend && uv run uvicorn app.main:app --port 8000
```

```bash
curl -N http://localhost:8000/api/stream/prices
```

---

## 8. Integrating with the FastAPI App

This section is the contract for the Backend agent building `app/main.py`, the DB layer, and the routes. The DB helper names (`db.list_watchlist`, …) are placeholders for whatever that agent writes.

### 8.1 App factory and lifespan

```python
# backend/app/main.py
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import db
from app.market import (
    MarketDataService, PriceCache, create_market_data_source, create_stream_router,
)
from app.portfolio import record_snapshot  # 30 s P&L snapshots (PLAN §7)

logger = logging.getLogger(__name__)


def tracked_tickers() -> set[str]:
    """watchlist ∪ open positions: everything that needs a live price."""
    return set(db.list_watchlist()) | set(db.list_position_tickers())


def create_app() -> FastAPI:
    cache = PriceCache()
    market = MarketDataService(cache, create_market_data_source(cache))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.init()                                 # lazy create + seed (PLAN §7)
        await market.start(tracked_tickers())
        snapshots = asyncio.create_task(_snapshot_loop(market), name="portfolio-snapshots")
        try:
            yield
        finally:
            snapshots.cancel()
            await market.stop()

    app = FastAPI(title="FinAlly", lifespan=lifespan)
    app.state.market = market
    app.include_router(create_stream_router(cache))
    # app.include_router(portfolio_router); app.include_router(watchlist_router); ...
    # app.mount("/", StaticFiles(directory="static", html=True))  # last
    return app


async def _snapshot_loop(market: MarketDataService, every: float = 30.0) -> None:
    while True:
        await asyncio.sleep(every)
        try:
            record_snapshot(market)
        except Exception:
            logger.exception("Portfolio snapshot failed")


app = create_app()
```

The cache and stream router are created when the app is built, not inside `lifespan`, so routes are registered before startup. Only starting and stopping the background tasks happens in `lifespan`.

### 8.2 Dependency

```python
# backend/app/deps.py
from fastapi import Request
from app.market import MarketDataService

def get_market(request: Request) -> MarketDataService:
    return request.app.state.market
```

### 8.3 Watchlist routes

```python
# backend/app/routes/watchlist.py
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import db
from app.deps import get_market
from app.market import InvalidTicker, MarketDataService, normalize_ticker

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


class AddTicker(BaseModel):
    ticker: str


@router.get("")
def list_watchlist(market: MarketDataService = Depends(get_market)):
    out = []
    for t in db.list_watchlist():
        u = market.get(t)
        out.append({"ticker": t, **(u.to_dict() if u else {"price": None})})
    return out


@router.post("", status_code=201)
async def add(body: AddTicker, market: MarketDataService = Depends(get_market)):
    try:
        ticker = normalize_ticker(body.ticker)
    except InvalidTicker as e:
        raise HTTPException(400, str(e))
    if not db.add_watchlist(ticker):                 # False on UNIQUE conflict
        raise HTTPException(409, f"{ticker} already in watchlist")
    await market.track(ticker)                       # sim: priced now; Massive: next poll
    u = market.get(ticker)
    return {"ticker": ticker, "price": u.price if u else None}


@router.delete("/{ticker}", status_code=204)
async def remove(ticker: str, market: MarketDataService = Depends(get_market)):
    ticker = ticker.upper()
    if not db.remove_watchlist(ticker):
        raise HTTPException(404, f"{ticker} not in watchlist")
    if ticker not in db.list_position_tickers():     # keep pricing held positions
        await market.untrack(ticker)
```

The LLM chat flow (PLAN §9) applies `watchlist_changes` through **the same helpers**, never by calling the market source directly.

When several changes happen at once (an LLM reply with several trades and watchlist edits), call `await market.sync(tracked_tickers())` once at the end instead of `track` / `untrack` for each item. It is idempotent and always converges.

### 8.4 Trade execution

```python
# backend/app/routes/portfolio.py  (excerpt)
from app.market import InvalidTicker, MarketDataService, PriceUnavailable, normalize_ticker

@router.post("/trade")
async def trade(body: TradeRequest, market: MarketDataService = Depends(get_market)):
    try:
        ticker = normalize_ticker(body.ticker)
        price = market.require_price(ticker)         # fill price = latest cached price
    except InvalidTicker as e:
        raise HTTPException(400, str(e))
    except PriceUnavailable:
        raise HTTPException(409, f"No live price for {ticker} yet; add it to the watchlist and retry")

    result = db.execute_trade(ticker, body.side, body.quantity, price)  # validates cash/shares
    await market.sync(tracked_tickers())             # new position -> tracked; closed -> maybe not
    record_snapshot(market)                           # PLAN §7: snapshot right after a trade
    return result
```

Rule: **you can only trade a ticker that has a cached price.** Trading by voice through the LLM works for any ticker on the watchlist or already held. For a brand-new symbol, the LLM adds it to the watchlist first. With the simulator it is priced immediately; with Massive the LLM tells the user to retry in a few seconds.

### 8.5 Portfolio valuation

```python
def value_portfolio(market: MarketDataService) -> dict:
    cash = db.get_cash()
    positions = []
    for p in db.list_positions():                    # ticker, quantity, avg_cost
        price = market.get_price(p.ticker) or p.avg_cost   # fallback: never value at 0
        mv = price * p.quantity
        positions.append({
            "ticker": p.ticker, "quantity": p.quantity, "avg_cost": p.avg_cost,
            "current_price": price, "market_value": round(mv, 2),
            "unrealized_pnl": round((price - p.avg_cost) * p.quantity, 2),
            "pnl_percent": round((price / p.avg_cost - 1) * 100, 2) if p.avg_cost else 0.0,
        })
    total = cash + sum(x["market_value"] for x in positions)
    return {"cash": round(cash, 2), "total_value": round(total, 2), "positions": positions}
```

The LLM context (PLAN §9, step 1) is built from `value_portfolio(market)` plus `market.snapshot()` for watchlist prices.

### 8.6 Health

```python
@app.get("/api/health")
def health(market: MarketDataService = Depends(get_market)):
    return {
        "status": "ok",
        "market_source": market.source_name,
        "tickers_tracked": len(market.tracked()),
        "tickers_priced": len(market.cache),
    }
```

---

## 9. Testing

Existing: 73 tests in `backend/tests/market/` (models, cache, simulator, simulator source, factory, Massive with mocks). Add these.

### 9.1 Massive against real SDK objects **[NEW]** (catches the §6.2 bug)

```python
# backend/tests/market/test_massive_real_models.py
from unittest.mock import MagicMock

from massive.rest.models import TickerSnapshot

from app.market.cache import PriceCache
from app.market.massive_client import MassiveDataSource, _to_seconds, snapshot_to_quote

NS = 1766150000123456789


def snap(**d):
    return TickerSnapshot.from_dict({"ticker": "AAPL", **d})


def test_last_trade_price_and_ns_timestamp():
    q = snapshot_to_quote(snap(lastTrade={"p": 190.92, "t": NS}, prevDay={"c": 189.67}))
    assert q.price == 190.92
    assert abs(q.timestamp - 1766150000.123) < 1e-3
    assert q.reference_price == 189.67


def test_fallbacks_when_no_last_trade():
    assert snapshot_to_quote(snap(min={"c": 190.5, "t": 1766150000000})).price == 190.5
    assert snapshot_to_quote(snap(day={"c": 0}, prevDay={"c": 188.0})).price == 188.0
    assert snapshot_to_quote(snap(day={"c": 0})) is None


def test_to_seconds_units():
    assert _to_seconds(1766150000) == 1766150000
    assert _to_seconds(1766150000_000) == 1766150000
    assert _to_seconds(1766150000_000_000_000) == 1766150000
    assert _to_seconds(None) is None


async def test_poll_writes_cache_from_real_snapshots():
    cache = PriceCache()
    src = MassiveDataSource("key", cache, poll_interval=60)
    src._client = MagicMock()
    src._client.get_snapshot_all.return_value = [
        snap(lastTrade={"p": 190.92, "t": NS}, prevDay={"c": 189.67})
    ]
    src._tickers = ["AAPL"]
    await src._poll_once()
    u = cache.get("AAPL")
    assert u.price == 190.92 and u.reference_price == 189.67


async def test_removed_ticker_is_not_resurrected_by_inflight_poll():
    cache = PriceCache()
    src = MassiveDataSource("key", cache, poll_interval=60)
    src._client = MagicMock()
    src._tickers = ["AAPL"]

    def slow_fetch(tickers):
        src._tickers = []          # simulates remove_ticker() running mid-request
        return [snap(lastTrade={"p": 190.0, "t": NS})]

    src._fetch_snapshots = slow_fetch
    await src._poll_once()
    assert "AAPL" not in cache


async def test_backoff_grows_and_resets():
    src = MassiveDataSource("key", PriceCache(), poll_interval=15)
    src._client = MagicMock()
    src._tickers = ["AAPL"]
    src._client.get_snapshot_all.side_effect = RuntimeError("429")
    await src._poll_once(); await src._poll_once()
    assert src._next_delay() == 60
    src._client.get_snapshot_all.side_effect = None
    src._client.get_snapshot_all.return_value = []
    await src._poll_once()
    assert src._next_delay() == 15
```

The existing `test_massive.py` helper `_make_snapshot` sets `snap.last_trade.timestamp`. Update it to set `sip_timestamp` in **nanoseconds**, and give it `prev_day = None`, `min = None`, `day = None`, `updated = None`, so MagicMock's auto-attributes don't feed fake values into the fallbacks.

### 9.2 Service **[NEW]**

```python
# backend/tests/market/test_service.py
import pytest

from app.market import MarketDataService, PriceCache, PriceUnavailable
from app.market.simulator import SimulatorDataSource


@pytest.fixture
async def market():
    cache = PriceCache()
    svc = MarketDataService(cache, SimulatorDataSource(cache, update_interval=0.05))
    await svc.start(["aapl", "MSFT"])
    yield svc
    await svc.stop()


async def test_start_normalizes(market):
    assert sorted(market.tracked()) == ["AAPL", "MSFT"]


async def test_sync_adds_and_removes(market):
    added, removed = await market.sync({"AAPL", "PYPL"})
    assert added == {"PYPL"} and removed == {"MSFT"}
    assert "MSFT" not in market.cache and market.get_price("PYPL") is not None


async def test_sync_is_idempotent(market):
    await market.sync({"AAPL"})
    assert await market.sync({"AAPL"}) == (set(), set())


async def test_require_price(market):
    assert market.require_price("aapl") > 0
    with pytest.raises(PriceUnavailable):
        market.require_price("ZZZZ")
```

### 9.3 SSE generator **[NEW]**

Test the generator directly. A real streaming HTTP test against an infinite stream is slow and flaky.

```python
# backend/tests/market/test_stream.py
import json

from fastapi import FastAPI

from app.market import PriceCache
from app.market.stream import _generate_events, create_stream_router


class FakeRequest:
    client = None
    def __init__(self): self.gone = False
    async def is_disconnected(self): return self.gone


async def test_first_frames():
    cache = PriceCache()
    cache.update("AAPL", 190.0, reference_price=190.0)
    req = FakeRequest()
    gen = _generate_events(cache, req, interval=0.01, heartbeat=0.05)
    assert await anext(gen) == "retry: 1000\n\n"
    frame = await anext(gen)
    assert frame.startswith("data: ")
    data = json.loads(frame[6:])
    assert data["AAPL"]["price"] == 190.0 and data["AAPL"]["direction"] == "flat"
    assert await anext(gen) == ": keepalive\n\n"      # no change -> heartbeat
    req.gone = True
    await gen.aclose()


def test_router_factory_is_reusable():
    for _ in range(2):
        app = FastAPI()
        app.include_router(create_stream_router(PriceCache()))
        paths = [r.path for r in app.routes if r.path == "/api/stream/prices"]
        assert paths == ["/api/stream/prices"]
```

### 9.4 Interface conformance (both sources)

```python
import pytest
from app.market import MarketDataSource, PriceCache
from app.market.massive_client import MassiveDataSource
from app.market.simulator import SimulatorDataSource

@pytest.mark.parametrize("cls", [SimulatorDataSource, MassiveDataSource])
def test_implements_interface(cls):
    assert issubclass(cls, MarketDataSource)
    args = ("key", PriceCache()) if cls is MassiveDataSource else (PriceCache(),)
    src = cls(*args)
    assert src.get_tickers() == []
```

### Commands

```bash
cd backend
```

```bash
uv run --extra dev pytest tests/market -v
```

```bash
uv run --extra dev pytest --cov=app.market --cov-report=term-missing
```

```bash
uv run --extra dev ruff check app/ tests/
```

To test against the live Massive API (manual, never in CI):

```bash
MASSIVE_API_KEY=... uv run python -c "import asyncio; from app.market import *; c=PriceCache(); s=create_market_data_source(c); asyncio.run(s.start(['AAPL'])); print(c.get('AAPL'))"
```

---

## 10. Edge Cases & Failure Modes

| Case | Behaviour |
|---|---|
| Empty watchlist and no positions at startup | Source starts with `[]`; SSE sends only `retry` + heartbeats; adding a ticker starts the flow |
| First update of a ticker | `previous_price == price`, `direction="flat"`; no flash |
| Ticker removed from watchlist but still held | Stays tracked (watchlist ∪ positions); its price keeps updating for valuation |
| Ticker removed then re-added (simulator) | Restarts from the seed price, or a fresh random seed for unknown symbols. Acceptable for a demo |
| Unknown or delisted symbol (Massive) | No snapshot is returned; the ticker shows "—" and trades get 409 |
| Unknown symbol (simulator) | Accepted, random seed $50–300, σ 0.25. It's a sandbox |
| Lower-case input from UI or LLM | `normalize_ticker` upper-cases it at the edge |
| Garbage input (`"DROP TABLE"`) | `InvalidTicker` → 400 |
| Massive in-flight poll vs `remove_ticker` | Response filtered by the *current* tracked set (§6.5) |
| Massive 429 / network down | Last prices stay cached and the UI freezes; backoff up to 120 s, then recovery |
| Market closed (Massive) | Last trade price; SSE resends unchanged prices with `flat`; the client doesn't flash |
| Cache miss during trade | `PriceUnavailable` → 409 with a clear message; the LLM relays it |
| Price rounding | Cache stores 2 dp; the simulator keeps full precision internally |
| Many tickers (simulator) | Cholesky rebuild is O(n³) on add/remove only; `step()` is O(n²) for the mat-vec; fine up to hundreds |
| Server shutdown | `lifespan` exit cancels the snapshot loop, then `market.stop()` cancels the source task; SSE generators end on disconnect or cancel |
| Two uvicorn workers | Each would run its own source and cache (two simulators that disagree). **Run one worker**, which is what the Dockerfile `CMD` should do |

---

## 11. Configuration

| Variable | Default | Effect |
|---|---|---|
| `MASSIVE_API_KEY` | *(empty)* | Non-empty → Massive; empty → simulator |
| `MASSIVE_POLL_INTERVAL` **[NEW]** | `15` | Seconds between Massive polls; floor 2 |

Code-level constants (no env var, on purpose):

| Constant | Where | Value |
|---|---|---|
| Simulator tick | `SimulatorDataSource(update_interval=)` | 0.5 s |
| Event probability | `SimulatorDataSource(event_probability=)` | 0.001 per tick per ticker |
| SSE push interval | `stream.PUSH_INTERVAL` | 0.5 s |
| SSE heartbeat | `stream.HEARTBEAT_INTERVAL` | 15 s |
| Massive max backoff | `massive_client.MAX_BACKOFF_SECONDS` | 120 s |

Add `MASSIVE_POLL_INTERVAL=` to `.env.example` next to `MASSIVE_API_KEY`.

### Package exports after the changes

```python
# backend/app/market/__init__.py
from .cache import PriceCache
from .factory import create_market_data_source
from .interface import MarketDataSource
from .models import PriceUpdate
from .service import MarketDataService, PriceUnavailable
from .stream import create_stream_router
from .tickers import InvalidTicker, normalize_ticker

__all__ = [
    "PriceUpdate", "PriceCache", "MarketDataSource",
    "MarketDataService", "PriceUnavailable",
    "InvalidTicker", "normalize_ticker",
    "create_market_data_source", "create_stream_router",
]
```

---

## 12. Implementation Checklist

Ordered so each step leaves the test suite green.

1. **Fix Massive parsing (high severity).** Add `Quote`, `_to_seconds`, `_positive`, and `snapshot_to_quote` to `massive_client.py`; use them in `_poll_once`. Update `_make_snapshot` in `test_massive.py` (`sip_timestamp` in ns; explicit `None` for `min`/`day`/`prev_day`/`updated`). Add `test_massive_real_models.py` (§9.1).
2. **Fix the Massive ghost-ticker race** and add backoff (§6.5). `_fetch_snapshots` now takes the ticker list as an argument; update the tests that patch it.
3. **Add `reference_price`** to `PriceUpdate` and `PriceCache.update`, and seed it in `SimulatorDataSource._seed_cache` (§4.1, §4.2, §5.6). Extend `test_models.py` and `test_cache.py` for `day_change*` and baseline carry-forward.
4. **Fix the stream router** (fresh `APIRouter` per call) and add the heartbeat (§7.2). Add `test_stream.py`.
5. **Add `tickers.py`** (`normalize_ticker`, `InvalidTicker`).
6. **Add `service.py`** (`MarketDataService`, `PriceUnavailable`) and `test_service.py`.
7. **Factory:** read `MASSIVE_POLL_INTERVAL`; add to `test_factory.py` and `.env.example`.
8. **Update `__init__.py` exports** and `backend/CLAUDE.md` (the "Market Data API" section) so downstream agents see `MarketDataService`.
9. **Backend agent:** wire up `create_app()` / `lifespan` / `get_market` / watchlist + trade + health routes per §8.

After step 8, the market data package is final. Everything in step 9 lives outside `app/market/`.
