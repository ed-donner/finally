# Market Data Backend: Detailed Design

Implementation-ready design for `backend/app/market/`: one interface over two price sources (GBM simulator and Massive REST API), a shared price cache, and the SSE stream that feeds the frontend.

## 1. Status: read this first

A version of this subsystem already exists in `backend/app/market/`, and [MARKET_DATA_SUMMARY.md](MARKET_DATA_SUMMARY.md) calls it complete. The simulator path works. **The Massive path does not: it never delivers a price.** This design keeps the existing architecture and public API, and corrects the problems below. It supersedes `archive/MARKET_DATA_DESIGN.md`.

The module listings here are complete replacement files, not sketches. They have not been applied to `backend/` yet.

### Problems in the current code

Each was reproduced against the installed packages (`massive` 2.2.0, Python 3.12+).

| # | Problem | Effect | Fix |
|---|---|---|---|
| 1 | Passing `SnapshotMarketType.STOCKS` makes the client request `/v2/snapshot/locale/global/markets/SnapshotMarketType.STOCKS/tickers` | Every Massive poll hits a wrong URL | Pass `"stocks"` (§7) |
| 2 | Code reads `last_trade.timestamp`, but the attribute is `sip_timestamp`, in nanoseconds | Every snapshot is skipped with a warning | `extract_price` (§7) |
| 3 | The client's timeouts are never applied to requests | One stalled socket stops the poller for good | Set the pool timeout (§7) |
| 4 | The client retries a 429 three times | One poll spends 4 requests of quota | `retries=0` (§7) |
| 5 | A ticker removed during a poll is written back to the cache | Removed tickers reappear and go stale | Re-check after the await (§7) |
| 6 | No daily change: `change_percent` is tick-to-tick | The watchlist's "daily change %" (PLAN §10) cannot be shown | `prev_close` and `day_change*` (§3, §4) |
| 7 | Cache `version` does not change on removal | Clients keep showing a removed ticker until another price changes | Bump on removal (§4) |
| 8 | The simulator does not normalise tickers; Massive does | `aapl` and `AAPL` become two tickers | `normalize_ticker` in both (§3) |
| 9 | The SSE router is a module-level global | A second app or test keeps the first one's cache | Build it inside the factory (§8) |

Problems 1 and 2 passed the existing tests because those use `MagicMock` snapshots, which accept any attribute. The tests in §10 use the library's real models and a local HTTP server.

### Decision needed: the free Massive tier

PLAN.md §6 assumes the free tier can poll snapshots every 15 seconds. Massive's documentation lists stock snapshots as **not included** in the free Basic plan ([endpoint docs](https://massive.com/docs/rest/stocks/snapshots/full-market-snapshot)), and its [knowledge base](https://massive.com/knowledge-base/article/does-polygon-have-an-endpoint-that-returns-the-latest-trades-quotes-and-aggregates-in-one-request) says last-trade data only appears on plans that include trades. This has not been tested with a live key.

This design therefore:

- treats Massive as a paid-plan feature. A free key logs an error on each poll and yields no prices;
- falls back from last trade to minute, day and previous-day bars, so plans without trade data still work;
- does not silently switch to simulated prices, because users would mistake them for real ones.

**Recommendation:** accept this and update PLAN.md to tell free-tier users to leave `MASSIVE_API_KEY` empty. The alternative is end-of-day prices, which would not move during a session and would defeat the live terminal.

## 2. Architecture

```
MarketDataSource (ABC)
├── SimulatorDataSource   steps every 0.5s
└── MassiveDataSource     polls every 15s, sooner when a ticker is added
        │ writes
        ▼
    PriceCache  (latest price per ticker, thread-safe, versioned)
        │ reads
        ├── GET /api/stream/prices  (SSE)
        ├── portfolio valuation and snapshots
        ├── trade execution
        └── LLM context
```

Sources push into the cache on their own schedule and nothing downstream calls a source for a price. That keeps every consumer independent of which source is active and how often it updates.

| File | Contents | Change from current code |
|---|---|---|
| `models.py` | `PriceUpdate`, `normalize_ticker` | Daily change fields, normaliser |
| `cache.py` | `PriceCache` | `prev_close`, version on removal |
| `interface.py` | `MarketDataSource` | None |
| `seed_prices.py` | Simulator constants | None |
| `simulator.py` | `GBMSimulator`, `SimulatorDataSource` | Data source only; the maths is unchanged |
| `massive_client.py` | `extract_price`, `MassiveDataSource` | Largely rewritten |
| `factory.py` | `create_market_data_source` | Poll interval variable |
| `stream.py` | `create_stream_router` | Local router, heartbeat |
| `__init__.py` | Public exports | None |

Dependencies are unchanged: `fastapi`, `numpy` and `massive` are already in `pyproject.toml`.

## 3. Data model: `models.py`

`PriceUpdate` is the only type that leaves this layer. It carries two distinct changes:

- `change`, `change_percent`, `direction` compare with the **previous update** and drive the price flash.
- `day_change`, `day_change_percent` compare with `prev_close` and drive the "daily change %" column. They are `None` when no baseline is known.

Derived values are properties, so they cannot disagree with the prices.

```python
# backend/app/market/models.py
"""Data models for market data."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


def normalize_ticker(ticker: str) -> str:
    """Canonical form used for every cache key and tracked set."""
    return ticker.strip().upper()


@dataclass(frozen=True, slots=True)
class PriceUpdate:
    """Immutable snapshot of a single ticker's price at a point in time."""

    ticker: str
    price: float
    previous_price: float
    timestamp: float = field(default_factory=time.time)  # Unix seconds
    prev_close: float | None = None  # Baseline for the daily change

    @property
    def change(self) -> float:
        """Absolute change from the previous update (tick-to-tick)."""
        return round(self.price - self.previous_price, 4)

    @property
    def change_percent(self) -> float:
        """Percentage change from the previous update (tick-to-tick)."""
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
    def day_change(self) -> float | None:
        """Absolute change from prev_close, or None if there is no baseline."""
        if not self.prev_close:
            return None
        return round(self.price - self.prev_close, 4)

    @property
    def day_change_percent(self) -> float | None:
        """Percentage change from prev_close. This is the watchlist's 'daily change %'."""
        if not self.prev_close:
            return None
        return round((self.price - self.prev_close) / self.prev_close * 100, 4)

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
            "prev_close": self.prev_close,
            "day_change": self.day_change,
            "day_change_percent": self.day_change_percent,
        }
```

`normalize_ticker` only canonicalises. Rejecting invalid symbols belongs at the API boundary (§9).

## 4. Price cache: `cache.py`

```python
# backend/app/market/cache.py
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
        self._version: int = 0  # Monotonically increasing; bumped on every update and removal

    def update(
        self,
        ticker: str,
        price: float,
        timestamp: float | None = None,
        prev_close: float | None = None,
    ) -> PriceUpdate:
        """Record a new price for a ticker. Returns the created PriceUpdate.

        Automatically computes direction and change from the previous price.
        If this is the first update for the ticker, previous_price == price (direction='flat').
        prev_close is sticky: omit it and the last known value is kept.
        """
        with self._lock:
            ts = time.time() if timestamp is None else timestamp
            prev = self._prices.get(ticker)
            previous_price = prev.price if prev else price
            if prev_close is None and prev:
                prev_close = prev.prev_close

            update = PriceUpdate(
                ticker=ticker,
                price=round(price, 2),
                previous_price=round(previous_price, 2),
                timestamp=ts,
                prev_close=prev_close,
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
                self._version += 1  # So SSE clients see the ticker disappear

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

- **Lock:** a `threading.Lock` keeps the cache safe from any thread. Both sources currently write from the event loop, and the critical sections are too short to matter there.
- **Version:** lets the SSE loop skip sends when nothing was written, which matters when Massive writes only every 15 seconds.
- **Sticky `prev_close`:** the simulator sets it once and then passes only prices.
- **No history:** memory is bounded by the number of tickers. The frontend builds sparklines from the stream.

## 5. Unified interface: `interface.py`

```python
# backend/app/market/interface.py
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

Guarantees both implementations must meet, checked by `test_contract.py` (§10):

- Ticker arguments are normalised, and duplicates are ignored.
- After `remove_ticker` returns, the ticker is not written again unless it is re-added.
- A failed update is logged and retried on the next cycle. It never ends the background task.

One permitted difference: after `add_ticker`, the simulator has a price immediately, while Massive has one after a network round trip. Callers must handle a missing price (§9).

## 6. Simulator

### The model

Prices follow geometric Brownian motion:

```
S(t+dt) = S(t) * exp((mu - sigma²/2) * dt + sigma * sqrt(dt) * Z)
```

`dt` is 0.5 seconds as a fraction of a trading year: `0.5 / (252 * 6.5 * 3600) ≈ 8.48e-8`. For AAPL at $190 with `sigma = 0.22`, one tick has a standard deviation of about 1.2 cents, so prices visibly flicker without running away.

`Z` is correlated across tickers. Given a correlation matrix `C`, with `L = cholesky(C)`, multiplying independent normals by `L` gives draws with correlation `C`. Tech pairs use 0.6, finance pairs 0.5, and everything else, including TSLA, 0.3.

Each ticker also has a 0.1% chance per tick of a 2–5% jump. With ten tickers at two ticks per second, that is one roughly every 50 seconds.

### Constants: `seed_prices.py`

```python
# backend/app/market/seed_prices.py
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

### Engine and data source: `simulator.py`

`GBMSimulator` is synchronous maths with no I/O. `SimulatorDataSource` adapts it to the interface.

```python
# backend/app/market/simulator.py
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
        tickers = [normalize_ticker(t) for t in tickers]
        self._sim = GBMSimulator(
            tickers=tickers,
            event_probability=self._event_prob,
        )
        # Seed the cache with initial prices so SSE has data immediately
        for ticker in self._sim.get_tickers():
            self._seed_cache(ticker)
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
            self._seed_cache(ticker)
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
        """Publish the starting price, which doubles as the day's baseline."""
        price = self._sim.get_price(ticker)
        self._cache.update(ticker=ticker, price=price, prev_close=round(price, 2))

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

- The starting price is also `prev_close`, so the simulated "day" begins when the server starts or the ticker is added.
- Unknown tickers start between $50 and $300 with default parameters. The simulator accepts any well-formed symbol.
- Removing and re-adding a ticker resets its price. Position tracking (§9) prevents this for tickers the user holds.

## 7. Massive API

### Request and response

One call covers all tickers:

```
GET https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,MSFT
Authorization: Bearer <key>
```

The fields we use, in wire format, with the Python attribute the client maps each to:

```jsonc
{
  "status": "OK",
  "tickers": [{
    "ticker": "AAPL",
    "updated": 1675190399000000000,                      // .updated, ns
    "lastTrade": {"p": 190.5, "t": 1675190399000000000}, // .last_trade.price, .sip_timestamp, ns
    "min":       {"c": 190.4, "t": 1675190340000},       // .min.close, .timestamp, MILLIseconds
    "day":       {"c": 190.3},                           // .day.close
    "prevDay":   {"c": 189.0}                            // .prev_day.close
  }]
}
```

`archive/MASSIVE_API.md` shows different names, such as `day.previous_close` and `last_trade.timestamp`. Those do not exist on the client's stock snapshot models.

Snapshots are cleared at midnight Eastern and refill from around 4am, so `day` and `min` can be empty or zero overnight. `extract_price` treats zero as missing and ends at the previous close.

### Client: `massive_client.py`

```python
# backend/app/market/massive_client.py
"""Massive (Polygon.io) API client for real market data."""

from __future__ import annotations

import asyncio
import logging
import time

from massive import RESTClient
from massive.rest.models import TickerSnapshot

from .cache import PriceCache
from .interface import MarketDataSource
from .models import normalize_ticker

logger = logging.getLogger(__name__)


def extract_price(snap: TickerSnapshot) -> tuple[float, float] | None:
    """Return (price, unix_seconds) from the freshest usable field, or None.

    last_trade is absent on plans without trades, and min/day are zeroed between
    the nightly reset and the first trade, so fall through in order of freshness.
    Units differ: trade and `updated` stamps are nanoseconds, minute bars are ms.
    """
    updated = snap.updated / 1e9 if snap.updated else time.time()

    if snap.last_trade and snap.last_trade.price:
        stamp = snap.last_trade.sip_timestamp
        return snap.last_trade.price, stamp / 1e9 if stamp else updated
    if snap.min and snap.min.close:
        stamp = snap.min.timestamp
        return snap.min.close, stamp / 1e3 if stamp else updated
    for bar in (snap.day, snap.prev_day):
        if bar and bar.close:
            return bar.close, updated
    return None


class MassiveDataSource(MarketDataSource):
    """MarketDataSource backed by the Massive (Polygon.io) REST API.

    Polls GET /v2/snapshot/locale/us/markets/stocks/tickers for all tracked
    tickers in a single API call, then writes results to the PriceCache.
    Requires a plan that includes stock snapshots.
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
        self._wake = asyncio.Event()  # Set by add_ticker to poll early

    async def start(self, tickers: list[str]) -> None:
        # retries=0: the poll loop is the retry; built-in retries burn quota on a 429
        self._client = RESTClient(api_key=self._api_key, retries=0)
        # massive 2.2.0 builds client.timeout but never applies it to requests, so a
        # stalled socket would hang the poller forever. Apply it to the pool.
        self._client.client.connection_pool_kw["timeout"] = self._client.timeout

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

    async def _poll_loop(self) -> None:
        """Poll every interval, or sooner if a ticker was added."""
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self._interval)
            except TimeoutError:
                pass
            self._wake.clear()
            await self._poll_once()

    async def _poll_once(self) -> None:
        """Execute one poll cycle: fetch snapshots, update cache."""
        if not self._tickers or not self._client:
            return

        try:
            # RESTClient is synchronous, so keep it off the event loop
            snapshots = await asyncio.to_thread(self._fetch_snapshots, self.get_tickers())
        except Exception as e:
            # 401 (bad key), 403 (plan), 429 (rate limit), network. Next cycle retries.
            logger.error("Massive poll failed: %s", e)
            return

        updated = 0
        for snap in snapshots:
            # The ticker may have been removed while the request was in flight
            if snap.ticker not in self._tickers:
                continue
            result = extract_price(snap)
            if result is None:
                logger.warning("No usable price in snapshot for %s", snap.ticker)
                continue
            price, timestamp = result
            prev_close = snap.prev_day.close if snap.prev_day else None
            self._cache.update(snap.ticker, price, timestamp, prev_close or None)
            updated += 1
        logger.debug("Massive poll: updated %d/%d tickers", updated, len(self._tickers))

    def _fetch_snapshots(self, tickers: list[str]) -> list[TickerSnapshot]:
        """Synchronous call to the Massive REST API. Runs in a thread."""
        # Pass the plain string: SnapshotMarketType.STOCKS is formatted into the URL as
        # ".../locale/global/markets/SnapshotMarketType.STOCKS/...", which does not exist.
        return self._client.get_snapshot_all(market_type="stocks", tickers=tickers)
```

### Failure behaviour

| Failure | Result |
|---|---|
| Bad key (401) or plan without snapshots (403) | Error logged each poll and no prices. Fix the key or unset it, then restart |
| Rate limited (429) | Error logged. One request spent; retried next interval |
| Timeout or network error | Error logged after at most 10s per connect or read. Last prices stay in the cache |
| Unknown symbol | Absent from the response, so it never gets a price |
| Snapshot with no usable price | That ticker is skipped with a warning; the others proceed |

`start()` awaits the first poll so the first page load has prices. The timeout bounds how long an unreachable API can delay startup.

## 8. Factory and streaming

### `factory.py`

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


def create_market_data_source(price_cache: PriceCache) -> MarketDataSource:
    """Create the appropriate market data source based on environment variables.

    - MASSIVE_API_KEY set and non-empty → MassiveDataSource (real market data)
    - Otherwise → SimulatorDataSource (GBM simulation)

    Returns an unstarted source. Caller must await source.start(tickers).
    """
    api_key = os.environ.get("MASSIVE_API_KEY", "").strip()

    if api_key:
        interval = float(os.environ.get("MASSIVE_POLL_INTERVAL", "").strip() or 15.0)
        logger.info("Market data source: Massive API (real data)")
        return MassiveDataSource(api_key=api_key, price_cache=price_cache, poll_interval=interval)
    else:
        logger.info("Market data source: GBM Simulator")
        return SimulatorDataSource(price_cache=price_cache)
```

| Variable | Default | Meaning |
|---|---|---|
| `MASSIVE_API_KEY` | empty | Set to use Massive; empty uses the simulator |
| `MASSIVE_POLL_INTERVAL` | `15` | Seconds between polls. New and optional; an invalid value stops startup |

### `stream.py`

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
    changed. Sends a comment line when idle so proxies keep the socket open.
    Stops when the client disconnects.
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
                data = {t: update.to_dict() for t, update in price_cache.get_all().items()}
                yield f"data: {json.dumps(data)}\n\n"
            elif time.monotonic() - last_sent >= HEARTBEAT_SECONDS:
                last_sent = time.monotonic()
                yield ": keep-alive\n\n"

            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        logger.info("SSE stream cancelled for: %s", client_ip)
        raise
```

Each `data:` event holds **every** tracked ticker, so a client that reconnects is current after one message:

```
retry: 1000

data: {"AAPL": {"ticker": "AAPL", "price": 189.98, "previous_price": 189.99, "timestamp": 1798217461.84, "change": -0.01, "change_percent": -0.0053, "direction": "down", "prev_close": 190.0, "day_change": -0.02, "day_change_percent": -0.0105}, "GOOGL": {...}}

: keep-alive
```

Frontend usage:

```typescript
const source = new EventSource("/api/stream/prices");
source.onmessage = (event) => {
  const prices: Record<string, PriceUpdate> = JSON.parse(event.data);
  // Replace state rather than merging, so removed tickers disappear.
};
```

- Flash by comparing with the last price the client rendered. The stream samples the cache, so `previous_price` may be a tick the client never received.
- The stream can include held tickers that are not on the watchlist. Use `/api/watchlist` to decide which rows to show.

### `__init__.py`

```python
# backend/app/market/__init__.py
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
from .models import PriceUpdate
from .stream import create_stream_router

__all__ = [
    "PriceUpdate",
    "PriceCache",
    "MarketDataSource",
    "create_market_data_source",
    "create_stream_router",
]
```

## 9. Application integration

### Startup: `app/main.py`

This file does not exist yet. The market data parts are:

```python
# backend/app/main.py
"""FastAPI application: market data wiring."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.market import PriceCache, create_market_data_source, create_stream_router

STATIC_DIR = Path("static")


async def load_tracked_tickers() -> list[str]:
    """Watchlist plus open positions. Replace with the SQLite query in section 9."""
    return ["AAPL", "GOOGL", "MSFT", "AMZN", "TSLA", "NVDA", "META", "JPM", "V", "NFLX"]


def create_app() -> FastAPI:
    cache = PriceCache()
    source = create_market_data_source(cache)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await source.start(await load_tracked_tickers())
        yield
        await source.stop()

    app = FastAPI(title="FinAlly", lifespan=lifespan)
    app.state.price_cache = cache
    app.state.market_source = source

    app.include_router(create_stream_router(cache))
    # ... portfolio, watchlist, chat and health routers go here ...

    # Must be last: a mount at "/" swallows every route registered after it
    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


app = create_app()
```

The routers are registered in `create_app`, not in `lifespan` as the archived design had it. With the frontend mounted at `/`, a router added during startup comes after the mount and returns 404.

For local development, load the root `.env` explicitly; Docker uses `--env-file`:

```bash
cd backend && uv run --env-file ../.env uvicorn app.main:app --reload
```

### Which tickers to track

Track the **union of the watchlist and open positions**. Otherwise, un-watching a held ticker would leave the position with no price. At startup:

```sql
SELECT ticker FROM watchlist WHERE user_id = 'default'
UNION
SELECT ticker FROM positions WHERE user_id = 'default' AND quantity > 0;
```

| Event | Action after the database commit |
|---|---|
| Watchlist add | `await source.add_ticker(t)` |
| Watchlist remove | `await source.remove_ticker(t)`, only if there is no open position |
| Sell closes a position | `await source.remove_ticker(t)`, only if it is not on the watchlist |

Manual and LLM-initiated changes should go through the same service functions so these rules live in one place.

### Example routes

Illustrative: `db` stands for the persistence layer, which is not built yet.

```python
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, StringConstraints

Ticker = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z][A-Za-z0-9.\-]{0,9}$"),
]


class WatchlistAdd(BaseModel):
    ticker: Ticker


router = APIRouter(prefix="/api")


@router.post("/watchlist")
async def add_to_watchlist(body: WatchlistAdd, request: Request):
    db.add_watchlist(body.ticker)
    await request.app.state.market_source.add_ticker(body.ticker)
    update = request.app.state.price_cache.get(body.ticker)
    return {"ticker": body.ticker, "price": update.to_dict() if update else None}


@router.delete("/watchlist/{ticker}")
async def remove_from_watchlist(ticker: Ticker, request: Request):
    db.remove_watchlist(ticker)
    if not db.has_position(ticker):
        await request.app.state.market_source.remove_ticker(ticker)
    return {"ticker": ticker}


def require_price(request: Request, ticker: str) -> float:
    """Fill price for a trade. Never trade at a guessed price."""
    price = request.app.state.price_cache.get_price(ticker)
    if price is None:
        raise HTTPException(400, f"No price available for {ticker}. Add it to the watchlist first.")
    return price
```

When valuing a portfolio, a held ticker can briefly have no price under Massive. Fall back to `avg_cost` rather than counting the position as zero, which would put a false dip in the P&L chart.

## 10. Tests

Replace `test_massive.py`, and add `test_contract.py` and `test_stream.py`. The other existing test modules pass unchanged. The suite needs no API key or external network.

### `tests/market/test_massive.py`

```python
# backend/tests/market/test_massive.py
"""Tests for MassiveDataSource, using the client library's real models."""

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import pytest
from massive import RESTClient
from massive.rest.models import TickerSnapshot

from app.market.cache import PriceCache
from app.market.massive_client import MassiveDataSource, extract_price

NS = 1_675_190_399_000_000_000  # Nanoseconds, as sent by the API


def payload(ticker: str = "AAPL", **overrides) -> dict:
    """A ticker entry in the API's wire format."""
    return {
        "ticker": ticker,
        "updated": NS,
        "lastTrade": {"p": 190.5, "s": 100, "t": NS},
        "min": {"c": 190.4, "t": NS // 1_000_000},
        "day": {"c": 190.3},
        "prevDay": {"c": 189.0},
    } | overrides


def make_source(*tickers: str) -> MassiveDataSource:
    source = MassiveDataSource("test-key", PriceCache(), poll_interval=60.0)
    source._tickers = list(tickers)
    source._client = object()  # Satisfy the _poll_once guard
    return source


def snaps(*payloads: dict) -> list[TickerSnapshot]:
    return [TickerSnapshot.from_dict(p) for p in payloads]


@pytest.mark.parametrize(
    ("overrides", "price"),
    [
        ({}, 190.5),
        ({"lastTrade": {}}, 190.4),
        ({"lastTrade": {}, "min": {"c": 0, "t": 0}}, 190.3),
        ({"lastTrade": {}, "min": {}, "day": {"c": 0}}, 189.0),
    ],
)
def test_extract_price_fallbacks(overrides, price):
    snap = TickerSnapshot.from_dict(payload(**overrides))
    assert extract_price(snap) == (price, 1_675_190_399.0)


def test_extract_price_without_optional_sections():
    assert extract_price(TickerSnapshot.from_dict({"ticker": "AAPL"})) is None


async def test_poll_updates_cache():
    source = make_source("AAPL", "BAD")
    result = snaps(payload("AAPL"), {"ticker": "BAD"})
    with patch.object(source, "_fetch_snapshots", return_value=result):
        await source._poll_once()
    update = source._cache.get("AAPL")
    assert (update.price, update.timestamp, update.prev_close) == (190.5, 1_675_190_399.0, 189.0)
    assert update.day_change_percent == pytest.approx(0.7937)
    assert "BAD" not in source._cache


async def test_poll_failure_keeps_last_price():
    source = make_source("AAPL")
    source._cache.update("AAPL", 190.0)
    with patch.object(source, "_fetch_snapshots", side_effect=RuntimeError("429")):
        await source._poll_once()
    assert source._cache.get_price("AAPL") == 190.0


async def test_ticker_removed_mid_poll_stays_removed():
    source = make_source("AAPL")

    def slow(tickers):
        time.sleep(0.1)
        return snaps(payload())

    with patch.object(source, "_fetch_snapshots", side_effect=slow):
        poll = asyncio.create_task(source._poll_once())
        await asyncio.sleep(0.02)
        await source.remove_ticker("AAPL")
        await poll
    assert "AAPL" not in source._cache


async def test_lifecycle_and_early_poll_on_add():
    source = MassiveDataSource("test-key", PriceCache(), poll_interval=60.0)

    def fetch(tickers):
        return snaps(*(payload(t) for t in tickers))

    with patch.object(source, "_fetch_snapshots", side_effect=fetch):
        await source.start(["aapl"])
        assert "AAPL" in source._cache
        await source.add_ticker(" pypl ")
        await asyncio.sleep(0.1)
        assert "PYPL" in source._cache  # Well before the 60s interval
        await source.stop()
        await source.stop()


async def test_real_client_over_http():
    """Exercise the real RESTClient, URL and deserialiser against a local server."""
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            paths.append(self.path)
            body = json.dumps({"status": "OK", "tickers": [payload()]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    source = MassiveDataSource("test-key", PriceCache(), poll_interval=60.0)
    try:
        with patch(
            "app.market.massive_client.RESTClient",
            side_effect=lambda **kw: RESTClient(base=base, **kw),
        ):
            await source.start(["AAPL"])
        assert source._cache.get_price("AAPL") == 190.5
        assert paths[0].startswith("/v2/snapshot/locale/us/markets/stocks/tickers?")
        assert "tickers=AAPL" in paths[0]
    finally:
        await source.stop()
        server.shutdown()
        server.server_close()
```

### `tests/market/test_contract.py`

```python
# backend/tests/market/test_contract.py
"""Behaviour both data sources must share."""

from unittest.mock import patch

import pytest
from massive.rest.models import TickerSnapshot

from app.market import PriceCache
from app.market.massive_client import MassiveDataSource
from app.market.simulator import SimulatorDataSource


def fake_fetch(self, tickers):
    return [
        TickerSnapshot.from_dict({"ticker": t, "day": {"c": 10.0}, "prevDay": {"c": 9.0}})
        for t in tickers
    ]


@pytest.fixture(params=["simulator", "massive"])
async def source(request):
    cache = PriceCache()
    with patch.object(MassiveDataSource, "_fetch_snapshots", fake_fetch):
        src = (
            SimulatorDataSource(cache)
            if request.param == "simulator"
            else MassiveDataSource("test-key", cache)
        )
        await src.start([" aapl", "AAPL", "MSFT"])
        yield src
        await src.stop()


async def test_contract(source):
    cache = source._cache
    assert source.get_tickers() == ["AAPL", "MSFT"]
    assert cache.get("AAPL").day_change_percent is not None

    await source.add_ticker("aapl")
    assert source.get_tickers() == ["AAPL", "MSFT"]

    await source.remove_ticker("aapl")
    assert source.get_tickers() == ["MSFT"]
    assert "AAPL" not in cache

    await source.remove_ticker("NOPE")
    await source.stop()
    await source.stop()
```

### `tests/market/test_stream.py`

```python
# backend/tests/market/test_stream.py
"""Tests for the SSE generator and router."""

import json

from app.market import PriceCache, create_stream_router
from app.market.stream import _generate_events


class FakeRequest:
    client = None

    async def is_disconnected(self) -> bool:
        return False


def parse(event: str) -> dict:
    assert event.startswith("data: ") and event.endswith("\n\n")
    return json.loads(event[6:])


async def test_events_follow_updates_and_removals():
    cache = PriceCache()
    cache.update("AAPL", 190.0, prev_close=188.0)
    events = _generate_events(cache, FakeRequest(), interval=0.01)
    assert await anext(events) == "retry: 1000\n\n"
    assert parse(await anext(events))["AAPL"]["day_change"] == 2.0
    cache.remove("AAPL")
    assert parse(await anext(events)) == {}
    await events.aclose()


async def test_heartbeat_when_idle(monkeypatch):
    monkeypatch.setattr("app.market.stream.HEARTBEAT_SECONDS", 0.02)
    events = _generate_events(PriceCache(), FakeRequest(), interval=0.01)
    await anext(events)  # retry
    await anext(events)  # initial {}
    assert await anext(events) == ": keep-alive\n\n"
    await events.aclose()


def test_each_router_is_independent():
    create_stream_router(PriceCache())
    assert len(create_stream_router(PriceCache()).routes) == 1
```

```bash
cd backend
uv run --extra dev pytest
uv run --extra dev ruff check app tests
```

### What has been verified

The listings above were extracted from this document into a copy of `backend/`, where the full test suite and `ruff check` pass. The SSE endpoint was also run under uvicorn with a static mount at `/`. The timeout and 429 behaviour (problems 3 and 4) was reproduced against local servers.

Not verified: anything against the live Massive API. Before relying on it, run once with a real key and confirm that prices arrive and that `timestamp` is current.

## 11. Implementation order

1. `models.py`, `cache.py`, `simulator.py`, `stream.py`; run the existing tests.
2. `massive_client.py`, `factory.py` and the three test files.
3. Check against the live API with a paid key, if one is available.
4. Update PLAN.md (free tier, `MASSIVE_POLL_INTERVAL`), MARKET_DATA_SUMMARY.md and `backend/CLAUDE.md`.
5. `app/main.py` and the tracking rules in §9, with the database work.
