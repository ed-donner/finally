# Market Data Backend: Detailed Design

Implementation design for everything under `backend/app/market/`: the unified API, the GBM simulator, the Massive (formerly Polygon.io) client, the SSE stream, and how the rest of the backend plugs into them.

**This supersedes `planning/archive/MARKET_DATA_DESIGN.md`.** The component described there has been built. This version keeps its architecture and public API, and corrects the problems found when the code was checked against `PLAN.md`, `REVIEW.md` and the installed `massive` 2.2.0 client.

> **Status: the corrections are not yet in `backend/`.** Section 1 lists each one. The complete modules below were run together in a scratch copy of the backend: 89 tests passed (60 existing, 29 new), with lint clean. The `massive` tests ran against a local fake server, not the live API, because no key was available.

## Contents

1. [What changes from the current code](#1-what-changes-from-the-current-code)
2. [Architecture](#2-architecture)
3. [Unified API](#3-unified-api)
4. [Simulator](#4-simulator)
5. [Massive API client](#5-massive-api-client)
6. [Source selection and fallback](#6-source-selection-and-fallback)
7. [SSE stream](#7-sse-stream)
8. [Integrating with the backend](#8-integrating-with-the-backend)
9. [Tests](#9-tests)
10. [Configuration](#10-configuration)
11. [Implementation order](#11-implementation-order)

---

## 1. What changes from the current code

The simulator path works today. **The Massive path does not: with a valid key, it would never put a price in the cache.** The existing tests miss this because they mock snapshot objects with a field that the real client does not have.

| # | Problem in the current code | Effect | Fix |
|---|---|---|---|
| 1 | `massive_client.py` reads `last_trade.timestamp`. The real field is `sip_timestamp`, in nanoseconds | Every snapshot is skipped with an `AttributeError` warning | §5: correct field, unit-safe conversion |
| 2 | `SnapshotMarketType.STOCKS` is passed as the market type. On Python 3.12+ it formats literally into the URL | Requests go to `/locale/global/markets/SnapshotMarketType.STOCKS/` | §5: pass `"stocks"` |
| 3 | `last_trade` is the only price used, but plans without trade data omit it | No prices on those plans | §5: fallback order |
| 4 | A rejected key is logged and retried forever | Empty terminal with no explanation | §6: fall back to the simulator |
| 5 | The client retries 429 responses three times by itself | One poll becomes four requests | §5: `retries=0` |
| 6 | The client builds a timeout but never applies it | A stalled connection hangs the poller | §5: set it on the pool |
| 7 | A ticker removed while a poll is in flight is written back | Ghost ticker in the cache and stream | §5: re-check membership |
| 8 | There is no baseline price, so the "daily change %" that `PLAN.md` §10 requires cannot be computed | `change_percent` is tick-to-tick and easily mistaken for it | §3: `reference_price`, `day_change_percent` |
| 9 | Only the Massive source normalizes tickers | `aapl` and `AAPL` are separate tickers in the simulator | §3: shared `normalize_ticker` |
| 10 | `PriceCache.remove()` does not change the version | Clients keep showing a removed ticker until the next price update (up to 15s) | §3: bump the version |
| 11 | The SSE router is a module-level global | A second app instance (in tests) registers the route twice | §7: create it in the factory |
| 12 | Uvicorn waits indefinitely for open SSE streams to close | `docker stop` ends in SIGKILL and shutdown code never runs | §8: `--timeout-graceful-shutdown` |

Items 1, 2, 5 and 12 were reproduced by running the code. The rest were found by reading it.

The public API stays compatible: existing calls work unchanged, and new parameters and fields have defaults. The additions are `start_market_data`, `normalize_ticker` and `MarketDataUnavailableError`.

---

## 2. Architecture

```
MarketDataSource (ABC)
├── SimulatorDataSource   GBM, ticks every 0.5s      (default)
└── MassiveDataSource     REST poll every 15s        (MASSIVE_API_KEY set)
        │ writes
        ▼
   PriceCache             latest quote per ticker, plus a version counter
        │ reads
        ├──→ GET /api/stream/prices
        ├──→ portfolio valuation and snapshots
        └──→ trade execution (fill price)
```

| File | Contents |
|---|---|
| `tickers.py` | **New.** `normalize_ticker()` |
| `models.py` | `PriceUpdate` |
| `cache.py` | `PriceCache` |
| `interface.py` | `MarketDataSource`, `MarketDataUnavailableError` |
| `seed_prices.py` | Simulator constants (unchanged) |
| `simulator.py` | `GBMSimulator`, `SimulatorDataSource` |
| `massive_client.py` | `MassiveDataSource` |
| `factory.py` | `create_market_data_source()`, `start_market_data()` |
| `stream.py` | `create_stream_router()` |

Rules that hold throughout:

- **Sources push and consumers read.** Nothing downstream asks a source for a price, so a 0.5s simulator and a 15s poller look the same to the stream.
- **One process.** The cache is in memory, so run a single uvicorn worker. A second worker would simulate a different market.
- **The cache holds only the latest quote.** Sparkline and chart history accumulates in the browser.

---

## 3. Unified API

### 3.1 Package exports: `__init__.py`

```python
"""Market data subsystem for FinAlly. Import from here, not from submodules."""

from .cache import PriceCache
from .factory import create_market_data_source, start_market_data
from .interface import MarketDataSource, MarketDataUnavailableError
from .models import PriceUpdate
from .stream import create_stream_router
from .tickers import normalize_ticker

__all__ = [
    "PriceUpdate",
    "PriceCache",
    "MarketDataSource",
    "MarketDataUnavailableError",
    "create_market_data_source",
    "start_market_data",
    "create_stream_router",
    "normalize_ticker",
]
```

### 3.2 Ticker normalization: `tickers.py`

Manual input, LLM actions and URL paths all go through this one function. It checks format only, not whether the company exists.

```python
"""Ticker normalization shared by routes, the LLM action handler, and data sources."""

from __future__ import annotations

import re

# 1-5 letters with an optional share-class suffix, e.g. AAPL, V, BRK.B
_TICKER_RE = re.compile(r"[A-Z]{1,5}(\.[A-Z]{1,2})?")


def normalize_ticker(raw: str) -> str:
    """Return the canonical (trimmed, upper-case) ticker, or raise ValueError."""
    ticker = raw.strip().upper()
    if not _TICKER_RE.fullmatch(ticker):
        raise ValueError(f"Invalid ticker symbol: {raw!r}")
    return ticker


def normalize_tickers(raw: list[str]) -> list[str]:
    """Normalize a list, dropping duplicates while preserving order."""
    return list(dict.fromkeys(normalize_ticker(t) for t in raw))
```

### 3.3 Quote model: `models.py`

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
    reference_price: float | None = None  # Baseline for the "daily change" column

    @property
    def change(self) -> float:
        """Absolute price change from the previous update (tick-to-tick)."""
        return round(self.price - self.previous_price, 4)

    @property
    def change_percent(self) -> float:
        """Percentage change from the previous update (tick-to-tick)."""
        return _percent(self.price, self.previous_price)

    @property
    def day_change_percent(self) -> float:
        """Percentage change from the reference price (0.0 if there is none)."""
        return _percent(self.price, self.reference_price)

    @property
    def direction(self) -> str:
        """'up', 'down', or 'flat' relative to the previous update."""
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
            "reference_price": self.reference_price,
            "day_change_percent": self.day_change_percent,
        }


def _percent(price: float, base: float | None) -> float:
    if not base:
        return 0.0
    return round((price - base) / base * 100, 4)
```

There are two different percentages, and the UI needs both:

| Field | Compared with | Use |
|---|---|---|
| `direction`, `change`, `change_percent` | Previous update | Green/red flash |
| `day_change_percent` | `reference_price` | "Daily change %" column |

`reference_price` is the previous close for Massive. The simulator has no previous close, so it uses the price at which the ticker entered the simulation. That makes it a change **since the server started**, or since the ticker was added.

### 3.4 Price cache: `cache.py`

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

        First update for a ticker: previous_price == price (direction='flat').
        reference_price is sticky: omit it to keep the value already stored. If a
        ticker has never been given one, its first observed price is used.
        """
        with self._lock:
            ts = timestamp or time.time()
            prev = self._prices.get(ticker)
            previous_price = prev.price if prev else price
            if reference_price is None:
                reference_price = prev.reference_price if prev else price

            update = PriceUpdate(
                ticker=ticker,
                price=round(price, 2),
                previous_price=round(previous_price, 2),
                timestamp=ts,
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
        """Remove a ticker. Bumps the version so SSE clients see it disappear."""
        with self._lock:
            if self._prices.pop(ticker, None) is not None:
                self._version += 1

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

The lock is a `threading.Lock` rather than an `asyncio.Lock` so the cache is safe from both worker threads and the event loop. It is held only for a dictionary operation.

### 3.5 Source interface: `interface.py`

```python
"""Abstract interface for market data sources."""

from __future__ import annotations

from abc import ABC, abstractmethod


class MarketDataUnavailableError(Exception):
    """The provider permanently rejected us (bad key, or plan lacks access)."""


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

    Tickers are normalized by the source; an invalid symbol raises ValueError.
    """

    name: str  # "simulator" or "massive"; surfaced by /api/health

    @abstractmethod
    async def start(self, tickers: list[str]) -> None:
        """Begin producing price updates for the given tickers.

        Starts a background task that periodically writes to the PriceCache.
        Must be called exactly once. Calling start() twice is undefined behavior.

        Raises MarketDataUnavailableError if the provider rejects the credentials.
        Transient failures are logged and retried, never raised.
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

---

## 4. Simulator

### 4.1 The model

Each price follows geometric Brownian motion:

```
S(t+dt) = S(t) * exp((mu - sigma²/2) * dt + sigma * sqrt(dt) * Z)
```

`dt` is 0.5 seconds as a fraction of a trading year: `0.5 / (252 * 6.5 * 3600) ≈ 8.48e-8`.

Worked example for AAPL ($190, sigma 0.22): one standard deviation per tick is `190 * 0.22 * sqrt(8.48e-8) ≈ $0.012`, or about one cent. After rounding, some ticks are flat: 31% for AAPL and 4% for NVDA over 20,000 measured ticks.

**Correlation.** Independent normals are multiplied by the Cholesky factor of a correlation matrix: 0.6 within tech, 0.5 within finance, 0.3 for everything else, including TSLA. The matrix is rebuilt when a ticker is added or removed.

**Shock events.** Each ticker has a 0.1% chance per tick of a 2-5% jump, so ten tickers produce one about every 50 seconds. These dominate long-run movement: over a simulated 6.5-hour day, AAPL's standard deviation was about 1.7% without events and 19% with them (30 runs each). That suits a lively demo. For calmer long sessions, lower `event_probability`.

**Restarts.** Simulated prices return to their seeds when the server restarts, but positions persist in SQLite. A position's P&L will therefore jump after a restart. This is accepted behavior.

### 4.2 Constants: `seed_prices.py` (unchanged)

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

A ticker outside this list starts at a random price between $50 and $300 and uses `DEFAULT_PARAMS`. The simulator accepts any well-formed symbol.

### 4.3 Implementation: `simulator.py`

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
    SEED_PRICES,
    TICKER_PARAMS,
    TSLA_CORR,
)
from .tickers import normalize_ticker, normalize_tickers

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
    produces moves of about a cent per tick that accumulate naturally over time.
    """

    # 500ms expressed as a fraction of a trading year
    # 252 trading days * 6.5 hours/day * 3600 seconds/hour = 5,896,800 seconds
    TRADING_SECONDS_PER_YEAR = 252 * 6.5 * 3600  # 5,896,800
    DEFAULT_DT = 0.5 / TRADING_SECONDS_PER_YEAR  # ~8.48e-8
    MIN_PRICE = 0.01  # A long run of down-shocks must never round to $0.00

    def __init__(
        self,
        tickers: list[str],
        dt: float = DEFAULT_DT,
        event_probability: float = 0.001,
        seed: int | None = None,
    ) -> None:
        self._rng = np.random.default_rng(seed)  # Pass a seed for reproducible tests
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
        z_independent = self._rng.standard_normal(n)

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

            self._prices[ticker] = max(self._prices[ticker], self.MIN_PRICE)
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
        self._prices[ticker] = SEED_PRICES.get(ticker, float(self._rng.uniform(50.0, 300.0)))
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

    name = "simulator"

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
        tickers = normalize_tickers(tickers)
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

Pass `seed` to `GBMSimulator` for a reproducible path in unit tests. E2E tests should not expect exact prices even so, because the number of ticks elapsed depends on wall-clock time. Assert against the fill price returned by the trade instead.

---

## 5. Massive API client

### 5.1 The request

One call covers every tracked ticker:

```
GET https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,MSFT
Authorization: Bearer <MASSIVE_API_KEY>
```

Response, trimmed to the fields used here:

```json
{
  "status": "OK",
  "tickers": [
    {
      "ticker": "AAPL",
      "lastTrade": {"p": 125.07, "s": 100, "t": 1675190399000000000},
      "min":       {"c": 125.05, "t": 1675190340000},
      "day":       {"c": 125.07},
      "prevDay":   {"c": 129.61},
      "updated":   1675190399000000000
    }
  ]
}
```

| JSON | Python attribute (`massive` 2.2.0) | Notes |
|---|---|---|
| `lastTrade.p` | `snap.last_trade.price` | Absent on plans without trade data |
| `lastTrade.t` | `snap.last_trade.sip_timestamp` | Nanoseconds. There is no `.timestamp` |
| `min.c`, `min.t` | `snap.min.close`, `snap.min.timestamp` | Milliseconds |
| `day.c` | `snap.day.close` | Empty after the overnight reset |
| `prevDay.c` | `snap.prev_day.close` | There is no `day.previous_close` |
| `updated` | `snap.updated` | Nanoseconds |

`planning/archive/MASSIVE_API.md` lists several field names that do not exist in the client. Use this table instead.

### 5.2 Plan requirements

- **The free Stocks Basic plan does not include this endpoint**, according to Massive's [endpoint documentation](https://massive.com/docs/rest/stocks/snapshots/full-market-snapshot). A free key therefore gets the simulator through the fallback in §6. This contradicts the "Free tier: poll every 15 seconds" note in `PLAN.md` §6.
- **Starter includes snapshots but not `lastTrade`**, which begins at the Developer plan ([knowledge base](https://massive.com/knowledge-base/article/does-polygon-have-an-endpoint-that-returns-the-latest-trades-quotes-and-aggregates-in-one-request)). The fallback to minute bars covers this.

These two points come from search summaries of those pages, because the pages themselves were unreachable from the build environment. Confirm them before buying a plan.

### 5.3 Implementation: `massive_client.py`

```python
"""Massive (Polygon.io) API client for real market data."""

from __future__ import annotations

import asyncio
import logging

from massive import RESTClient
from massive.exceptions import BadResponse
from massive.rest.models import TickerSnapshot

from .cache import PriceCache
from .interface import MarketDataSource, MarketDataUnavailableError
from .tickers import normalize_ticker, normalize_tickers

logger = logging.getLogger(__name__)


class MassiveDataSource(MarketDataSource):
    """MarketDataSource backed by the Massive (Polygon.io) REST API.

    Polls GET /v2/snapshot/locale/us/markets/stocks/tickers for all tracked
    tickers in a single API call, then writes results to the PriceCache.
    """

    name = "massive"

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
        self._wake = asyncio.Event()  # Set by add_ticker() to poll early

    async def start(self, tickers: list[str]) -> None:
        self._client = self._create_client()
        self._tickers = normalize_tickers(tickers)

        # Immediate first poll: fills the cache, and proves that the key works
        try:
            await self._poll_once()
        except BadResponse as e:
            self._client = None
            raise MarketDataUnavailableError(f"Massive rejected the request: {e}") from e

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
            self._wake.set()
            logger.info("Massive: added ticker %s", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        self._tickers = [t for t in self._tickers if t != ticker]
        self._cache.remove(ticker)
        logger.info("Massive: removed ticker %s", ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- Internal ---

    def _create_client(self) -> RESTClient:
        # retries=0: the poll loop is the retry. The client's default of 3 would
        # turn one 429 into four requests against the same rate limit.
        client = RESTClient(api_key=self._api_key, retries=0)
        # massive 2.2.0 builds a Timeout but never applies it, so a stalled
        # connection would hang the poller forever. Apply it to the pool.
        client.client.connection_pool_kw["timeout"] = client.timeout
        return client

    async def _poll_loop(self) -> None:
        """Poll on interval, or sooner when a ticker is added."""
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self._interval)
            except TimeoutError:
                pass
            self._wake.clear()

            try:
                await self._poll_once()
            except BadResponse as e:
                logger.error("Massive rejected the request: %s", e)

    async def _poll_once(self) -> None:
        """Execute one poll cycle: fetch snapshots, update cache.

        BadResponse (non-retryable 4xx: bad key, no entitlement) propagates.
        Everything else (429, 5xx, network) is logged; the next cycle retries.
        """
        if not self._tickers or not self._client:
            return

        try:
            # RESTClient is synchronous: run it in a thread, off the event loop.
            snapshots = await asyncio.to_thread(self._fetch_snapshots, list(self._tickers))
        except BadResponse:
            raise
        except Exception as e:
            logger.warning("Massive poll failed, will retry: %s", e)
            return

        for snap in snapshots:
            # A ticker removed while the request was in flight must stay removed
            if snap.ticker not in self._tickers:
                continue
            quote = _extract_quote(snap)
            if quote is None:
                logger.warning("No usable price in snapshot for %s", snap.ticker)
                continue
            price, timestamp = quote
            self._cache.update(
                ticker=snap.ticker,
                price=price,
                timestamp=timestamp,
                reference_price=_positive(snap.prev_day and snap.prev_day.close),
            )

    def _fetch_snapshots(self, tickers: list[str]) -> list[TickerSnapshot]:
        """Synchronous call to the Massive REST API. Runs in a thread."""
        # Pass the plain string. The SnapshotMarketType enum formats into the URL
        # as "SnapshotMarketType.STOCKS" and also selects the wrong locale.
        return self._client.get_snapshot_all(market_type="stocks", tickers=tickers)


def _extract_quote(snap: TickerSnapshot) -> tuple[float, float | None] | None:
    """Best available (price, unix_seconds), or None if there is no usable price.

    last_trade is only present on plans that include trades, and today's bars are
    empty between the overnight reset and the first trade, so fall back in order.
    """
    candidates = [
        (
            snap.last_trade and snap.last_trade.price,
            snap.last_trade and snap.last_trade.sip_timestamp,
        ),
        (snap.min and snap.min.close, snap.min and snap.min.timestamp),
        (snap.day and snap.day.close, snap.updated),
        (snap.prev_day and snap.prev_day.close, snap.updated),
    ]
    for price, timestamp in candidates:
        if _positive(price):
            return price, _to_seconds(timestamp)
    return None


def _positive(value: float | None) -> float | None:
    return value if value and value > 0 else None


def _to_seconds(timestamp: int | None) -> float | None:
    """Convert a ns / us / ms Unix timestamp to seconds.

    Trades and `updated` are in nanoseconds but minute bars are in milliseconds.
    Seconds stay below 1e11 until the year 5138, so magnitude is unambiguous.
    """
    if not timestamp:
        return None
    seconds = float(timestamp)
    while seconds > 1e11:
        seconds /= 1000
    return seconds
```

### 5.4 Failure behavior

| Situation | Client raises | Result |
|---|---|---|
| 401 or 403 on the first poll | `BadResponse` | `start()` raises `MarketDataUnavailableError`, and §6 falls back |
| 401 or 403 later | `BadResponse` | Logged as an error. Last prices stay and polling continues |
| 429 or 5xx | `MaxRetryError` | Logged. The next cycle retries |
| Timeout or network error | `urllib3` error | Logged. The next cycle retries |
| One ticker has no usable price | None | That ticker is skipped and the others update |
| Unknown symbol | None | Missing from the response, so it never gets a price |

`BadResponse` carries only the response body, not the status code. With `retries=0`, 429 and 5xx arrive as `MaxRetryError`, so `BadResponse` reliably means a permanent rejection.

If the watchlist is empty at startup, no request is made and the key is not checked until a ticker is added. A rejection at that point is logged, but does not trigger the fallback.

---

## 6. Source selection and fallback

### `factory.py`

```python
"""Factory for creating market data sources."""

from __future__ import annotations

import logging
import os

from .cache import PriceCache
from .interface import MarketDataSource, MarketDataUnavailableError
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
        interval = float(os.environ.get("MASSIVE_POLL_INTERVAL") or 15.0)
        return MassiveDataSource(api_key=api_key, price_cache=price_cache, poll_interval=interval)
    else:
        logger.info("Market data source: GBM Simulator")
        return SimulatorDataSource(price_cache=price_cache)


async def start_market_data(price_cache: PriceCache, tickers: list[str]) -> MarketDataSource:
    """Create and start a source, using the simulator if Massive rejects the key."""
    source = create_market_data_source(price_cache)
    try:
        await source.start(tickers)
    except MarketDataUnavailableError as e:
        logger.error("%s. Falling back to SIMULATED prices.", e)
        source = SimulatorDataSource(price_cache=price_cache)
        await source.start(tickers)
    return source
```

**Design decision:** if Massive rejects the key at startup, the app runs on simulated prices rather than showing an empty terminal. Because this swaps real prices for invented ones, it must be visible: the source name is logged and returned by `/api/health`, and the frontend should show a "SIMULATED" label when it is `simulator`. To fail hard instead, call `create_market_data_source()` and `start()` directly.

The fallback applies only to rejected credentials at startup. A temporary outage never switches sources, because simulated prices would then mix with real cost bases.

---

## 7. SSE stream

### 7.1 Implementation: `stream.py`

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

HEARTBEAT_SECONDS = 15.0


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

        Every event is a full snapshot: a ticker missing from it is no longer tracked.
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
    changed, or a comment line if nothing was sent for HEARTBEAT_SECONDS. Stops when the client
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
            elif time.monotonic() - last_sent >= HEARTBEAT_SECONDS:
                last_sent = time.monotonic()
                yield ": keep-alive\n\n"

            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        logger.info("SSE stream cancelled for: %s", client_ip)
        raise
```

### 7.2 Wire protocol

```
retry: 1000

data: {"AAPL": {"ticker": "AAPL", "price": 189.99, "previous_price": 190.01, "timestamp": 1798478112.74, "change": -0.02, "change_percent": -0.0105, "direction": "down", "reference_price": 190.0, "day_change_percent": -0.0053}, "MSFT": {...}}

: keep-alive
```

- Events are unnamed, so clients use `onmessage`.
- **Every event is a complete snapshot.** Replace state rather than merging, and treat a missing ticker as removed. Reconnecting needs no special handling, since the first event restores everything.
- Timestamps are Unix **seconds**. Multiply by 1000 for a JavaScript `Date`.
- The comment line is a heartbeat, which `EventSource` ignores.

### 7.3 Frontend consumption

```typescript
interface Quote {
  ticker: string;
  price: number;
  previous_price: number;
  timestamp: number; // Unix seconds
  change: number;
  change_percent: number;
  direction: "up" | "down" | "flat";
  reference_price: number | null;
  day_change_percent: number;
}

let quotes: Record<string, Quote> = {};

const source = new EventSource("/api/stream/prices");
source.onopen = () => setStatus("connected");
source.onerror = () =>
  setStatus(source.readyState === EventSource.CLOSED ? "disconnected" : "reconnecting");

source.onmessage = (event) => {
  const next: Record<string, Quote> = JSON.parse(event.data);
  for (const quote of Object.values(next)) {
    const seen = quotes[quote.ticker];
    // Same timestamp means the same quote was sent again: no flash, no chart point
    if (seen?.timestamp === quote.timestamp) continue;
    // Compare with the last price shown here, since the stream can skip a tick
    if (seen && quote.price !== seen.price) flash(quote.ticker, quote.price > seen.price);
    appendPoint(quote.ticker, quote.timestamp, quote.price); // Use a bounded buffer
  }
  quotes = next;
};
```

`setStatus`, `flash` and `appendPoint` belong to the frontend. A green dot means only that the stream is connected. For Massive, show a quote's age from its `timestamp`, since prices stop moving when the market closes.

---

## 8. Integrating with the backend

`db` below stands for the database module that has not been built yet. These snippets were run against an in-memory stand-in.

### 8.1 Application lifecycle: `app/main.py`

```python
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import db
from app.market import PriceCache, create_stream_router, start_market_data
from app.watchlist import router as watchlist_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # db.tracked_tickers() = watchlist tickers UNION held position tickers
    app.state.market_source = await start_market_data(
        app.state.price_cache, await db.tracked_tickers()
    )
    yield
    await app.state.market_source.stop()


app = FastAPI(title="FinAlly", lifespan=lifespan)
app.state.price_cache = PriceCache()
app.include_router(create_stream_router(app.state.price_cache))
app.include_router(watchlist_router)


@app.get("/api/health")
async def health() -> dict:
    return {"status": "ok", "market_data": app.state.market_source.name}


# Mount static files LAST: a "/" mount shadows any route registered after it.
# app.mount("/", StaticFiles(directory="static", html=True), name="static")
```

Initialize the database before `start_market_data()`, and start the portfolio snapshot task after it.

The container command needs a shutdown limit:

```dockerfile
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "3"]
```

Without it, one open browser tab blocks shutdown: in testing the server was still waiting after 9 seconds, and had to be killed. With it, the server exited in 3 seconds and ran its shutdown code. Uvicorn logs a `CancelledError` for the open stream, which is harmless.

### 8.2 Which tickers to track

```
tracked = watchlist tickers ∪ held position tickers
```

Tracking only the watchlist would leave a held position without a price as soon as the user stopped watching it. So:

- **Startup:** start with the union, not the watchlist alone.
- **Watchlist add:** save to the database, then call `add_ticker()`.
- **Watchlist removal, or a sell that closes a position:** save, then stop tracking only if the ticker is neither watched nor held.

### 8.3 Watchlist routes: `app/watchlist.py`

```python
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app import db
from app.market import normalize_ticker

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


class WatchlistAdd(BaseModel):
    ticker: str


def _parse(raw: str) -> str:
    try:
        return normalize_ticker(raw)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _row(request: Request, ticker: str) -> dict:
    """Latest quote, or price=None while the first quote is still pending."""
    update = request.app.state.price_cache.get(ticker)
    return update.to_dict() if update else {"ticker": ticker, "price": None}


async def untrack_if_unused(source, ticker: str) -> None:
    """Call after a watchlist removal and after a sell that closes a position."""
    if not await db.is_tracked(ticker):  # neither watched nor held
        await source.remove_ticker(ticker)


@router.get("")
async def get_watchlist(request: Request) -> list[dict]:
    return [_row(request, t) for t in await db.watchlist_tickers()]


@router.post("", status_code=201)
async def add_ticker(body: WatchlistAdd, request: Request) -> dict:
    ticker = _parse(body.ticker)
    await db.add_watchlist(ticker)
    await request.app.state.market_source.add_ticker(ticker)
    return _row(request, ticker)


@router.delete("/{ticker}", status_code=204)
async def remove_ticker(ticker: str, request: Request) -> None:
    ticker = _parse(ticker)
    await db.remove_watchlist(ticker)
    await untrack_if_unused(request.app.state.market_source, ticker)
```

The LLM action handler should call the same functions, so its input gets the same validation.

The stream carries every tracked ticker, including held ones that are not watched. The watchlist panel should take its rows from `/api/watchlist` and use the stream only for prices.

### 8.4 Reading prices for trades and valuation

Read the quote once and use that value for validation, the fill and the trade record:

```python
quote = price_cache.get(ticker)
if quote is None:
    raise HTTPException(status_code=409, detail=f"No price available for {ticker} yet")
fill_price = quote.price
```

A ticker that is neither watched nor held has no price, so this rejects the trade. The user, or the LLM, adds it to the watchlist first. The simulator prices a new ticker immediately. Massive polls at once when a ticker is added, so its price normally follows within a second or so.

For valuation, use one `get_all()` so that all positions share a snapshot. If a held ticker has no price, report its value as unavailable and skip recording that portfolio snapshot. Never value it at zero.

---

## 9. Tests

Keep the existing `test_models.py`, `test_cache.py`, `test_simulator.py`, `test_simulator_source.py` and `test_factory.py`: all 60 tests pass unchanged. **Replace `test_massive.py`**, whose mocks contain the wrong field name. Add the other two files.

Run them with:

```bash
cd backend && uv run --extra dev pytest -v
```

### 9.1 `tests/market/test_massive.py` (replacement)

This uses the real `RESTClient` against a local HTTP server, so a wrong URL or field name fails the test.

```python
"""Tests for MassiveDataSource: the real RESTClient against a local fake server.

Mocking the client's return values hides field-name and URL mistakes, so these
tests exercise the real request and the real deserialization.
"""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.market import massive_client
from app.market.cache import PriceCache
from app.market.interface import MarketDataUnavailableError
from app.market.massive_client import MassiveDataSource, _to_seconds

T = 1675190399  # Unix seconds


def wire_snapshot(ticker: str, **overrides) -> dict:
    """A snapshot as it appears on the wire (short keys, mixed ns/ms units)."""
    snap = {
        "ticker": ticker,
        "lastTrade": {"p": 125.07, "s": 100, "t": T * 10**9},
        "min": {"c": 125.05, "t": T * 10**3},
        "day": {"c": 125.0},
        "prevDay": {"c": 130.0},
        "updated": T * 10**9,
    }
    return {k: v for k, v in (snap | overrides).items() if v is not None}


@pytest.fixture
def server(monkeypatch):
    """Fake Massive API. Set .status / .tickers; read .paths."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            srv.paths.append(self.path)
            body = json.dumps({"status": "OK", "tickers": srv.tickers}).encode()
            self.send_response(srv.status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    srv.status, srv.tickers, srv.paths = 200, [], []
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    real_client = massive_client.RESTClient
    base = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setattr(
        massive_client, "RESTClient", lambda **kwargs: real_client(base=base, **kwargs)
    )
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture
async def source():
    src = MassiveDataSource(api_key="k", price_cache=PriceCache(), poll_interval=60.0)
    yield src
    await src.stop()


async def test_start_requests_correct_url_and_fills_cache(server, source):
    server.tickers = [wire_snapshot("AAPL")]
    await source.start(["aapl", "MSFT"])

    path = server.paths[0]
    assert path.startswith("/v2/snapshot/locale/us/markets/stocks/tickers?")
    assert "tickers=AAPL%2CMSFT" in path

    update = source._cache.get("AAPL")
    assert update.price == 125.07
    assert update.timestamp == T
    assert update.reference_price == 130.0
    assert update.day_change_percent == pytest.approx(-3.7923)


@pytest.mark.parametrize(
    ("overrides", "price"),
    [
        ({"lastTrade": None}, 125.05),
        ({"lastTrade": None, "min": {"c": 0, "t": 0}}, 125.0),
        ({"lastTrade": None, "min": None, "day": {"c": 0}}, 130.0),
    ],
)
async def test_price_fallback_order(server, source, overrides, price):
    server.tickers = [wire_snapshot("AAPL", **overrides)]
    await source.start(["AAPL"])
    assert source._cache.get_price("AAPL") == price
    assert source._cache.get("AAPL").timestamp == T


async def test_snapshot_without_price_is_skipped(server, source):
    server.tickers = [{"ticker": "BAD"}, wire_snapshot("AAPL")]
    await source.start(["BAD", "AAPL"])
    assert "BAD" not in source._cache
    assert "AAPL" in source._cache


@pytest.mark.parametrize("status", [401, 403])
async def test_rejected_key_raises_from_start(server, source, status):
    server.status = status
    with pytest.raises(MarketDataUnavailableError):
        await source.start(["AAPL"])


@pytest.mark.parametrize("status", [429, 500])
async def test_transient_error_is_not_raised_or_hammered(server, source, status):
    server.status = status
    await source.start(["AAPL"])
    assert len(server.paths) == 1  # No hidden client-side retries


async def test_rejection_while_running_does_not_kill_the_poller(server, source):
    source._interval = 0.02
    server.tickers = [wire_snapshot("AAPL")]
    await source.start(["AAPL"])
    server.status = 403
    await asyncio.sleep(0.1)
    server.status = 200
    server.tickers = [wire_snapshot("AAPL", lastTrade={"p": 99.0, "t": T * 10**9})]
    await asyncio.sleep(0.2)
    assert source._cache.get_price("AAPL") == 99.0


async def test_add_ticker_polls_immediately(server, source):
    await source.start(["AAPL"])
    server.tickers = [wire_snapshot("PYPL")]
    await source.add_ticker("pypl")
    await asyncio.sleep(0.2)  # Far less than the 60s poll interval
    assert source._cache.get_price("PYPL") == 125.07


async def test_ticker_removed_during_poll_stays_removed(server, source):
    server.tickers = [wire_snapshot("AAPL"), wire_snapshot("MSFT")]
    await source.start(["AAPL", "MSFT"])

    poll = asyncio.create_task(source._poll_once())
    await asyncio.sleep(0)  # The request is now in flight
    await source.remove_ticker("MSFT")
    await poll
    assert "MSFT" not in source._cache


def test_client_applies_its_timeout(source):
    client = source._create_client()
    pool = client.client.connection_from_url("https://api.massive.com")
    assert pool.timeout.read_timeout == 10.0


@pytest.mark.parametrize("raw", [T * 10**3, T * 10**6, T * 10**9])
def test_to_seconds(raw):
    assert _to_seconds(raw) == pytest.approx(T)


async def test_empty_watchlist_makes_no_request(server, source):
    await source.start([])
    assert server.paths == []


async def test_stop_is_idempotent(server, source):
    await source.start(["AAPL"])
    await source.stop()
    await source.stop()
```

### 9.2 `tests/market/test_stream.py` (new)

```python
"""Tests for the SSE event generator and router factory."""

import asyncio
import json
from types import SimpleNamespace

from app.market import stream
from app.market.cache import PriceCache


class FakeRequest:
    client = SimpleNamespace(host="test")

    async def is_disconnected(self) -> bool:
        return False


def _events(cache: PriceCache):
    return stream._generate_events(cache, FakeRequest(), interval=0.01)


async def _next(gen) -> str:
    return await asyncio.wait_for(anext(gen), timeout=1)


async def test_retry_then_full_snapshot():
    cache = PriceCache()
    cache.update("AAPL", 190.0)
    gen = _events(cache)
    assert await _next(gen) == "retry: 1000\n\n"
    event = await _next(gen)
    assert event.startswith("data: ") and event.endswith("\n\n")
    assert json.loads(event[6:])["AAPL"]["price"] == 190.0
    await gen.aclose()


async def test_removing_the_last_ticker_sends_empty_snapshot():
    cache = PriceCache()
    cache.update("AAPL", 190.0)
    gen = _events(cache)
    await _next(gen)
    await _next(gen)
    cache.remove("AAPL")
    assert await _next(gen) == "data: {}\n\n"
    await gen.aclose()


async def test_heartbeat_when_nothing_changes(monkeypatch):
    monkeypatch.setattr(stream, "HEARTBEAT_SECONDS", 0.05)
    gen = _events(PriceCache())
    await _next(gen)
    await _next(gen)
    assert await _next(gen) == ": keep-alive\n\n"
    await gen.aclose()


def test_each_router_has_exactly_one_route():
    stream.create_stream_router(PriceCache())
    assert len(stream.create_stream_router(PriceCache()).routes) == 1
```

### 9.3 `tests/market/test_market_additions.py` (new)

```python
"""Ticker normalization, daily change, simulator determinism, and fallback."""

import pytest

from app.market import (
    MarketDataUnavailableError,
    PriceCache,
    normalize_ticker,
    start_market_data,
)
from app.market.massive_client import MassiveDataSource
from app.market.simulator import GBMSimulator, SimulatorDataSource


def test_normalize_ticker():
    assert normalize_ticker("  aapl ") == "AAPL"
    assert normalize_ticker("brk.b") == "BRK.B"
    for bad in ("", "TOOLONG", "AA PL", "123", "A;B"):
        with pytest.raises(ValueError):
            normalize_ticker(bad)


def test_reference_price_is_sticky_and_drives_day_change():
    cache = PriceCache()
    cache.update("AAPL", 100.0)
    cache.update("AAPL", 104.0)
    update = cache.update("AAPL", 105.0)
    assert update.previous_price == 104.0
    assert update.reference_price == 100.0
    assert update.day_change_percent == 5.0


def test_remove_bumps_version_once():
    cache = PriceCache()
    cache.update("AAPL", 100.0)
    version = cache.version
    cache.remove("AAPL")
    cache.remove("AAPL")
    assert cache.version == version + 1


def test_same_seed_same_path():
    a, b = (GBMSimulator(["AAPL", "V", "ZZZZ"], seed=42) for _ in range(2))
    assert [a.step() for _ in range(50)] == [b.step() for _ in range(50)]


def test_price_never_rounds_to_zero():
    sim = GBMSimulator(["AAPL"], seed=1)
    sim._prices["AAPL"] = 1e-9
    assert sim.step()["AAPL"] == 0.01


async def test_simulator_normalizes_and_does_not_retick_existing():
    cache = PriceCache()
    source = SimulatorDataSource(price_cache=cache, update_interval=60)
    await source.start(["aapl"])
    version = cache.version
    await source.add_ticker("AAPL ")
    assert source.get_tickers() == ["AAPL"]
    assert cache.version == version
    await source.stop()


async def test_rejected_massive_key_falls_back_to_simulator(monkeypatch):
    async def reject(self, tickers):
        raise MarketDataUnavailableError("NOT_AUTHORIZED")

    monkeypatch.setenv("MASSIVE_API_KEY", "k")
    monkeypatch.setattr(MassiveDataSource, "start", reject)
    cache = PriceCache()
    source = await start_market_data(cache, ["AAPL"])
    assert source.name == "simulator"
    assert cache.get_price("AAPL") is not None
    await source.stop()
```

### 9.4 Live check with a real key

The fake server proves the client parses the documented format. It cannot prove what a given plan returns, so run this once with a real key:

```bash
cd backend && MASSIVE_API_KEY=your-key uv run python -c "
import asyncio
from app.market import PriceCache, start_market_data

async def main():
    cache = PriceCache()
    source = await start_market_data(cache, ['AAPL', 'MSFT'])
    print(source.name, cache.get_all())
    await source.stop()

asyncio.run(main())
"
```

Expect `massive` and two quotes. `simulator` means the key was rejected.

---

## 10. Configuration

| Setting | Where | Default | Notes |
|---|---|---|---|
| `MASSIVE_API_KEY` | Environment | empty | Set it to use Massive |
| `MASSIVE_POLL_INTERVAL` | Environment, **new** | `15` | Seconds. `PLAN.md` asks for this to be configurable. Add it to `.env.example` |
| `update_interval` | `SimulatorDataSource` | `0.5` | Seconds between ticks |
| `event_probability` | `SimulatorDataSource` | `0.001` | Per ticker, per tick |
| `seed` | `GBMSimulator` | `None` | For tests |
| `interval` | `_generate_events` | `0.5` | Seconds between cache checks |
| `HEARTBEAT_SECONDS` | `stream.py` | `15` | Idle time before a keep-alive |

No new dependencies are needed.

---

## 11. Implementation order

Each step leaves the test suite passing.

1. `tickers.py`, `models.py`, `cache.py`, `interface.py`
2. `simulator.py`
3. `massive_client.py`, together with the replacement `test_massive.py`
4. `factory.py`, `stream.py`, `__init__.py` and the two new test files
5. Update `backend/CLAUDE.md`, `MARKET_DATA_SUMMARY.md` and `.env.example`, and correct the free-tier note in `PLAN.md` §6
6. When the database layer exists: `main.py`, the watchlist routes and the Dockerfile command
