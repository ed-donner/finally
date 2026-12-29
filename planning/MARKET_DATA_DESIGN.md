# Market Data Backend: Detailed Design

Implementation guide for `backend/app/market/`: one interface over two price sources (a simulator and the Massive REST API), a shared price cache, and the SSE stream. It implements Section 6 of [PLAN.md](PLAN.md) and replaces [archive/MARKET_DATA_DESIGN.md](archive/MARKET_DATA_DESIGN.md).

**Status.** The simulator, cache and stream already exist in the repo and work. This document is the target state: it adds the features PLAN.md now requires and fixes Massive mode, which does not work today. Section 1 lists the differences. The code blocks for `app/market/` are complete files unless marked otherwise. They were run together as a prototype (95 tests passing, ruff clean, live SSE checked with `curl`), but have **not** been applied to `backend/`. Massive mode was tested against a local fake of the API, not with a real key.

## Contents

1. [What changes from the current code](#1-what-changes-from-the-current-code)
2. [Architecture](#2-architecture)
3. [Data model: `models.py`](#3-data-model-modelspy)
4. [Price cache: `cache.py`](#4-price-cache-cachepy)
5. [Ticker validation: `tickers.py`](#5-ticker-validation-tickerspy)
6. [Unified interface: `interface.py`](#6-unified-interface-interfacepy)
7. [Simulator: `seed_prices.py`, `simulator.py`](#7-simulator-seed_pricespy-simulatorpy)
8. [Massive client: `massive_client.py`](#8-massive-client-massive_clientpy)
9. [Factory and package exports](#9-factory-and-package-exports)
10. [SSE stream: `stream.py`](#10-sse-stream-streampy)
11. [Integration with the app](#11-integration-with-the-app)
12. [Failure behavior](#12-failure-behavior)
13. [Tests](#13-tests)
14. [Configuration](#14-configuration)
15. [Implementation order](#15-implementation-order)

---

## 1. What changes from the current code

### Bugs to fix

| # | Problem | Evidence | Fix |
|---|---|---|---|
| 1 | **Massive requests go to the wrong URL.** `massive` 2.2.0 formats the `SnapshotMarketType.STOCKS` enum straight into the path. | Request sent: `/v2/snapshot/locale/global/markets/SnapshotMarketType.STOCKS/tickers` | Pass the string `"stocks"` |
| 2 | **Every Massive ticker is skipped.** The code reads `last_trade.timestamp`; the client's `LastTrade` has no such field (it is `sip_timestamp`, in nanoseconds). | Log: `'LastTrade' object has no attribute 'timestamp'`; cache stays empty | Do not read it (see Section 8) |
| 3 | **A ticker removed during a poll comes back.** The in-flight response writes it to the cache again. | By inspection | Ignore tickers no longer tracked |
| 4 | **Rate-limited requests are repeated.** The client retries a 429 three times, so one poll can cost 4 of the 5 free calls per minute. | 4 requests counted for one call | `RESTClient(retries=0)` |
| 5 | The SSE router is a module-level object, so calling the factory twice registers the route twice. | By inspection | Create it inside the factory |

Bugs 1 and 2 went unnoticed because the tests use `MagicMock` snapshots, which accept any attribute. The new tests (Section 13) run the real client against a local HTTP server.

### Features PLAN.md requires

| Feature | Where |
|---|---|
| `open_price` and `session_change_percent` | `models.py`, `cache.py` |
| `on_tick` callback after each update batch | `interface.py`, both sources, `factory.py` |
| Send SSE events only if a price **changed** (today every write counts as a change) | `cache.py` |
| Ticker format validation, `^[A-Z]{1,5}$` | `tickers.py` (new) |
| Massive: check a ticker exists before accepting it | `massive_client.py` |

### Decision needed: Massive free tier

PLAN.md assumes the free tier can poll every 15 seconds. According to Massive's documentation as shown in search results (the site could not be opened to confirm), the snapshot endpoint is **not included in the free Basic plan**. It is 15-minute delayed on Starter and Developer and real-time on Advanced, and Starter snapshots contain no last trade.

If so, a free key gives 403 on every poll and no prices at all. This design logs the error and keeps running. The recommendation is to state in the README and `.env.example` that `MASSIVE_API_KEY` needs a paid plan and that everyone else should leave it empty. Check this with a real key before implementing.

---

## 2. Architecture

```
            MarketDataSource (ABC)
            ├── SimulatorDataSource   steps every 0.5s
            └── MassiveDataSource     polls every 15s
                 │                │
     update()    │                │  on_tick()
                 ▼                ▼
            PriceCache        SnapshotRecorder (portfolio value, every 30s)
                 │
                 ├── SSE stream   GET /api/stream/prices
                 ├── Trade execution
                 └── Portfolio valuation
```

- Sources **push** into the cache; consumers only **read** the cache. Nothing downstream knows which source is running.
- There is one background task, an asyncio task owned by the source.
- Only Massive HTTP calls run in a worker thread. The cache is written on the event loop, and its lock keeps it safe if a sync route handler (which FastAPI runs in a thread) reads it.

```
backend/app/market/
├── __init__.py         Public exports
├── models.py           PriceUpdate
├── cache.py            PriceCache
├── tickers.py          normalize_ticker, TickerError          (new)
├── interface.py        MarketDataSource
├── seed_prices.py      Simulator constants                    (unchanged)
├── simulator.py        GBMSimulator, SimulatorDataSource
├── massive_client.py   MassiveDataSource
├── factory.py          create_market_data_source
└── stream.py           create_stream_router
```

---

## 3. Data model: `models.py`

`PriceUpdate` is the only type that leaves the module. Derived values are properties, so they cannot disagree with the prices.

```python
"""Data models for market data."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


def _percent(price: float, reference: float) -> float:
    if reference == 0:
        return 0.0
    return round((price - reference) / reference * 100, 4)


@dataclass(frozen=True, slots=True)
class PriceUpdate:
    """Immutable snapshot of a single ticker's price at a point in time."""

    ticker: str
    price: float
    previous_price: float
    open_price: float  # First price recorded since the ticker started being tracked
    timestamp: float = field(default_factory=time.time)  # Unix seconds

    @property
    def change(self) -> float:
        """Absolute price change from previous update."""
        return round(self.price - self.previous_price, 4)

    @property
    def change_percent(self) -> float:
        """Percentage change from previous update."""
        return _percent(self.price, self.previous_price)

    @property
    def session_change_percent(self) -> float:
        """Percentage change from the session open price."""
        return _percent(self.price, self.open_price)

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
            "open_price": self.open_price,
            "timestamp": self.timestamp,
            "change": self.change,
            "change_percent": self.change_percent,
            "session_change_percent": self.session_change_percent,
            "direction": self.direction,
        }
```

`open_price` has no default on purpose: forgetting it should fail, not show 0%.

```python
u = PriceUpdate(ticker="AAPL", price=191.75, previous_price=191.62, open_price=190.00)
u.change                  # 0.13    vs previous update, drives the flash
u.session_change_percent  # 0.9211  vs session open, shown as "Chg %"
u.direction               # "up"
```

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
        self._version: int = 0  # Bumped when a price changes or a ticker comes or goes

    def update(self, ticker: str, price: float, timestamp: float | None = None) -> PriceUpdate:
        """Record a new price for a ticker. Returns the created PriceUpdate.

        The first update for a ticker sets its session open price and is 'flat'.
        """
        price = round(price, 2)
        with self._lock:
            prev = self._prices.get(ticker)
            update = PriceUpdate(
                ticker=ticker,
                price=price,
                previous_price=prev.price if prev else price,
                open_price=prev.open_price if prev else price,
                timestamp=time.time() if timestamp is None else timestamp,
            )
            self._prices[ticker] = update
            if prev is None or prev.price != price:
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
        """Remove a ticker. Its session open price is forgotten with it."""
        with self._lock:
            if self._prices.pop(ticker, None) is not None:
                self._version += 1

    @property
    def version(self) -> int:
        """Current version counter, used for SSE change detection."""
        with self._lock:
            return self._version

    def __len__(self) -> int:
        with self._lock:
            return len(self._prices)

    def __contains__(self, ticker: str) -> bool:
        with self._lock:
            return ticker in self._prices
```

**Session open price.** It is set by a ticker's first update and carried forward. `remove()` forgets it, so a ticker that is removed and re-added starts a new session, as PLAN.md specifies.

**Version counter.** It increases when a price changes, or a ticker appears or disappears. Writing the same price again still stores the update (its `direction` becomes `"flat"`) but does not trigger an event. This matters in Massive mode outside market hours, when polls return the same prices.

---

## 5. Ticker validation: `tickers.py`

```python
"""Ticker symbol validation."""

from __future__ import annotations

import re

_TICKER_RE = re.compile(r"[A-Z]{1,5}")


class TickerError(ValueError):
    """A ticker cannot be tracked. The message is safe to show to the user."""


def normalize_ticker(raw: str) -> str:
    """Trim and uppercase a symbol. Raises TickerError if it is not 1-5 letters."""
    ticker = raw.strip().upper()
    if not _TICKER_RE.fullmatch(ticker):
        raise TickerError(f"Invalid ticker: {raw}")
    return ticker
```

There are two levels of validation:

| Check | Where | Applies to |
|---|---|---|
| Format | `normalize_ticker()`, called by the API and chat layers | Both sources |
| Existence | `source.add_ticker()` | Massive only |

Both raise `TickerError`. Routes turn it into a 400 with `str(e)`, and the chat executor puts the same text in the action's `error` field. The sources assume normalized input and do not normalize again.

---

## 6. Unified interface: `interface.py`

```python
"""Abstract interface for market data sources."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Callable

from .cache import PriceCache

logger = logging.getLogger(__name__)

OnTick = Callable[[], None]


class MarketDataSource(ABC):
    """Contract for market data providers.

    Implementations push price updates into a shared PriceCache on their own
    schedule. Downstream code never asks the source for prices: it reads the cache.

    All methods run on the event loop. Tickers passed in must already be
    normalized with normalize_ticker().

    Lifecycle:
        source = create_market_data_source(cache, on_tick=...)
        await source.start(["AAPL", "GOOGL", ...])
        await source.add_ticker("TSLA")
        await source.remove_ticker("GOOGL")
        await source.stop()
    """

    def __init__(self, price_cache: PriceCache, on_tick: OnTick | None = None) -> None:
        self._cache = price_cache
        self._on_tick = on_tick

    @abstractmethod
    async def start(self, tickers: list[str]) -> None:
        """Fill the cache and start the background task. Call exactly once."""

    @abstractmethod
    async def stop(self) -> None:
        """Stop the background task. Safe to call more than once."""

    @abstractmethod
    async def add_ticker(self, ticker: str) -> None:
        """Start tracking a ticker. No-op if already tracked.

        Raises TickerError if the provider does not accept the ticker.
        Call only after start().
        """

    @abstractmethod
    async def remove_ticker(self, ticker: str) -> None:
        """Stop tracking a ticker and drop it from the cache. No-op if not tracked."""

    @abstractmethod
    def get_tickers(self) -> list[str]:
        """Return the currently tracked tickers."""

    def _notify_tick(self) -> None:
        """Run the on_tick callback. A failing callback must not stop the prices."""
        if self._on_tick is None:
            return
        try:
            self._on_tick()
        except Exception:
            logger.exception("on_tick callback failed")
```

| | Simulator | Massive |
|---|---|---|
| `start()` | Seeds the cache, starts the loop | One poll, then starts the loop |
| `add_ticker()` | Accepts any ticker, price available at once | One API call; rejects unknown tickers; price normally available at once |
| `remove_ticker()` | Drops it from simulation and cache | Drops it from the poll list and cache |
| `on_tick` | Every 0.5s, first call right after `start()` | Every 15s, first call after 15s |

**`on_tick` rules.** The callback is synchronous and runs on the event loop, so it must be quick; one small SQLite insert every 30 seconds is fine. It also runs after a failed Massive poll and when no tickers are tracked, so the P&L chart has no gaps. If it raises, the error is logged and prices continue.

---

## 7. Simulator: `seed_prices.py`, `simulator.py`

### Model

Prices follow geometric Brownian motion:

```
S(t+dt) = S(t) * exp((mu - sigma²/2) * dt  +  sigma * sqrt(dt) * Z)
```

- `mu` and `sigma` are annual drift and volatility, per ticker.
- `dt` is 0.5 seconds as a fraction of a trading year: `0.5 / (252 * 6.5 * 3600)`, about `8.48e-8`.
- `Z` is a standard normal draw, correlated across tickers.

Example: for AAPL (`sigma` 0.22, price $190), one step typically moves `190 * 0.22 * sqrt(8.48e-8)`, about $0.012. Some steps therefore do not change the rounded price.

**Correlation.** Independent draws are multiplied by the Cholesky factor of a correlation matrix:

| Pair | Correlation |
|---|---|
| Two tech tickers | 0.6 |
| Two finance tickers | 0.5 |
| Everything else, including TSLA and unknown tickers | 0.3 |

This matrix is always positive definite (a shared 0.3 factor plus an extra one per sector), so the factorization cannot fail whatever tickers are added.

**Events.** Each ticker has a 0.1% chance per step of a sudden 2-5% move. With 10 tickers, that is about one every 50 seconds.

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

`GBMSimulator` is pure computation with no asyncio, which keeps it easy to test. It is unchanged apart from one corrected comment. `SimulatorDataSource` adds the loop.

```python
"""GBM-based market simulator."""

from __future__ import annotations

import asyncio
import logging
import math
import random

import numpy as np

from .cache import PriceCache
from .interface import MarketDataSource, OnTick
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

        # TSLA is in no group: it behaves independently
        if t1 == "TSLA" or t2 == "TSLA":
            return TSLA_CORR

        if t1 in tech and t2 in tech:
            return INTRA_TECH_CORR
        if t1 in finance and t2 in finance:
            return INTRA_FINANCE_CORR

        return CROSS_GROUP_CORR


class SimulatorDataSource(MarketDataSource):
    """MarketDataSource backed by the GBM simulator.

    A background asyncio task calls GBMSimulator.step() every `update_interval`
    seconds and writes the results to the PriceCache.
    """

    def __init__(
        self,
        price_cache: PriceCache,
        on_tick: OnTick | None = None,
        update_interval: float = 0.5,
        event_probability: float = 0.001,
    ) -> None:
        super().__init__(price_cache, on_tick)
        self._interval = update_interval
        self._event_prob = event_probability
        self._sim: GBMSimulator | None = None
        self._task: asyncio.Task | None = None

    async def start(self, tickers: list[str]) -> None:
        self._sim = GBMSimulator(tickers=tickers, event_probability=self._event_prob)
        # Seed the cache before the first step, so open_price is the seed price
        for ticker in self._sim.get_tickers():
            self._cache.update(ticker=ticker, price=self._sim.get_price(ticker))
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
        if ticker in self._sim.get_tickers():
            return
        self._sim.add_ticker(ticker)
        # Seed the cache now, so the ticker can be traded right away
        self._cache.update(ticker=ticker, price=self._sim.get_price(ticker))
        logger.info("Simulator: added ticker %s", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        self._sim.remove_ticker(ticker)
        self._cache.remove(ticker)
        logger.info("Simulator: removed ticker %s", ticker)

    def get_tickers(self) -> list[str]:
        return self._sim.get_tickers() if self._sim else []

    async def _run_loop(self) -> None:
        """Core loop: step the simulation, write to cache, notify, sleep."""
        while True:
            try:
                for ticker, price in self._sim.step().items():
                    self._cache.update(ticker=ticker, price=price)
            except Exception:
                logger.exception("Simulator step failed")
            self._notify_tick()
            await asyncio.sleep(self._interval)
```

Seeding the cache before the first step makes `open_price` exactly the seed price.

---

## 8. Massive client: `massive_client.py`

### Endpoint

One request returns every tracked ticker:

```
GET https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,GOOGL
Authorization: Bearer <MASSIVE_API_KEY>
```

```json
{
  "status": "OK",
  "tickers": [
    {
      "ticker": "AAPL",
      "lastTrade": {"p": 191.75, "s": 100, "t": 1766491200512000000, "x": 4},
      "min": {"c": 191.70, "t": 1766491200000},
      "day": {"o": 190.0, "h": 192.0, "l": 189.0, "c": 191.70, "v": 1000},
      "prevDay": {"o": 188.0, "c": 189.70}
    }
  ]
}
```

The client maps these to `snap.last_trade.price`, `snap.min.close`, `snap.day.close` and `snap.prev_day.close`. The field names in `archive/MASSIVE_API.md` (`last_trade.timestamp`, `day.previous_close`, `day.change_percent`) do not exist in version 2.2.0.

### Implementation

```python
"""Massive (Polygon.io) API client for real market data."""

from __future__ import annotations

import asyncio
import logging

from massive import RESTClient
from massive.rest.models import TickerSnapshot

from .cache import PriceCache
from .interface import MarketDataSource, OnTick
from .tickers import TickerError

logger = logging.getLogger(__name__)


def snapshot_price(snap: TickerSnapshot) -> float | None:
    """Best available price in a snapshot, or None.

    last_trade is missing on plans without trade data, and the minute and day
    bars are empty (0) between the nightly reset and the first trade of the day.
    """
    candidates = (
        snap.last_trade.price if snap.last_trade else None,
        snap.min.close if snap.min else None,
        snap.day.close if snap.day else None,
        snap.prev_day.close if snap.prev_day else None,
    )
    return next((price for price in candidates if price), None)


class MassiveDataSource(MarketDataSource):
    """MarketDataSource backed by the Massive (Polygon.io) REST API.

    Polls GET /v2/snapshot/locale/us/markets/stocks/tickers for all tracked
    tickers in a single API call, then writes the results to the PriceCache.
    """

    def __init__(
        self,
        api_key: str,
        price_cache: PriceCache,
        on_tick: OnTick | None = None,
        poll_interval: float = 15.0,
    ) -> None:
        super().__init__(price_cache, on_tick)
        # No client-side retries: the poll loop is the retry, and retrying a 429
        # would spend the rate limit it is complaining about.
        self._client = RESTClient(api_key=api_key, retries=0)
        self._interval = poll_interval
        self._tickers: list[str] = []
        self._task: asyncio.Task | None = None

    async def start(self, tickers: list[str]) -> None:
        self._tickers = list(dict.fromkeys(tickers))
        # Poll before returning so the cache has data for the first request
        await self._poll_once()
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
        logger.info("Massive poller stopped")

    async def add_ticker(self, ticker: str) -> None:
        """Verify the ticker with one API call, then track it."""
        if ticker in self._tickers:
            return
        try:
            snapshots = await asyncio.to_thread(self._fetch_snapshots, [ticker])
        except Exception as e:
            logger.error("Massive lookup of %s failed: %s", ticker, e)
            raise TickerError(f"Could not verify {ticker} right now, try again shortly") from e
        if not snapshots:
            raise TickerError(f"Unknown ticker: {ticker}")

        if ticker not in self._tickers:  # A concurrent add may have won the race
            self._tickers.append(ticker)
        self._write_to_cache(snapshots)
        logger.info("Massive: added ticker %s", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        self._tickers = [t for t in self._tickers if t != ticker]
        self._cache.remove(ticker)
        logger.info("Massive: removed ticker %s", ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- Internal ---

    async def _poll_loop(self) -> None:
        """Poll on interval. The first poll already happened in start()."""
        while True:
            await asyncio.sleep(self._interval)
            await self._poll_once()
            self._notify_tick()

    async def _poll_once(self) -> None:
        """Fetch all tracked tickers. On failure the cache keeps its last prices."""
        if not self._tickers:
            return
        try:
            # RESTClient is synchronous: run it in a thread, with its own list
            snapshots = await asyncio.to_thread(self._fetch_snapshots, list(self._tickers))
            self._write_to_cache(snapshots)
        except Exception as e:
            # 401 bad key, 403 plan without snapshots, 429 rate limit, network errors.
            # Don't re-raise: the loop tries again on the next interval.
            logger.error("Massive poll failed: %s", e)

    def _write_to_cache(self, snapshots: list[TickerSnapshot]) -> None:
        for snap in snapshots:
            # The ticker may have been removed while the request was in flight
            if snap.ticker not in self._tickers:
                continue
            price = snapshot_price(snap)
            if price is None:
                logger.warning("Massive: no price in snapshot for %s", snap.ticker)
                continue
            self._cache.update(ticker=snap.ticker, price=price)

    def _fetch_snapshots(self, tickers: list[str]) -> list[TickerSnapshot]:
        """Synchronous call to the Massive REST API. Runs in a thread."""
        # Pass the plain string: the SnapshotMarketType enum builds a wrong URL
        return self._client.get_snapshot_all(market_type="stocks", tickers=tickers)
```

### Design notes

**Price fallback.** `snapshot_price()` uses the first non-zero value of last trade, minute close, day close and previous close. This covers plans without trade data and the period after the nightly snapshot reset (midnight ET, according to the client's documentation).

**Timestamps are the time we saw the price**, not the exchange's trade time. The frontend plots prices "since page load". Trade times would put weekend prices on Friday and delayed plans 15 minutes in the past, and could run backwards when the price comes from a different field. Chart libraries need increasing times.

**Unknown tickers.** `add_ticker()` uses the same endpoint with one ticker, because an unknown symbol gives an empty list there. The single-ticker endpoint reports it as an exception that is hard to tell from an outage. Two consequences:

- If Massive cannot be reached, the add fails with "Could not verify PYPL right now, try again shortly" instead of storing an unchecked ticker.
- Right after the nightly reset, a valid ticker with no data yet may be reported as unknown.

**Rate limit.** At 5 calls per minute, polling every 15 seconds uses 4, which leaves one ticker add per minute. Paid plans have no such limit.

**In-flight requests.** `_write_to_cache()` checks each ticker against the current list, because `remove_ticker()` can run while a poll is waiting. For the same reason, the worker thread gets its own copy of the list.

---

## 9. Factory and package exports

### `factory.py`

```python
"""Factory for creating market data sources."""

from __future__ import annotations

import logging
import os

from .cache import PriceCache
from .interface import MarketDataSource, OnTick
from .massive_client import MassiveDataSource
from .simulator import SimulatorDataSource

logger = logging.getLogger(__name__)


def create_market_data_source(
    price_cache: PriceCache, on_tick: OnTick | None = None
) -> MarketDataSource:
    """Create the appropriate market data source based on environment variables.

    - MASSIVE_API_KEY set and non-empty → MassiveDataSource (real market data)
    - Otherwise → SimulatorDataSource (GBM simulation)

    on_tick is called on the event loop after each cache update batch.

    Returns an unstarted source. Caller must await source.start(tickers).
    """
    api_key = os.environ.get("MASSIVE_API_KEY", "").strip()

    if api_key:
        logger.info("Market data source: Massive API (real data)")
        return MassiveDataSource(api_key=api_key, price_cache=price_cache, on_tick=on_tick)
    else:
        logger.info("Market data source: GBM Simulator")
        return SimulatorDataSource(price_cache=price_cache, on_tick=on_tick)
```

`load_dotenv()` must run before this function. In `main.py` it runs at import, and the factory runs later, in `lifespan`.

### `__init__.py`

```python
"""Market data subsystem for FinAlly.

Public API:
    PriceUpdate         - Immutable price snapshot dataclass
    PriceCache          - Thread-safe in-memory price store
    MarketDataSource    - Abstract interface for data providers
    create_market_data_source - Factory that selects simulator or Massive
    create_stream_router - FastAPI router factory for SSE endpoint
    normalize_ticker    - Trim, uppercase and validate a symbol
    TickerError         - Raised when a ticker is invalid or unknown
"""

from .cache import PriceCache
from .factory import create_market_data_source
from .interface import MarketDataSource
from .models import PriceUpdate
from .stream import create_stream_router
from .tickers import TickerError, normalize_ticker

__all__ = [
    "PriceUpdate",
    "PriceCache",
    "MarketDataSource",
    "create_market_data_source",
    "create_stream_router",
    "TickerError",
    "normalize_ticker",
]
```

---

## 10. SSE stream: `stream.py`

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

        Checks for changes every ~500ms. The client connects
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

    Checks the cache every `interval` seconds and sends all tracked tickers if
    any price changed since the last event. Stops when the client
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

                if prices:
                    data = {ticker: update.to_dict() for ticker, update in prices.items()}
                    payload = json.dumps(data)
                    yield f"data: {payload}\n\n"

            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        logger.info("SSE stream cancelled for: %s", client_ip)
```

### Wire format

```
retry: 1000

data: {"AAPL": {"ticker": "AAPL", "price": 191.75, "previous_price": 191.62, "open_price": 190.0, "timestamp": 1766491200.512, "change": 0.13, "change_percent": 0.0678, "session_change_percent": 0.9211, "direction": "up"}, "GOOGL": {...}}
```

A new client gets the full state in its first event, because `last_version` starts at -1.

### Notes for the frontend

```typescript
const source = new EventSource("/api/stream/prices");
source.onmessage = (event) => {
  const prices: Record<string, PriceUpdate> = JSON.parse(event.data);
  // Every event holds all tracked tickers, including ones that did not change
};
```

- **Flash only if `price` differs from the last one received.** An event caused by one ticker repeats the others with their old `direction`. Adding a ticker in Massive mode, for example, would otherwise flash the whole watchlist again.
- The stream includes held tickers that are not on the watchlist. Filter the watchlist panel with `GET /api/watchlist`.

---

## 11. Integration with the app

These files are outside `app/market/`. `db` stands for the database layer, which is not built yet, so its function names are placeholders. The example was run with a stub in its place.

### `app/main.py`

`python-dotenv` is currently installed only as a dependency of `uvicorn[standard]`. Add it explicitly:

```bash
cd backend && uv add python-dotenv
```

```python
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import db, tracking
from app.market import PriceCache, TickerError, create_market_data_source, create_stream_router
from app.snapshots import SnapshotRecorder

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

price_cache = PriceCache()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    recorder = SnapshotRecorder(price_cache)
    source = create_market_data_source(price_cache, on_tick=recorder.on_tick)
    await source.start(sorted(db.watchlist_tickers() | db.position_tickers()))
    app.state.market_source = source
    yield
    await source.stop()


app = FastAPI(title="FinAlly", lifespan=lifespan)
app.include_router(create_stream_router(price_cache))


class WatchlistAdd(BaseModel):
    ticker: str


@app.post("/api/watchlist")
async def post_watchlist(body: WatchlistAdd, request: Request):
    try:
        return await tracking.add_to_watchlist(request.app.state.market_source, body.ticker)
    except TickerError as e:
        raise HTTPException(400, str(e)) from e


# Last: a mount at "/" catches every path registered after it
app.mount("/", StaticFiles(directory="static", html=True))
```

**Order matters.** Include the routers when the module loads, before the static mount. The archived design included the SSE router inside `lifespan`, which runs after the mount, so the static files would have answered `/api/stream/prices` with a 404.

**Shutdown.** By default uvicorn waits for open connections before it stops, and an SSE connection stays open as long as the browser tab does. Set a limit in the Dockerfile so that `docker compose down` is quick:

```dockerfile
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "2"]
```

### `app/tracking.py`: which tickers are tracked

The source tracks `watchlist ∪ positions`. Manual routes and the chat executor share these functions, so both follow the same rules.

```python
"""Keeps the market data source in step with the watchlist and positions."""

from app import db
from app.market import MarketDataSource, normalize_ticker


async def add_to_watchlist(source: MarketDataSource, raw_ticker: str) -> dict:
    """Raises TickerError if the ticker is invalid or unknown."""
    ticker = normalize_ticker(raw_ticker)
    await source.add_ticker(ticker)  # First: a rejected ticker must not reach the database
    return db.add_watchlist_entry(ticker)  # Returns the existing entry if there is one


async def remove_from_watchlist(source: MarketDataSource, raw_ticker: str) -> bool:
    """Returns False if the ticker was not on the watchlist."""
    ticker = normalize_ticker(raw_ticker)
    removed = db.delete_watchlist_entry(ticker)
    await untrack_if_unused(source, ticker)
    return removed


async def untrack_if_unused(source: MarketDataSource, ticker: str) -> None:
    """Call after a watchlist removal and after a sell that closes a position."""
    if ticker not in db.watchlist_tickers() | db.position_tickers():
        await source.remove_ticker(ticker)
```

| Event | Action |
|---|---|
| App starts | `source.start(watchlist ∪ positions)` |
| Ticker added to watchlist | `add_to_watchlist()` |
| Trade in an untracked ticker | `add_to_watchlist()`, then read the price |
| Ticker removed from watchlist | `remove_from_watchlist()`; prices continue if it is held |
| Position fully sold | `untrack_if_unused()`; prices continue if it is on the watchlist |

### Reading the price for a trade

```python
ticker = normalize_ticker(raw_ticker)
if ticker not in source.get_tickers():
    await add_to_watchlist(source, ticker)

price = price_cache.get_price(ticker)
if price is None:
    raise HTTPException(400, f"No price available for {ticker} yet, try again in a few seconds")
```

Read the price once and use that value for the cash check, the trade record and the average cost. A second read may return a different price.

### `app/snapshots.py`: using `on_tick`

```python
import time

from app import db
from app.market import PriceCache


class SnapshotRecorder:
    """Records the portfolio value at most once per interval, driven by on_tick."""

    def __init__(self, price_cache: PriceCache, interval: float = 30.0) -> None:
        self._cache = price_cache
        self._interval = interval
        self._last = float("-inf")

    def on_tick(self) -> None:
        if time.monotonic() - self._last >= self._interval:
            self.record()

    def record(self) -> None:
        """Also called directly after each successful trade."""
        db.insert_snapshot(db.portfolio_value(self._cache))
        self._last = time.monotonic()
```

---

## 12. Failure behavior

| Situation | Result |
|---|---|
| Invalid format (`BRK.B`, `TOOLONG`) | 400 `Invalid ticker: BRK.B` |
| Unknown ticker, Massive | 400 `Unknown ticker: XYZQ`; nothing stored |
| Massive unreachable during an add | 400 `Could not verify PYPL right now, try again shortly` |
| Massive poll fails (401, 403, 429, 5xx, network) | Error logged, last prices kept, next poll in 15s |
| Massive down or key invalid at startup | App starts without prices; trades fail with "No price available" until a poll succeeds |
| Snapshot without a usable price | That ticker is skipped with a warning; the others update |
| Simulator step raises | Logged, loop continues |
| `on_tick` raises | Logged, loop continues |
| Empty watchlist and no positions | Loop runs, Massive makes no requests, no SSE data events |
| Browser disconnects | The generator ends at its next check (0.5s); the browser reconnects after 1s |

With an invalid key the connection dot stays green, because the SSE connection itself works. The server log is where the problem shows.

---

## 13. Tests

Run from `backend/`:

```bash
uv run --extra dev pytest -q
```

### Changes to existing test files

| File | Change |
|---|---|
| `test_models.py` | Pass `open_price` everywhere; add a `session_change_percent` test |
| `test_cache.py` | Add the four tests below |
| `test_simulator_source.py` | Add tests: `on_tick` runs every step, a failing `on_tick` does not stop the loop, `open_price` is the seed price |
| `test_simulator_source.py` | Replace `test_custom_update_interval`: it counted version bumps, which now depend on whether the price moved. Count `on_tick` calls instead |
| `test_factory.py` | Check `source._client.API_KEY` instead of `source._api_key` |
| `test_massive.py` | Replace completely (below) |

```python
# Added to TestPriceCache in test_cache.py
def test_open_price_is_first_price(self):
    """Test that open_price stays at the first recorded price."""
    cache = PriceCache()
    cache.update("AAPL", 190.00)
    cache.update("AAPL", 195.00)
    update = cache.update("AAPL", 199.50)
    assert update.open_price == 190.00
    assert update.session_change_percent == 5.0

def test_open_price_resets_after_remove(self):
    """Test that a re-added ticker gets a new open price."""
    cache = PriceCache()
    cache.update("AAPL", 190.00)
    cache.remove("AAPL")
    assert cache.update("AAPL", 200.00).open_price == 200.00

def test_version_ignores_unchanged_price(self):
    """Test that re-recording the same price does not trigger an SSE event."""
    cache = PriceCache()
    cache.update("AAPL", 190.00)
    version = cache.version
    assert cache.update("AAPL", 190.001).direction == "flat"
    assert cache.version == version

def test_version_increments_on_remove(self):
    """Test that removing a tracked ticker is a visible change."""
    cache = PriceCache()
    cache.update("AAPL", 190.00)
    version = cache.version
    cache.remove("AAPL")
    assert cache.version == version + 1
    cache.remove("AAPL")
    assert cache.version == version + 1
```

### `test_massive.py`

The real `RESTClient` talks to a local HTTP server that serves the API's raw JSON. The server returns 404 for any other path, so bugs 1 and 2 would both fail these tests.

```python
"""Tests for MassiveDataSource, run against a local fake of the Massive API.

The real RESTClient is used, so a wrong URL or field name fails the tests.
"""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from massive import RESTClient

from app.market.cache import PriceCache
from app.market.massive_client import MassiveDataSource
from app.market.tickers import TickerError

SNAPSHOT_PATH = "/v2/snapshot/locale/us/markets/stocks/tickers"


class FakeMassive:
    """Serves self.snapshots in the API's raw JSON format."""

    def __init__(self) -> None:
        self.snapshots: dict[str, dict] = {}
        self.status = 200
        self.requests = 0
        self.gate = threading.Event()  # Clear it to hold responses in flight
        self.gate.set()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                url = urlparse(self.path)
                fake.requests += 1
                fake.gate.wait(5)
                wanted = parse_qs(url.query)["tickers"][0].split(",")
                found = [{"ticker": t, **fake.snapshots[t]} for t in wanted if t in fake.snapshots]
                body = json.dumps({"status": "OK", "tickers": found}).encode()
                self.send_response(fake.status if url.path == SNAPSHOT_PATH else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()


def trade(price: float) -> dict:
    return {"lastTrade": {"p": price, "s": 100, "t": 1766491200512000000, "x": 4}}


@pytest.fixture
def api():
    fake = FakeMassive()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def cache():
    return PriceCache()


@pytest.fixture
async def source(api, cache):
    source = MassiveDataSource(api_key="test-key", price_cache=cache, poll_interval=60.0)
    source._client = RESTClient(api_key="test-key", base=api.url, retries=0)
    yield source
    await source.stop()


async def test_start_fills_cache(api, cache, source):
    api.snapshots = {"AAPL": trade(190.50), "GOOGL": trade(175.25)}
    await source.start(["AAPL", "GOOGL"])
    assert cache.get_price("AAPL") == 190.50
    assert cache.get_price("GOOGL") == 175.25
    assert api.requests == 1


@pytest.mark.parametrize(
    "snapshot, expected",
    [
        ({**trade(10.0), "min": {"c": 11.0}, "day": {"c": 12.0}, "prevDay": {"c": 13.0}}, 10.0),
        ({"min": {"c": 11.0}, "day": {"c": 12.0}, "prevDay": {"c": 13.0}}, 11.0),
        ({"min": {"c": 0}, "day": {"c": 0}, "prevDay": {"c": 13.0}}, 13.0),
        ({"min": {"c": 0}, "day": {"c": 0}}, None),
    ],
)
async def test_price_fallbacks(api, cache, source, snapshot, expected):
    api.snapshots = {"AAPL": snapshot, "GOOGL": trade(175.25)}
    await source.start(["AAPL", "GOOGL"])
    assert cache.get_price("AAPL") == expected
    assert cache.get_price("GOOGL") == 175.25


@pytest.mark.parametrize("status", [401, 403, 429, 500])
async def test_failed_poll_keeps_last_prices(api, cache, source, status):
    api.snapshots = {"AAPL": trade(190.50)}
    await source.start(["AAPL"])
    api.status = status
    await source._poll_once()
    assert cache.get_price("AAPL") == 190.50
    assert api.requests == 2  # No client-side retries


async def test_no_request_without_tickers(api, source):
    await source.start([])
    assert api.requests == 0


async def test_add_ticker_has_price_immediately(api, cache, source):
    api.snapshots = {"PYPL": trade(65.0)}
    await source.start([])
    await source.add_ticker("PYPL")
    assert source.get_tickers() == ["PYPL"]
    assert cache.get_price("PYPL") == 65.0


async def test_add_unknown_ticker_rejected(source):
    await source.start([])
    with pytest.raises(TickerError, match="Unknown ticker: XYZQ"):
        await source.add_ticker("XYZQ")
    assert source.get_tickers() == []


async def test_add_ticker_during_outage_rejected(api, source):
    await source.start([])
    api.status = 429
    with pytest.raises(TickerError, match="Could not verify PYPL"):
        await source.add_ticker("PYPL")
    assert source.get_tickers() == []


async def test_ticker_removed_during_poll_stays_removed(api, cache, source):
    api.snapshots = {"AAPL": trade(190.50)}
    await source.start(["AAPL"])
    api.gate.clear()
    poll = asyncio.create_task(source._poll_once())
    while api.requests < 2:
        await asyncio.sleep(0.01)
    await source.remove_ticker("AAPL")
    api.gate.set()
    await poll
    assert "AAPL" not in cache


async def test_poll_loop_updates_and_ticks(api, cache, source):
    ticks = []
    source._interval = 0.01
    source._on_tick = lambda: ticks.append(cache.get_price("AAPL"))
    api.snapshots = {"AAPL": trade(190.00)}
    await source.start(["AAPL"])
    api.snapshots = {"AAPL": trade(191.00)}
    while not ticks:
        await asyncio.sleep(0.01)
    assert ticks[0] == 191.00
    assert cache.get("AAPL").open_price == 190.00


async def test_stop_is_idempotent(source):
    await source.start([])
    await source.stop()
    await source.stop()
    assert source._task is None
```

### `test_stream.py` (new)

The tests drive the generator directly. FastAPI's `TestClient` is not suited to a response that never ends.

```python
"""Tests for the SSE event generator."""

import asyncio
import json
from types import SimpleNamespace

from app.market.cache import PriceCache
from app.market.stream import _generate_events


class FakeRequest:
    client = SimpleNamespace(host="test")

    async def is_disconnected(self) -> bool:
        return False


async def test_sends_retry_then_all_tickers():
    cache = PriceCache()
    cache.update("AAPL", 190.00)
    cache.update("GOOGL", 175.00)
    events = _generate_events(cache, FakeRequest(), interval=0.01)

    assert await anext(events) == "retry: 1000\n\n"
    event = await anext(events)
    assert event.startswith("data: ") and event.endswith("\n\n")
    payload = json.loads(event.removeprefix("data: "))
    assert set(payload) == {"AAPL", "GOOGL"}
    assert payload["AAPL"]["open_price"] == 190.00
    await events.aclose()


async def test_silent_until_a_price_changes():
    cache = PriceCache()
    cache.update("AAPL", 190.00)
    events = _generate_events(cache, FakeRequest(), interval=0.01)
    await anext(events)
    await anext(events)

    pending = asyncio.ensure_future(anext(events))
    cache.update("AAPL", 190.00)
    await asyncio.sleep(0.05)
    assert not pending.done()

    cache.update("AAPL", 191.00)
    payload = json.loads((await pending).removeprefix("data: "))
    assert payload["AAPL"]["direction"] == "up"
    await events.aclose()
```

### `test_tickers.py` (new)

```python
"""Tests for ticker validation."""

import pytest

from app.market.tickers import TickerError, normalize_ticker


@pytest.mark.parametrize("raw", ["AAPL", "aapl", "  AaPl \n"])
def test_normalizes(raw):
    assert normalize_ticker(raw) == "AAPL"


@pytest.mark.parametrize("raw", ["", "   ", "TOOLONG", "BRK.B", "123", "A B", "ÄÖ"])
def test_rejects_invalid(raw):
    with pytest.raises(TickerError, match="Invalid ticker"):
        normalize_ticker(raw)
```

### Manual check

```bash
curl -N http://localhost:8000/api/stream/prices
```

---

## 14. Configuration

| Setting | Where | Default |
|---|---|---|
| `MASSIVE_API_KEY` | Environment | Empty: use the simulator |
| `poll_interval` | `MassiveDataSource` | 15.0 s |
| `update_interval` | `SimulatorDataSource` | 0.5 s |
| `event_probability` | `SimulatorDataSource` | 0.001 per ticker per step |
| `interval` | `_generate_events` | 0.5 s |
| `interval` | `SnapshotRecorder` | 30.0 s |

Only the API key is an environment variable, as in PLAN.md Section 5. To poll faster on a paid plan, change the `poll_interval` default.

---

## 15. Implementation order

Run the tests after each step.

1. `models.py` and `cache.py`, with their tests.
2. `tickers.py`, with its tests.
3. `interface.py`, `simulator.py` and `factory.py`, with the `on_tick` tests.
4. `massive_client.py`, with the new `test_massive.py`.
5. `stream.py` and `__init__.py`, with `test_stream.py`.
6. With a real key, confirm which plans can use the snapshot endpoint (Section 1), then update the README and `.env.example`.
7. Update `backend/CLAUDE.md` and `MARKET_DATA_SUMMARY.md`: new `PriceUpdate` fields, `on_tick`, `TickerError`.
8. Add `main.py`, `tracking.py` and `snapshots.py` once the database layer exists.
