# Market Data Backend — Implementation Design

This is the build sheet for FinAlly's market data subsystem. It brings together
the three research and specification docs and turns them into code you can
drop in, module by module:

| Doc | What it decides |
|---|---|
| `MARKET_INTERFACE.md` | The contract: `PriceUpdate`, `PriceCache`, `MarketDataSource`, factory, SSE, tracked set |
| `MARKET_SIMULATOR.md` | The GBM model, correlation, shocks, seeding, determinism |
| `MASSIVE_API.md` | The upstream API, plan entitlements, client behaviour, error classes |

Where this doc and those three disagree, **those docs win**. This one only
adds code. Each section starts with the decisions it implements, then gives the
full module source. The checklists in `MARKET_INTERFACE.md` §13 and
`MARKET_SIMULATOR.md` §11 are all covered here. §13 below maps each item to the
code.

Status: `backend/app/market/` already exists (73 passing tests). The code here
is the **target** version of each file. Replacing the current file with it
applies every fix those docs call for. The one defect that matters most is that
the Massive poller **never writes a price against the real API**
(`MASSIVE_API.md` §9), so a Massive key currently yields an empty terminal.

The `massive` client facts used below were checked against the installed
`massive` package in `backend/.venv` (2026-11-28):

- `RESTClient.__init__(api_key, connect_timeout, read_timeout, num_pools, retries=3, …)`
- `get_snapshot_all(market_type, tickers=…)`, `get_snapshot_ticker(market_type, ticker)`
  and `get_grouped_daily_aggs(date, adjusted=…)`
- `TickerSnapshot.from_dict(...)` produces `.last_trade.sip_timestamp` in ns and
  `.prev_day.timestamp` in ms. `GroupedDailyAgg` has `.ticker` and `.close`.

---

## Contents

1. [File layout & dependencies](#1-file-layout--dependencies)
2. [Data model — `models.py`](#2-data-model--modelspy)
3. [Price cache — `cache.py`](#3-price-cache--cachepy)
4. [The contract — `interface.py`](#4-the-contract--interfacepy)
5. [Seed data — `seed_prices.py`](#5-seed-data--seed_pricespy)
6. [Simulator — `simulator.py`](#6-simulator--simulatorpy)
7. [Massive source — `massive_client.py`](#7-massive-source--massive_clientpy)
8. [Factory — `factory.py`](#8-factory--factorypy)
9. [SSE — `stream.py`](#9-sse--streampy)
10. [Package root — `__init__.py`](#10-package-root--__init__py)
11. [App integration: lifespan, tracked set, routes](#11-app-integration-lifespan-tracked-set-routes)
12. [Tests](#12-tests)
13. [Checklist → code map](#13-checklist--code-map)
14. [Worked scenarios](#14-worked-scenarios)

---

## 1. File layout & dependencies

```
backend/
├── app/
│   ├── market/                    # self-contained; knows nothing about the DB
│   │   ├── __init__.py            # public surface (§10)
│   │   ├── models.py              # PriceUpdate
│   │   ├── cache.py               # PriceCache
│   │   ├── interface.py           # MarketDataSource ABC, SourceStatus, normalize_ticker
│   │   ├── seed_prices.py         # tuning tables + seed_price_for()
│   │   ├── simulator.py           # GBMSimulator (math) + SimulatorDataSource (adapter)
│   │   ├── massive_client.py      # MassiveDataSource + parsing/classification helpers
│   │   ├── factory.py             # create_market_data_source()
│   │   └── stream.py              # create_stream_router() → GET /api/stream/prices
│   ├── market_tracking.py         # sync_tracked_tickers(): watchlist ∪ positions (app layer)
│   └── main.py                    # FastAPI app + lifespan (§11)
└── tests/market/
    ├── fakes.py                   # FakeRESTClient built on real massive models
    ├── test_models.py  test_cache.py  test_simulator.py  test_simulator_source.py
    ├── test_massive.py test_factory.py test_stream.py
    └── test_conformance.py        # one contract suite, both sources
```

**Dependency rule:** `app.market` imports only the stdlib, `numpy`, `massive`
and `fastapi`. It never imports from the app layer. The app layer owns the DB
and decides *which* tickers are tracked. The market layer decides *how* to
price them.

`pyproject.toml` needs no new runtime dependencies. For the SSE test, add
`httpx` to the `dev` extra (FastAPI's `TestClient` / `ASGITransport` uses it):

```toml
[project.optional-dependencies]
dev = ["pytest>=8.3.0", "pytest-asyncio>=0.24.0", "pytest-cov>=5.0.0",
       "ruff>=0.7.0", "httpx>=0.27.0"]
```

---

## 2. Data model — `models.py`

Decisions (`MARKET_INTERFACE.md` §3):

- `PriceUpdate` is frozen, so readers never need a lock.
- There are **two baselines**. `previous_price` is the previous tick and drives
  the flash. `reference_price` is the previous session close and drives the
  "daily change %" column.
- `day_change*` is `None` when the reference isn't known. It's never `0`.
- `timestamp` is always Unix seconds.

```python
"""Data models for market data."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Literal

Direction = Literal["up", "down", "flat"]


@dataclass(frozen=True, slots=True)
class PriceUpdate:
    """Immutable snapshot of one ticker's price at a point in time."""

    ticker: str
    price: float
    previous_price: float                          # previous *tick*
    timestamp: float = field(default_factory=time.time)   # Unix seconds
    reference_price: float | None = None           # previous session close

    # --- tick-over-tick (drives the green/red flash) ---

    @property
    def change(self) -> float:
        return round(self.price - self.previous_price, 4)

    @property
    def change_percent(self) -> float:
        if self.previous_price == 0:
            return 0.0
        return round((self.price - self.previous_price) / self.previous_price * 100, 4)

    @property
    def direction(self) -> Direction:
        if self.price > self.previous_price:
            return "up"
        if self.price < self.previous_price:
            return "down"
        return "flat"

    # --- vs. previous session close (drives "daily change %") ---

    @property
    def day_change(self) -> float | None:
        if not self.reference_price:
            return None
        return round(self.price - self.reference_price, 4)

    @property
    def day_change_percent(self) -> float | None:
        if not self.reference_price:
            return None
        return round((self.price - self.reference_price) / self.reference_price * 100, 2)

    def to_dict(self) -> dict:
        """JSON-ready; this exact shape goes over SSE and into REST responses."""
        return {
            "ticker": self.ticker,
            "price": self.price,
            "previous_price": self.previous_price,
            "timestamp": self.timestamp,
            "reference_price": self.reference_price,
            "change": self.change,
            "change_percent": self.change_percent,
            "direction": self.direction,
            "day_change": self.day_change,
            "day_change_percent": self.day_change_percent,
        }
```

Example:

```python
>>> u = PriceUpdate("AAPL", 190.52, 190.49, 1764331200.5, reference_price=189.10)
>>> u.direction, u.change, u.day_change, u.day_change_percent
('up', 0.03, 1.42, 0.75)
>>> PriceUpdate("PYPL", 64.10, 64.10).day_change_percent is None
True
```

---

## 3. Price cache — `cache.py`

Decisions (`MARKET_INTERFACE.md` §4):

- `update(..., reference_price=None)` **keeps the prior entry's reference**. A
  producer sets it once, and later ticks don't need to repeat it.
- The first update for a ticker has `previous_price == price`, so it's flat and
  doesn't flash.
- **The cache rounds to 2dp.** Producers don't.
- `version` is bumped on `update()` **and** on `remove()`, so the SSE stream
  drops a removed ticker on its next 500ms check.
- `version` is read under the lock, so the cache is also correct on no-GIL
  builds (archive review §3.4).

```python
"""Thread-safe in-memory price cache — the only meeting point of producers and consumers."""

from __future__ import annotations

import time
from threading import Lock

from .models import PriceUpdate


class PriceCache:
    """Latest price per ticker.

    Writers: exactly one MarketDataSource. Readers: SSE, portfolio valuation,
    trade fills, LLM context. Every method is a few dict ops under one lock;
    none can block on I/O or raise for a missing ticker.
    """

    def __init__(self) -> None:
        self._prices: dict[str, PriceUpdate] = {}
        self._lock = Lock()
        self._version = 0

    def update(
        self,
        ticker: str,
        price: float,
        *,
        timestamp: float | None = None,
        reference_price: float | None = None,
    ) -> PriceUpdate:
        with self._lock:
            prev = self._prices.get(ticker)
            ref = reference_price if reference_price is not None else (
                prev.reference_price if prev else None
            )
            update = PriceUpdate(
                ticker=ticker,
                price=round(price, 2),
                previous_price=prev.price if prev else round(price, 2),
                timestamp=timestamp if timestamp is not None else time.time(),
                reference_price=round(ref, 2) if ref is not None else None,
            )
            self._prices[ticker] = update
            self._version += 1
            return update

    def get(self, ticker: str) -> PriceUpdate | None:
        with self._lock:
            return self._prices.get(ticker)

    def get_price(self, ticker: str) -> float | None:
        update = self.get(ticker)
        return update.price if update else None

    def get_all(self) -> dict[str, PriceUpdate]:
        with self._lock:
            return dict(self._prices)

    def remove(self, ticker: str) -> None:
        with self._lock:
            if self._prices.pop(ticker, None) is not None:
                self._version += 1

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

`remove()` only bumps the version when something was actually removed, so
an idempotent second `remove()` doesn't wake every SSE client for nothing.

Usage:

```python
cache = PriceCache()
cache.update("AAPL", 190.004, reference_price=189.1)   # price 190.0, flat, ref 189.1
u = cache.update("AAPL", 190.52)                       # ref kept → 189.1
assert (u.previous_price, u.direction, u.reference_price) == (190.0, "up", 189.1)
v = cache.version; cache.remove("AAPL"); assert cache.version == v + 1
```

---

## 4. The contract — `interface.py`

Decisions (`MARKET_INTERFACE.md` §5):

- **Sources normalize tickers themselves** (`strip().upper()`), so the two
  implementations agree whatever the caller passes.
- `set_tickers` and `validate_ticker` are concrete defaults, overridable.
- `status()` is synchronous and cheap. It feeds `/api/health` and the header badge.

```python
"""Abstract interface every market data source implements."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

TICKER_RE = re.compile(r"[A-Z][A-Z0-9.\-]{0,9}")      # AAPL, BRK.B, BF-B


def normalize_ticker(ticker: str) -> str:
    return ticker.strip().upper()


def is_well_formed(ticker: str) -> bool:
    return TICKER_RE.fullmatch(normalize_ticker(ticker)) is not None


@dataclass(frozen=True)
class SourceStatus:
    source: Literal["simulator", "massive"]
    mode: Literal["simulated", "realtime", "delayed", "eod", "starting"]
    healthy: bool
    last_update: float | None      # Unix seconds of last successful cache write
    detail: str = ""


class MarketDataSource(ABC):
    """Producers push into a PriceCache on their own schedule.

    Nothing downstream asks a source for a price — it reads the cache. App code
    talks to the source only to say *which* tickers to track (set_tickers /
    add_ticker / remove_ticker) and to validate a user-typed symbol.

        source = create_market_data_source(cache)
        await source.start(["AAPL", "GOOGL"])     # cache populated on return
        await source.set_tickers({"AAPL", "PYPL"})
        await source.stop()
    """

    @abstractmethod
    async def start(self, tickers: Iterable[str]) -> None:
        """Normalize; price everything it can *before returning*; launch the task. Once."""

    @abstractmethod
    async def stop(self) -> None:
        """Cancel + await the task. Idempotent; safe without start(). No writes after."""

    @abstractmethod
    async def add_ticker(self, ticker: str) -> None:
        """Normalize. Idempotent. Price as soon as the source can."""

    @abstractmethod
    async def remove_ticker(self, ticker: str) -> None:
        """Normalize. Idempotent. Must call cache.remove(ticker)."""

    @abstractmethod
    def get_tickers(self) -> list[str]:
        """Sorted copy of the tracked set."""

    @abstractmethod
    def status(self) -> SourceStatus: ...

    async def set_tickers(self, tickers: Iterable[str]) -> None:
        """Reconcile the tracked set to exactly `tickers`."""
        want = {normalize_ticker(t) for t in tickers if t and t.strip()}
        have = set(self.get_tickers())
        for t in sorted(want - have):
            await self.add_ticker(t)
        for t in sorted(have - want):
            await self.remove_ticker(t)

    async def validate_ticker(self, ticker: str) -> bool:
        """Can this source price `ticker`? Never raises. Default: well-formed."""
        return is_well_formed(ticker)
```

`status()` is abstract rather than defaulted. A source that forgets it should
fail at instantiation, not at the first health check.

---

## 5. Seed data — `seed_prices.py`

Decisions (`MARKET_SIMULATOR.md` §3, §5):

- Unknown tickers get a **deterministic** seed price via `crc32`, never
  `random.uniform`. The random version produced a fake −68% P&L after a restart.
- The correlation constants must satisfy `0 ≤ CROSS ≤ INTRA_g < 1`, with each
  ticker in at most one group. That keeps `C` positive definite for any ticker
  mix. TSLA is deliberately in **no** group, so it correlates at `CROSS` with
  everything. That gives the same behaviour as the old special case with
  nothing to special-case.

```python
"""Tuning tables for the market simulator. Math lives in simulator.py."""

from __future__ import annotations

import zlib

SEED_PRICES: dict[str, float] = {
    "AAPL": 190.00, "GOOGL": 175.00, "MSFT": 420.00, "AMZN": 185.00, "TSLA": 250.00,
    "NVDA": 800.00, "META": 500.00, "JPM": 195.00, "V": 280.00, "NFLX": 600.00,
}

# sigma = annualized volatility (the main visual dial); mu = annualized drift
TICKER_PARAMS: dict[str, dict[str, float]] = {
    "AAPL": {"sigma": 0.22, "mu": 0.05}, "GOOGL": {"sigma": 0.25, "mu": 0.05},
    "MSFT": {"sigma": 0.20, "mu": 0.05}, "AMZN":  {"sigma": 0.28, "mu": 0.05},
    "TSLA": {"sigma": 0.50, "mu": 0.03}, "NVDA":  {"sigma": 0.40, "mu": 0.08},
    "META": {"sigma": 0.30, "mu": 0.05}, "JPM":   {"sigma": 0.18, "mu": 0.04},
    "V":    {"sigma": 0.17, "mu": 0.04}, "NFLX":  {"sigma": 0.35, "mu": 0.05},
}
DEFAULT_PARAMS: dict[str, float] = {"sigma": 0.25, "mu": 0.05}

# Each ticker in at most one group. TSLA intentionally ungrouped ("does its own thing").
CORRELATION_GROUPS: dict[str, frozenset[str]] = {
    "tech": frozenset({"AAPL", "GOOGL", "MSFT", "AMZN", "META", "NVDA", "NFLX"}),
    "finance": frozenset({"JPM", "V"}),
}
INTRA_GROUP_CORR: dict[str, float] = {"tech": 0.6, "finance": 0.5}
CROSS_GROUP_CORR = 0.3      # any pair not in the same group, incl. unknown tickers

# Invariant (keeps the correlation matrix positive definite for ANY ticker mix):
assert 0.0 <= CROSS_GROUP_CORR <= min(INTRA_GROUP_CORR.values()) < 1.0
assert sum(len(g) for g in CORRELATION_GROUPS.values()) == len(
    frozenset().union(*CORRELATION_GROUPS.values())
), "a ticker may belong to at most one correlation group"

_GROUP_OF: dict[str, str] = {t: g for g, members in CORRELATION_GROUPS.items() for t in members}


def group_of(ticker: str) -> str | None:
    return _GROUP_OF.get(ticker)


def params_for(ticker: str) -> dict[str, float]:
    return dict(TICKER_PARAMS.get(ticker, DEFAULT_PARAMS))


def seed_price_for(ticker: str) -> float:
    """Known seed, else a price derived from the symbol: stable across processes."""
    if ticker in SEED_PRICES:
        return SEED_PRICES[ticker]
    # crc32 is stable across runs (builtin hash() is salted per process)
    return round(50.0 + (zlib.crc32(ticker.encode()) % 25_000) / 100, 2)   # $50.00–$299.99
```

Module-level `assert`s run on import, so a bad edit to the constants fails
the test suite immediately rather than on the first `cholesky()`. The current
names `INTRA_TECH_CORR`, `INTRA_FINANCE_CORR` and `TSLA_CORR` are replaced
by `INTRA_GROUP_CORR`, so update `test_simulator.py` imports.

---

## 6. Simulator — `simulator.py`

Decisions (`MARKET_SIMULATOR.md` §2–§6):

- The simulator uses **exact-discretization GBM** with `dt = 0.5 / 5,896,800`,
  so simulated time equals wall-clock time.
- Correlated draws use `L = cholesky(C)`. If `LinAlgError` is raised, it falls
  back to independent draws. The invariant makes this unreachable, but the
  fallback is kept as insurance.
- Shocks: `p = 0.001` per ticker per tick, a 2–5% move up or down, applied
  after the GBM step and **uncorrelated**.
- **There's one injected `np.random.Generator`.** There are no global RNGs, and
  `seed=` makes the output reproducible.
- Internal prices keep **full precision**. Only `step()`'s output is rounded.
- The start-price priority is `initial_prices`, then `SEED_PRICES`, then
  `seed_price_for`.
- The `try` sits **inside** the `while`, so one bad step never kills the loop.

### 6.1 `GBMSimulator`: pure math

```python
"""GBM market simulator: pure model (GBMSimulator) + async adapter (SimulatorDataSource)."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Iterable, Mapping

import numpy as np

from .cache import PriceCache
from .interface import MarketDataSource, SourceStatus, normalize_ticker
from .seed_prices import CROSS_GROUP_CORR, INTRA_GROUP_CORR, group_of, params_for, seed_price_for

logger = logging.getLogger(__name__)


class GBMSimulator:
    """Correlated Geometric Brownian Motion over a dynamic ticker set.

        S(t+dt) = S(t) · exp((μ − σ²/2)·dt + σ·√dt·Z),   Z = L·Z_ind,  C = L·Lᵀ

    No asyncio, no cache, no I/O — deterministic given `rng`.
    """

    TRADING_SECONDS_PER_YEAR = 252 * 6.5 * 3600          # 5,896,800
    DEFAULT_DT = 0.5 / TRADING_SECONDS_PER_YEAR          # ≈ 8.48e-8 → sim time == wall time

    def __init__(
        self,
        tickers: Iterable[str] = (),
        *,
        dt: float = DEFAULT_DT,
        event_probability: float = 0.001,
        initial_prices: Mapping[str, float] | None = None,
        rng: np.random.Generator | None = None,
    ) -> None:
        self._dt = dt
        self._sqrt_dt = math.sqrt(dt)
        self._event_prob = event_probability
        self._initial = {normalize_ticker(k): v for k, v in (initial_prices or {}).items() if v > 0}
        self._rng = rng if rng is not None else np.random.default_rng()

        self._tickers: list[str] = []          # order defines matrix rows
        self._prices: dict[str, float] = {}    # FULL precision — never round state
        self._params: dict[str, dict[str, float]] = {}
        self._cholesky: np.ndarray | None = None

        for t in tickers:
            self._add_ticker_internal(t)
        self._rebuild_cholesky()

    # --- public ---------------------------------------------------------------

    def step(self) -> dict[str, float]:
        """Advance one tick. Returns {ticker: price rounded to 2dp}. Hot path (every 500ms)."""
        n = len(self._tickers)
        if n == 0:
            return {}
        z = self._rng.standard_normal(n)
        if self._cholesky is not None:
            z = self._cholesky @ z

        out: dict[str, float] = {}
        for i, t in enumerate(self._tickers):
            mu, sigma = self._params[t]["mu"], self._params[t]["sigma"]
            self._prices[t] *= math.exp((mu - 0.5 * sigma * sigma) * self._dt
                                        + sigma * self._sqrt_dt * z[i])
            if self._rng.random() < self._event_prob:
                magnitude = self._rng.uniform(0.02, 0.05)
                sign = 1.0 if self._rng.random() < 0.5 else -1.0
                self._prices[t] *= 1.0 + sign * magnitude
                logger.debug("Shock on %s: %+.1f%%", t, sign * magnitude * 100)
            out[t] = round(self._prices[t], 2)
        return out

    def add_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        if ticker in self._prices:
            return
        self._add_ticker_internal(ticker)
        self._rebuild_cholesky()

    def remove_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        if ticker not in self._prices:
            return
        self._tickers.remove(ticker)
        del self._prices[ticker], self._params[ticker]
        self._rebuild_cholesky()

    def get_price(self, ticker: str) -> float | None:
        p = self._prices.get(normalize_ticker(ticker))
        return round(p, 2) if p is not None else None

    def get_tickers(self) -> list[str]:
        return sorted(self._tickers)

    # --- internals ------------------------------------------------------------

    def _add_ticker_internal(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        if not ticker or ticker in self._prices:
            return
        self._tickers.append(ticker)
        self._prices[ticker] = self._initial.get(ticker) or seed_price_for(ticker)
        self._params[ticker] = params_for(ticker)

    def _rebuild_cholesky(self) -> None:
        """O(n³), only on add/remove; n < 100 so negligible."""
        n = len(self._tickers)
        if n <= 1:
            self._cholesky = None
            return
        corr = np.eye(n)
        for i in range(n):
            for j in range(i + 1, n):
                corr[i, j] = corr[j, i] = self._pairwise_correlation(
                    self._tickers[i], self._tickers[j])
        try:
            self._cholesky = np.linalg.cholesky(corr)
        except np.linalg.LinAlgError:          # unreachable while seed_prices invariant holds
            logger.error("Correlation matrix not positive definite; using independent draws")
            self._cholesky = None

    @staticmethod
    def _pairwise_correlation(a: str, b: str) -> float:
        ga, gb = group_of(a), group_of(b)
        if ga is not None and ga == gb:
            return INTRA_GROUP_CORR[ga]
        return CROSS_GROUP_CORR
```

Note that `get_tickers()` returns **sorted** for the contract, while `_tickers`
keeps insertion order because it defines the matrix layout. These are two
different things, so don't "simplify" one into the other.

### 6.2 `SimulatorDataSource`: async adapter

```python
class SimulatorDataSource(MarketDataSource):
    """Ticks GBMSimulator every `update_interval` seconds into the PriceCache."""

    def __init__(
        self,
        price_cache: PriceCache,
        update_interval: float = 0.5,
        event_probability: float = 0.001,
        initial_prices: Mapping[str, float] | None = None,
        seed: int | None = None,
        dt: float | None = None,
    ) -> None:
        self._cache = price_cache
        self._interval = update_interval
        # Keep sim time == wall time if someone changes the tick rate (MARKET_SIMULATOR.md §9)
        dt = dt if dt is not None else update_interval / GBMSimulator.TRADING_SECONDS_PER_YEAR
        self._sim = GBMSimulator(
            dt=dt,
            event_probability=event_probability,
            initial_prices=initial_prices,
            rng=np.random.default_rng(seed),
        )
        self._reference: dict[str, float] = {}       # session-open price per ticker
        self._task: asyncio.Task | None = None
        self._stopped = False
        self._last_update: float | None = None

    async def start(self, tickers: Iterable[str]) -> None:
        for t in tickers:
            self._track(normalize_ticker(t))          # cache populated before we return
        self._task = asyncio.create_task(self._run_loop(), name="simulator-loop")
        logger.info("Simulator started: %d tickers", len(self._sim.get_tickers()))

    async def stop(self) -> None:
        self._stopped = True
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def add_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        if ticker and ticker not in self._reference:
            self._track(ticker)
            logger.info("Simulator: added %s", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        self._sim.remove_ticker(ticker)
        self._reference.pop(ticker, None)
        self._cache.remove(ticker)

    def get_tickers(self) -> list[str]:
        return self._sim.get_tickers()

    def status(self) -> SourceStatus:
        return SourceStatus("simulator", "simulated", healthy=True,
                            last_update=self._last_update)

    # --- internals ---

    def _track(self, ticker: str) -> None:
        """Add to the model and write the first cache entry, carrying reference_price."""
        if not ticker:
            return
        self._sim.add_ticker(ticker)
        price = self._sim.get_price(ticker)
        if price is None or self._stopped:
            return
        self._reference[ticker] = price
        self._cache.update(ticker, price, reference_price=price)
        self._last_update = time.time()

    async def _run_loop(self) -> None:
        while True:
            try:
                for ticker, price in self._sim.step().items():
                    self._cache.update(ticker, price)    # reference kept by cache
                self._last_update = time.time()
            except Exception:
                logger.exception("Simulator step failed; continuing")
            await asyncio.sleep(self._interval)
```

Why the `GBMSimulator` is built in `__init__` rather than in `start()`: the
source always has a model, so `add_ticker` before `start` works too, and
`get_tickers` never has to check for `None`. That removes the
`if self._sim:` branches in the current code.

Example: a deterministic run for tests or a demo:

```python
cache = PriceCache()
src = SimulatorDataSource(cache, seed=42, initial_prices={"AAPL": 201.37})
await src.start(["aapl ", "pypl"])
assert src.get_tickers() == ["AAPL", "PYPL"]
assert cache.get("AAPL").price == 201.37 and cache.get("AAPL").day_change == 0.0
assert cache.get("PYPL").price == seed_price_for("PYPL")    # same value every run
```

---

## 7. Massive source — `massive_client.py`

Decisions (`MASSIVE_API.md` §3–§10, `MARKET_INTERFACE.md` §6):

| Concern | Choice |
|---|---|
| Tier detection | `start()` probes the snapshot once. A 403 means **EOD mode**, a 401 means **unhealthy** with no task, and anything else means snapshot mode (the loop will retry). |
| Snapshot mode | One `get_snapshot_all(STOCKS, tickers=[…])` per `poll_interval` (default 15s, minimum 2s) |
| EOD mode | One `get_grouped_daily_aggs(date)` walk-back gives the **whole-market** close map, refreshed every `eod_refresh` (1h). The prior session's closes supply `reference_price`. |
| Client | `RESTClient(api_key, retries=0, connect_timeout=5, read_timeout=10)`. The loop is the retry. |
| Blocking | Every client call goes through `asyncio.to_thread`. The fetch and parse both run in the thread. |
| Price field | `last_trade.price → min.close → day.close → prev_day.close`, skipping `None` and `0` |
| Timestamps | Normalized to seconds by magnitude (ns, µs, ms or s) |
| Errors | `auth` stops the source. `entitlement` switches to EOD. `rate_limit` doubles the delay (max 60s). `transient` retries next interval. 5 failures in a row mark it unhealthy. |
| Add while polling | In snapshot mode, setting a wake event triggers an immediate poll and resets the timer. In EOD mode the ticker is priced instantly from the map, with zero requests. |
| Remove mid-flight | Results for tickers no longer tracked are dropped, so nothing gets resurrected |

### 7.1 Boundary helpers (pure, unit-testable)

```python
"""Massive (formerly Polygon.io) REST poller for real market data."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Literal

from massive import RESTClient
from massive.exceptions import BadResponse
from massive.rest.models import SnapshotMarketType

from .cache import PriceCache
from .interface import MarketDataSource, SourceStatus, is_well_formed, normalize_ticker

logger = logging.getLogger(__name__)

ErrorKind = Literal["auth", "entitlement", "rate_limit", "not_found", "transient"]
Row = tuple[float, float | None, float | None]       # (price, unix_seconds, reference_price)


def to_unix_seconds(raw: int | float | None) -> float | None:
    """Massive mixes ns (SIP times), ms (bars) and s. Normalize by magnitude."""
    if not raw:
        return None
    raw = float(raw)
    if raw >= 1e17:
        return raw / 1e9     # ns
    if raw >= 1e14:
        return raw / 1e6     # µs
    if raw >= 1e11:
        return raw / 1e3     # ms
    return raw               # s


def classify(exc: BaseException) -> ErrorKind:
    """BadResponse carries only the body text; urllib3 MaxRetryError carries the status in text."""
    text = str(exc)
    low = text.lower()
    if isinstance(exc, BadResponse):
        try:
            body = json.loads(text)
        except ValueError:
            body = {}
        status = str(body.get("status", "")).upper() if isinstance(body, dict) else ""
        if status == "NOT_AUTHORIZED" or "not entitled" in low:
            return "entitlement"
        if "api key" in low:
            return "auth"
        if status == "NOT_FOUND" or "not found" in low:
            return "not_found"
    if "429" in text or "too many" in low:
        return "rate_limit"
    return "transient"


def price_from_snapshot(snap) -> Row | None:
    """Best current price from a TickerSnapshot. Never raises."""
    prev = snap.prev_day
    ref = prev.close if prev is not None and prev.close else None
    lt = snap.last_trade
    if lt is not None and lt.price:
        return lt.price, to_unix_seconds(lt.sip_timestamp), ref    # sip_timestamp is ns
    for bar in (snap.min, snap.day, prev):
        if bar is not None and bar.close:      # skips None AND post-3:30am-ET 0.0
            return bar.close, to_unix_seconds(bar.timestamp), ref
    return None
```

`classify` adds a `not_found` kind to the `MASSIVE_API.md` §7 version, for
`validate_ticker`. Everything else matches that classification exactly.

### 7.2 The source

```python
class MassiveDataSource(MarketDataSource):
    MAX_BACKOFF = 60.0
    UNHEALTHY_AFTER = 5            # consecutive failures
    EOD_LOOKBACK_DAYS = 5          # covers a holiday next to a weekend
    EOD_SPACING = 13.0             # seconds between EOD-mode requests (free tier: 5/min)

    def __init__(
        self,
        api_key: str,
        price_cache: PriceCache,
        poll_interval: float = 15.0,
        eod_refresh: float = 3600.0,
        realtime: bool = False,
        client: RESTClient | None = None,          # injected in tests
    ) -> None:
        self._api_key = api_key
        self._cache = price_cache
        self._interval = max(2.0, poll_interval)
        self._eod_refresh = eod_refresh
        self._realtime = realtime
        self._client = client

        self._tickers: set[str] = set()
        self._mode: Literal["starting", "snapshot", "eod"] = "starting"
        self._delay = self._interval
        self._failures = 0
        self._healthy = True
        self._detail = ""
        self._last_update: float | None = None

        # EOD mode state
        self._session: date | None = None
        self._closes: dict[str, float] = {}         # whole market, latest session
        self._ref_closes: dict[str, float] = {}     # whole market, session before
        self._ref_pending = False

        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._stopped = False

    # --- lifecycle ------------------------------------------------------------

    async def start(self, tickers: Iterable[str]) -> None:
        self._tickers = {normalize_ticker(t) for t in tickers if t and t.strip()}
        if self._client is None:
            self._client = RESTClient(api_key=self._api_key, retries=0,
                                      connect_timeout=5.0, read_timeout=10.0)
        try:
            await self._poll_snapshot()
            self._mode = "snapshot"
        except Exception as exc:
            kind = classify(exc)
            if kind == "auth":
                self._mark_auth_failed(exc)
                return                                   # no task: retrying can't fix a bad key
            if kind == "entitlement":
                await self._enter_eod_mode()
            else:
                self._mode = "snapshot"                  # loop will retry
                self._on_error(exc)
        self._task = asyncio.create_task(self._run(), name="massive-poller")
        logger.info("Massive source started: mode=%s, %d tickers", self._mode, len(self._tickers))

    async def stop(self) -> None:
        self._stopped = True
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    # --- tracked set ----------------------------------------------------------

    async def add_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        if not ticker or ticker in self._tickers:
            return
        self._tickers.add(ticker)
        if self._mode == "eod":
            self._write_eod(ticker)                      # instant, zero requests
        elif self._task is not None:
            self._wake.set()                             # poll now; timer resets

    async def remove_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        self._tickers.discard(ticker)
        self._cache.remove(ticker)

    def get_tickers(self) -> list[str]:
        return sorted(self._tickers)

    async def validate_ticker(self, ticker: str) -> bool:
        ticker = normalize_ticker(ticker)
        if not is_well_formed(ticker):
            return False
        if self._mode == "eod":
            return ticker in self._closes if self._closes else True
        if self._client is None or not self._healthy:
            return True                                  # don't block the user on our outage
        try:
            snap = await asyncio.to_thread(
                self._client.get_snapshot_ticker, SnapshotMarketType.STOCKS, ticker)
            return price_from_snapshot(snap) is not None
        except Exception as exc:
            return classify(exc) != "not_found"

    def status(self) -> SourceStatus:
        mode = {"snapshot": "realtime" if self._realtime else "delayed",
                "eod": "eod", "starting": "starting"}[self._mode]
        return SourceStatus("massive", mode, self._healthy, self._last_update, self._detail)

    # --- loop -----------------------------------------------------------------

    async def _run(self) -> None:
        while True:
            await self._sleep_or_wake(self._next_delay())
            try:
                if self._mode == "snapshot":
                    await self._poll_snapshot()
                else:
                    await self._refresh_eod()
                self._on_success()
            except asyncio.CancelledError:
                raise
            except Exception as exc:                     # the task must never die
                kind = classify(exc)
                if kind == "auth":
                    self._mark_auth_failed(exc)
                    return
                if kind == "entitlement" and self._mode == "snapshot":
                    logger.warning("Snapshot not entitled mid-run; switching to EOD mode")
                    await self._enter_eod_mode()
                    continue
                self._on_error(exc)

    def _next_delay(self) -> float:
        if self._mode == "eod":
            return self.EOD_SPACING if (self._ref_pending or not self._closes) else self._eod_refresh
        return self._delay

    async def _sleep_or_wake(self, timeout: float) -> None:
        try:
            await asyncio.wait_for(self._wake.wait(), timeout)
        except TimeoutError:
            pass
        self._wake.clear()

    def _on_success(self) -> None:
        self._failures = 0
        self._delay = self._interval
        self._healthy = True
        self._detail = (f"EOD close of {self._session.isoformat()}"
                        if self._mode == "eod" and self._session else "")

    def _on_error(self, exc: BaseException) -> None:
        kind = classify(exc)
        self._failures += 1
        if kind == "rate_limit":
            self._delay = min(self.MAX_BACKOFF, max(self._delay, self._interval) * 2)
            logger.warning("Massive rate-limited; next poll in %.0fs", self._delay)
        else:
            self._delay = self._interval
            logger.warning("Massive poll failed (%s): %s", kind, exc)
        if self._failures >= self.UNHEALTHY_AFTER:
            self._healthy = False
            self._detail = f"{self._failures} consecutive failures ({kind})"

    def _mark_auth_failed(self, exc: BaseException) -> None:
        self._healthy = False
        self._detail = "invalid API key"
        logger.error("Massive API key rejected; market data disabled: %s", exc)

    # --- snapshot mode --------------------------------------------------------

    async def _poll_snapshot(self) -> None:
        tickers = self.get_tickers()
        if not tickers:
            return
        rows = await asyncio.to_thread(self._fetch_snapshot_rows, tickers)
        if self._stopped:
            return
        for ticker, (price, ts, ref) in rows.items():
            if ticker in self._tickers:                  # removed mid-flight? drop it
                self._cache.update(ticker, price, timestamp=ts, reference_price=ref)
        missing = set(tickers) - rows.keys()
        if missing:
            logger.debug("Massive: no price for %s", sorted(missing))
        self._last_update = time.time()

    def _fetch_snapshot_rows(self, tickers: list[str]) -> dict[str, Row]:
        """Runs in a worker thread: network + parse, so the loop never sees raw models."""
        out: dict[str, Row] = {}
        for snap in self._client.get_snapshot_all(SnapshotMarketType.STOCKS, tickers=tickers):
            if snap.ticker and (row := price_from_snapshot(snap)) is not None:
                out[snap.ticker] = row
        return out

    # --- EOD mode -------------------------------------------------------------

    async def _enter_eod_mode(self) -> None:
        self._mode = "eod"
        self._ref_pending = True
        logger.warning("Massive snapshot not entitled (free plan?): using end-of-day closes")
        try:
            await self._load_latest_session()
            self._on_success()
        except Exception as exc:
            self._on_error(exc)                          # loop retries after EOD_SPACING

    async def _refresh_eod(self) -> None:
        if not self._closes:
            await self._load_latest_session()
            return
        if self._ref_pending:
            assert self._session is not None
            _, self._ref_closes = await asyncio.to_thread(
                self._latest_session_closes, self._session)
            self._ref_pending = False
            for t in self.get_tickers():
                self._write_eod(t)
            return
        previous = self._session
        await self._load_latest_session()
        if self._session != previous:                    # a new session closed
            self._ref_pending = True

    async def _load_latest_session(self) -> None:
        session, closes = await asyncio.to_thread(self._latest_session_closes, date.today())
        if self._session is not None and session != self._session:
            self._ref_closes = self._closes              # yesterday's latest is today's reference
            self._ref_pending = False
        self._session, self._closes = session, closes
        for t in self.get_tickers():
            self._write_eod(t)

    def _latest_session_closes(self, before: date) -> tuple[date, dict[str, float]]:
        """Thread. Walk back from the day before `before` to the latest non-empty session."""
        d = before
        for _ in range(self.EOD_LOOKBACK_DAYS):
            d -= timedelta(days=1)
            bars = self._client.get_grouped_daily_aggs(d.isoformat(), adjusted=True)
            closes = {b.ticker: b.close for b in bars if b.ticker and b.close}
            if closes:
                return d, closes
        raise LookupError(f"no trading session in the {self.EOD_LOOKBACK_DAYS} days before {before}")

    def _write_eod(self, ticker: str) -> None:
        price = self._closes.get(ticker)
        if price is None or self._stopped or ticker not in self._tickers:
            return
        self._cache.update(ticker, price, timestamp=self._session_close_ts(),
                           reference_price=self._ref_closes.get(ticker))
        self._last_update = time.time()

    def _session_close_ts(self) -> float | None:
        if self._session is None:
            return None
        # 16:00 America/New_York ≈ 21:00 UTC (20:00 in summer); display-only, 1h slop is fine
        return time.mktime(self._session.timetuple()) + 21 * 3600
```

### 7.3 Budget arithmetic: why these numbers

**Free plan (5 requests/minute).**

| When | Requests |
|---|---|
| Startup | 1 snapshot probe (403), then 1–5 walk-back calls (usually 1, or 2 on a Monday) |
| +13s | 1–5 more for the reference session |
| Steady state | 1–2 per hour |

The worst case, a holiday Monday at startup, can brush the limit. The 429
classification backs off, and the next attempt comes 13s later. Nothing breaks.

**Paid plan.** One request per `poll_interval` whatever the ticker count.
`add_ticker` wakes the loop and resets the timer, so a user adding five
tickers quickly causes at most five extra polls, not five on top of each
interval.

**Empty start.** With no tracked tickers, the probe makes no request, so
`start()` assumes snapshot mode. On a free key, the first poll after a ticker
is added gets a 403, and `_run` switches to EOD mode then. Detection is lazy
but still correct.

`MaxRetryError` from urllib3 includes the text `"too many 429 error
responses"`, which `classify` matches on `"429"`. With `retries=0` the
client makes exactly one attempt per call.

### 7.4 What the snapshot parser does with real payloads

```python
from massive.rest.models import TickerSnapshot

open_mkt = TickerSnapshot.from_dict({"ticker": "AAPL",
    "lastTrade": {"p": 190.5, "t": 1764331200123456789}, "prevDay": {"c": 189.1}})
price_from_snapshot(open_mkt)      # → (190.5, 1764331200.1234567, 189.1)

overnight = TickerSnapshot.from_dict({"ticker": "MSFT",
    "day": {"c": 0, "t": 0}, "prevDay": {"c": 421.3, "t": 1764277200000}})
price_from_snapshot(overnight)     # → (421.3, 1764277200.0, 421.3)   day.c == 0 skipped

price_from_snapshot(TickerSnapshot.from_dict({"ticker": "NOPE"}))   # → None
```

Overnight, the price equals the reference, so `day_change_percent` is `0.00`.
That's correct: nothing has traded since that close.

---

## 8. Factory — `factory.py`

Decisions (`MARKET_INTERFACE.md` §9): the factory returns an **unstarted**
source and does **no I/O**. Tier detection happens in `start()`. `env` is
injectable, and `initial_prices` is forwarded to the simulator, which is the
only source that uses it.

```python
"""Select the market data source from the environment."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping

from .cache import PriceCache
from .interface import MarketDataSource
from .massive_client import MassiveDataSource
from .simulator import SimulatorDataSource

logger = logging.getLogger(__name__)


def _env_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        logger.warning("Ignoring %s=%r (not a number); using %s", name, raw, default)
        return default


def create_market_data_source(
    price_cache: PriceCache,
    env: Mapping[str, str] | None = None,
    *,
    initial_prices: Mapping[str, float] | None = None,
) -> MarketDataSource:
    env = os.environ if env is None else env
    key = env.get("MASSIVE_API_KEY", "").strip()
    if key:
        logger.info("Market data source: Massive API")
        return MassiveDataSource(
            api_key=key,
            price_cache=price_cache,
            poll_interval=max(2.0, _env_float(env, "MASSIVE_POLL_INTERVAL", 15.0)),
            eod_refresh=max(60.0, _env_float(env, "MASSIVE_EOD_REFRESH", 3600.0)),
            realtime=env.get("MASSIVE_REALTIME", "").strip().lower() in {"1", "true", "yes"},
        )
    logger.info("Market data source: GBM simulator")
    return SimulatorDataSource(price_cache=price_cache, initial_prices=initial_prices)
```

| Env var | Default | Effect |
|---|---|---|
| `MASSIVE_API_KEY` | empty | Set means Massive. Empty or whitespace means the simulator. |
| `MASSIVE_POLL_INTERVAL` | `15` | Snapshot-mode seconds between polls. Floor 2. |
| `MASSIVE_EOD_REFRESH` | `3600` | EOD-mode seconds between refreshes. Floor 60. |
| `MASSIVE_REALTIME` | `false` | Badge says `LIVE` instead of `DELAYED` (Advanced plan) |

Add the three optional vars, commented out, to `.env.example` under
`MASSIVE_API_KEY`.

---

## 9. SSE — `stream.py`

Decisions (`MARKET_INTERFACE.md` §11):

- **The router is created inside the factory.** The current module-level
  router registers the route twice if the factory is called twice.
- The factory takes a **cache getter**, so the lifespan stays the owner of
  every object (§11).
- The stream sends `retry: 1000` first. Every 500ms it checks `cache.version`
  and sends the full ticker map only if the version changed. After 15s of
  silence it sends a `: ping` comment.
- When the cache becomes empty it sends `data: {}`, so the client can clear its
  last row. The current code skips empty maps, so a removed last ticker would
  stay on screen.

```python
"""SSE endpoint: GET /api/stream/prices."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator, Callable

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from .cache import PriceCache

logger = logging.getLogger(__name__)

SSE_HEADERS = {"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"}


def create_stream_router(
    get_cache: Callable[[], PriceCache],
    *,
    interval: float = 0.5,
    heartbeat: float = 15.0,
) -> APIRouter:
    router = APIRouter(prefix="/api/stream", tags=["streaming"])

    @router.get("/prices")
    async def stream_prices(request: Request) -> StreamingResponse:
        return StreamingResponse(
            price_events(get_cache(), request, interval=interval, heartbeat=heartbeat),
            media_type="text/event-stream",
            headers=SSE_HEADERS,
        )

    return router


async def price_events(
    cache: PriceCache,
    request: Request,
    *,
    interval: float = 0.5,
    heartbeat: float = 15.0,
) -> AsyncGenerator[str, None]:
    yield "retry: 1000\n\n"
    last_version = -1
    last_sent = time.monotonic()
    try:
        while not await request.is_disconnected():
            version = cache.version
            if version != last_version:
                last_version = version
                payload = {t: u.to_dict() for t, u in cache.get_all().items()}
                yield f"data: {json.dumps(payload, separators=(',', ':'))}\n\n"
                last_sent = time.monotonic()
            elif time.monotonic() - last_sent >= heartbeat:
                yield ": ping\n\n"
                last_sent = time.monotonic()
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        pass                                   # server shutdown / client gone
```

Wire format:

```
retry: 1000

data: {"AAPL":{"ticker":"AAPL","price":190.52,"previous_price":190.49,"timestamp":1764331200.5,"reference_price":189.1,"change":0.03,"change_percent":0.0157,"direction":"up","day_change":1.42,"day_change_percent":0.75},"GOOGL":{...}}

: ping
```

Frontend contract, for the Frontend Engineer:

```ts
const es = new EventSource("/api/stream/prices");
es.onopen = () => setStatus("connected");
es.onerror = () => setStatus(es.readyState === EventSource.CLOSED ? "disconnected" : "reconnecting");
es.onmessage = (e) => {
  const snapshot: Record<string, PriceUpdate> = JSON.parse(e.data);
  applySnapshot(snapshot);   // replace, don't merge: absent tickers were removed
};
```

Each event is a **complete** snapshot. Flash on `direction`. Push
`price` into the ticker's sparkline buffer only when `timestamp` has changed
since the last point. In EOD mode every frame repeats the same timestamp, so
the buffer doesn't fill with duplicates.

---

## 10. Package root — `__init__.py`

```python
"""Market data subsystem for FinAlly. App code imports only from here."""

from .cache import PriceCache
from .factory import create_market_data_source
from .interface import MarketDataSource, SourceStatus, is_well_formed, normalize_ticker
from .models import PriceUpdate
from .stream import create_stream_router

__all__ = [
    "PriceUpdate", "PriceCache", "MarketDataSource", "SourceStatus",
    "create_market_data_source", "create_stream_router",
    "normalize_ticker", "is_well_formed",
]
```

The concrete sources aren't exported. Tests import them from their modules.

---

## 11. App integration: lifespan, tracked set, routes

None of this lives in `app.market`. It's the contract the Backend agent builds
against. The DB helper names (`watchlist_tickers`, `position_tickers`,
`last_trade_price_by_ticker`) are placeholders for whatever the DB layer
exposes.

### 11.1 Tracked set: one function, called after every mutation

```python
# app/market_tracking.py
from app.market import MarketDataSource


async def sync_tracked_tickers(db, source: MarketDataSource, user_id: str = "default") -> None:
    """Tracked = watchlist ∪ open positions (PLAN.md §6). The only place this rule lives."""
    wanted = set(db.watchlist_tickers(user_id)) | set(db.position_tickers(user_id))  # qty > 0
    await source.set_tickers(wanted)
```

| Event | Action |
|---|---|
| Startup | `source.start(watchlist ∪ positions)` |
| `POST /api/watchlist` | Insert, then `sync_tracked_tickers` |
| `DELETE /api/watchlist/{t}` | Delete, then `sync_tracked_tickers`. The ticker stays tracked if a position is open, and the delete is never blocked. |
| `POST /api/portfolio/trade` | Commit, then `sync_tracked_tickers` (a full sell of an unwatched ticker stops tracking it) |
| LLM trades and watchlist changes | The same service functions, so the same calls |

### 11.2 Lifespan

```python
# app/main.py
from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import FastAPI, Request

from app.market import PriceCache, create_market_data_source, create_stream_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = init_db()                                         # lazy schema + seed (PLAN.md §7)
    cache = PriceCache()
    held = db.position_tickers()
    source = create_market_data_source(
        cache, initial_prices=db.last_trade_price_by_ticker(held))   # restart continuity
    await source.start(set(db.watchlist_tickers()) | set(held))

    app.state.db, app.state.price_cache, app.state.market = db, cache, source
    try:
        yield
    finally:
        await source.stop()


app = FastAPI(lifespan=lifespan)
app.include_router(create_stream_router(lambda: app.state.price_cache))


@app.get("/api/health")
def health(request: Request):
    # 200 even when market data is unhealthy: the app is up; the badge shows the problem
    return {"status": "ok", "market": asdict(request.app.state.market.status())}
```

`/api/health` response (simulator):

```json
{"status":"ok","market":{"source":"simulator","mode":"simulated","healthy":true,
 "last_update":1764331200.51,"detail":""}}
```

The header badge maps `mode` to a label: `simulated` → `SIM`, `realtime` →
`LIVE`, `delayed` → `DELAYED 15m`, `eod` → `EOD`. If `healthy` is false it
shows a red badge with `detail` as the tooltip.

### 11.3 Reading prices in routes

```python
from fastapi import HTTPException
from app.market import normalize_ticker


def require_price(request: Request, ticker: str) -> float:
    price = request.app.state.price_cache.get_price(ticker)
    if price is None:
        raise HTTPException(409, f"No price available for {ticker} yet — try again in a moment")
    return price
```

**Watchlist GET.** Unpriced tickers come back as `null`, never `0.0`:

```python
@app.get("/api/watchlist")
def get_watchlist(request: Request):
    cache = request.app.state.price_cache
    return [{"ticker": t, **(cache.get(t).to_dict() if t in cache else {"price": None})}
            for t in request.app.state.db.watchlist_tickers()]
```

**Watchlist POST.** Validate with the source, then sync:

```python
@app.post("/api/watchlist", status_code=201)
async def add_watch(body: AddTicker, request: Request):
    t = normalize_ticker(body.ticker)
    if not await request.app.state.market.validate_ticker(t):
        raise HTTPException(422, f"Unknown ticker: {t}")
    request.app.state.db.add_watchlist(t)            # UNIQUE → 409 on duplicate
    await sync_tracked_tickers(request.app.state.db, request.app.state.market)
    return {"ticker": t}
```

**Trade on an untracked ticker.** Price it first, fill only on a real price,
and reconcile afterwards whatever happened:

```python
@app.post("/api/portfolio/trade")
async def trade(body: TradeRequest, request: Request):
    st = request.app.state
    t = normalize_ticker(body.ticker)
    try:
        if t not in st.market.get_tickers():
            if not await st.market.validate_ticker(t):
                raise HTTPException(422, f"Unknown ticker: {t}")
            await st.market.add_ticker(t)            # simulator / EOD: priced now
            if t not in st.price_cache:              # snapshot mode: give the wake-poll a moment
                for _ in range(10):
                    await asyncio.sleep(0.2)
                    if t in st.price_cache:
                        break
        price = require_price(request, t)            # 409 if still unpriced
        return execute_trade(st.db, t, body.side, body.quantity, price)   # validates cash/shares
    finally:
        await sync_tracked_tickers(st.db, st.market) # drops t again if nothing holds it
```

The ~2s bounded wait gives snapshot mode's immediate wake-up poll time to
land, so an LLM "buy 10 PYPL" usually succeeds on the first try rather than
returning 409.

### 11.4 LLM context

The chat route builds the prompt from the same cache reads:

```python
def market_context(cache, tickers):
    return [{"ticker": t, "price": u.price, "day_change_percent": u.day_change_percent}
            for t in tickers if (u := cache.get(t))]
```

---

## 12. Tests

All tests run hermetically. With `MASSIVE_API_KEY` unset, the factory picks the
simulator, and the Massive tests inject a fake client. **Never `MagicMock` a
massive model.** That's how the `last_trade.timestamp` bug got past 73 tests.

### 12.1 A fake `RESTClient` built from real models

```python
# tests/market/fakes.py
from massive.exceptions import BadResponse
from massive.rest.models import GroupedDailyAgg, TickerSnapshot

FORBIDDEN = BadResponse('{"status":"NOT_AUTHORIZED","request_id":"x",'
                        '"message":"You are not entitled to this data."}')
UNAUTHORIZED = BadResponse('{"status":"ERROR","request_id":"x","error":"Unknown API Key"}')


class FakeRESTClient:
    """Deterministic stand-in for massive.RESTClient. Records every call."""

    def __init__(self, snapshots=None, grouped=None, snapshot_error=None):
        self.snapshots: dict[str, dict] = snapshots or {}      # ticker -> raw JSON
        self.grouped: dict[str, list[dict]] = grouped or {}    # "YYYY-MM-DD" -> raw rows
        self.snapshot_error = snapshot_error
        self.calls: list[tuple] = []

    def get_snapshot_all(self, market_type, tickers=None, **_):
        self.calls.append(("snapshot_all", tuple(tickers or ())))
        if self.snapshot_error:
            raise self.snapshot_error
        return [TickerSnapshot.from_dict(self.snapshots[t]) for t in tickers if t in self.snapshots]

    def get_snapshot_ticker(self, market_type, ticker, **_):
        self.calls.append(("snapshot_ticker", ticker))
        if self.snapshot_error:
            raise self.snapshot_error
        if ticker not in self.snapshots:
            raise BadResponse('{"status":"NOT_FOUND","message":"Ticker not found."}')
        return TickerSnapshot.from_dict(self.snapshots[ticker])

    def get_grouped_daily_aggs(self, date, adjusted=None, **_):
        self.calls.append(("grouped", str(date)))
        return [GroupedDailyAgg.from_dict(r) for r in self.grouped.get(str(date), [])]


def snap(ticker, price=None, prev=None, ns=1764331200123456789):
    d = {"ticker": ticker}
    if price is not None:
        d["lastTrade"] = {"p": price, "t": ns}
    if prev is not None:
        d["prevDay"] = {"c": prev, "t": 1764277200000}
    return d
```

### 12.2 Conformance suite: one contract, both sources

```python
# tests/market/test_conformance.py
import pytest
from app.market import PriceCache
from app.market.massive_client import MassiveDataSource
from app.market.simulator import SimulatorDataSource
from .fakes import FakeRESTClient, snap

UNIVERSE = ["AAPL", "GOOGL", "MSFT", "PYPL", "TSLA"]


def make_sim(cache):
    return SimulatorDataSource(cache, update_interval=0.01, seed=1)


def make_massive(cache):
    fake = FakeRESTClient(snapshots={t: snap(t, 100.0 + i, 99.0) for i, t in enumerate(UNIVERSE)})
    return MassiveDataSource("k", cache, poll_interval=2.0, client=fake)


@pytest.fixture(params=[make_sim, make_massive], ids=["simulator", "massive"])
async def source(request):
    cache = PriceCache()
    src = request.param(cache)
    yield src, cache
    await src.stop()


async def test_start_populates_cache_before_returning(source):
    src, cache = source
    await src.start(["AAPL", "googl "])
    assert src.get_tickers() == ["AAPL", "GOOGL"]
    assert cache.get_price("AAPL") is not None and cache.get_price("GOOGL") is not None
    assert cache.get("AAPL").reference_price is not None


async def test_add_remove_idempotent_and_normalized(source):
    src, cache = source
    await src.start(["AAPL"])
    await src.add_ticker(" msft"); await src.add_ticker("MSFT")
    assert src.get_tickers() == ["AAPL", "MSFT"]
    v = cache.version
    await src.remove_ticker("msft"); await src.remove_ticker("MSFT")
    assert "MSFT" not in cache and src.get_tickers() == ["AAPL"]
    assert cache.version == v + 1


async def test_set_tickers_reconciles(source):
    src, _ = source
    await src.start(["AAPL", "GOOGL"])
    await src.set_tickers({"googl", "TSLA"})
    assert src.get_tickers() == ["GOOGL", "TSLA"]


async def test_get_tickers_is_a_sorted_copy(source):
    src, _ = source
    await src.start(["TSLA", "AAPL"])
    got = src.get_tickers(); got.append("X")
    assert src.get_tickers() == ["AAPL", "TSLA"]


async def test_stop_idempotent_and_halts_writes(source):
    src, cache = source
    await src.start(["AAPL"])
    await src.stop(); await src.stop()
    v = cache.version
    await asyncio.sleep(0.05)
    assert cache.version == v


async def test_stop_without_start_and_status_never_raise(source):
    src, _ = source
    src.status()
    await src.stop()
```

(Add `import asyncio` at the top.) For Massive, `add_ticker("MSFT")` prices
on the wake-up poll, not synchronously. The test above asserts only
membership, which is the contract. Latency is covered per-source.

### 12.3 Massive-specific cases

```python
# tests/market/test_massive.py
import asyncio
from datetime import date, timedelta
import pytest
from app.market import PriceCache
from app.market.massive_client import MassiveDataSource, classify, price_from_snapshot, to_unix_seconds
from massive.rest.models import TickerSnapshot
from urllib3.exceptions import MaxRetryError
from .fakes import FORBIDDEN, UNAUTHORIZED, FakeRESTClient, snap


@pytest.mark.parametrize("raw,expected", [
    (1764331200123456789, 1764331200.123456789),   # ns
    (1764331200123456, 1764331200.123456),         # µs
    (1764331200123, 1764331200.123),               # ms
    (1764331200, 1764331200.0),                    # s
    (None, None), (0, None),
])
def test_to_unix_seconds(raw, expected):
    assert to_unix_seconds(raw) == pytest.approx(expected) if expected else to_unix_seconds(raw) is None


def test_price_fallback_chain():
    s = TickerSnapshot.from_dict({"ticker": "X", "day": {"c": 0}, "prevDay": {"c": 50.0, "t": 1}})
    assert price_from_snapshot(s)[0] == 50.0                   # day.c == 0 skipped
    s = TickerSnapshot.from_dict({"ticker": "X", "min": {"c": 51.0, "t": 1764331200000}})
    assert price_from_snapshot(s)[:2] == (51.0, 1764331200.0)


def test_classify():
    assert classify(FORBIDDEN) == "entitlement"
    assert classify(UNAUTHORIZED) == "auth"
    assert classify(MaxRetryError(None, "/v2", "too many 429 error responses")) == "rate_limit"
    assert classify(TimeoutError("read timed out")) == "transient"


async def test_snapshot_mode_writes_seconds_and_reference():
    cache = PriceCache()
    src = MassiveDataSource("k", cache, client=FakeRESTClient(snapshots={"AAPL": snap("AAPL", 190.5, 189.1)}))
    await src.start(["AAPL"])
    u = cache.get("AAPL")
    assert (u.price, u.reference_price, u.day_change_percent) == (190.5, 189.1, 0.74)
    assert u.timestamp == pytest.approx(1764331200.1234568)
    assert src.status().mode == "delayed"
    await src.stop()


async def test_403_switches_to_eod_and_add_is_instant():
    today = date.today()
    d1, d2 = (today - timedelta(days=1)).isoformat(), (today - timedelta(days=2)).isoformat()
    fake = FakeRESTClient(snapshot_error=FORBIDDEN, grouped={
        d1: [{"T": "AAPL", "c": 191.0}, {"T": "PYPL", "c": 64.0}],
        d2: [{"T": "AAPL", "c": 189.0}, {"T": "PYPL", "c": 63.0}]})
    cache = PriceCache()
    src = MassiveDataSource("k", cache, client=fake)
    await src.start(["AAPL"])
    assert src.status().mode == "eod" and cache.get_price("AAPL") == 191.0
    n = len(fake.calls)
    await src.add_ticker("PYPL")
    assert cache.get_price("PYPL") == 64.0 and len(fake.calls) == n   # zero requests
    assert await src.validate_ticker("NOPE") is False
    await src._refresh_eod()                                           # reference pass
    assert cache.get("AAPL").reference_price == 189.0
    await src.stop()


async def test_eod_walk_back_skips_empty_days():
    today = date.today()
    d3 = (today - timedelta(days=3)).isoformat()
    fake = FakeRESTClient(snapshot_error=FORBIDDEN, grouped={d3: [{"T": "AAPL", "c": 1.0}]})
    src = MassiveDataSource("k", PriceCache(), client=fake)
    await src.start(["AAPL"])
    assert [c for c in fake.calls if c[0] == "grouped"][:3] == [
        ("grouped", (today - timedelta(days=i)).isoformat()) for i in (1, 2, 3)]
    await src.stop()


async def test_401_unhealthy_no_task():
    src = MassiveDataSource("bad", PriceCache(), client=FakeRESTClient(snapshot_error=UNAUTHORIZED))
    await src.start(["AAPL"])
    st = src.status()
    assert not st.healthy and st.detail == "invalid API key" and src._task is None


async def test_rate_limit_backs_off_and_keeps_cache():
    cache = PriceCache()
    fake = FakeRESTClient(snapshots={"AAPL": snap("AAPL", 190.0)})
    src = MassiveDataSource("k", cache, poll_interval=2.0, client=fake)
    await src.start(["AAPL"])
    fake.snapshot_error = MaxRetryError(None, "/v2", "too many 429 error responses")
    src._on_error(fake.snapshot_error)
    assert src._next_delay() == 4.0 and cache.get_price("AAPL") == 190.0
    await src.stop()


async def test_unknown_ticker_absent_others_update():
    cache = PriceCache()
    src = MassiveDataSource("k", cache, client=FakeRESTClient(snapshots={"AAPL": snap("AAPL", 1.0)}))
    await src.start(["AAPL", "ZZZZ"])
    assert "AAPL" in cache and "ZZZZ" not in cache
    await src.stop()


async def test_removal_during_inflight_poll_does_not_resurrect():
    cache = PriceCache()
    fake = FakeRESTClient(snapshots={"AAPL": snap("AAPL", 1.0), "MSFT": snap("MSFT", 2.0)})
    src = MassiveDataSource("k", cache, client=fake)
    await src.start(["AAPL", "MSFT"])
    real = src._fetch_snapshot_rows
    def slow(tickers):
        rows = real(tickers)
        asyncio.run_coroutine_threadsafe(src.remove_ticker("MSFT"), loop).result()
        return rows
    loop = asyncio.get_running_loop()
    src._fetch_snapshot_rows = slow
    await src._poll_snapshot()
    assert "MSFT" not in cache
    await src.stop()


async def test_add_ticker_wakes_poller():
    cache = PriceCache()
    fake = FakeRESTClient(snapshots={"AAPL": snap("AAPL", 1.0), "PYPL": snap("PYPL", 64.0)})
    src = MassiveDataSource("k", cache, poll_interval=60.0, client=fake)
    await src.start(["AAPL"])
    await src.add_ticker("PYPL")
    for _ in range(50):
        if "PYPL" in cache:
            break
        await asyncio.sleep(0.02)
    assert cache.get_price("PYPL") == 64.0                 # well before the 60s interval
    await src.stop()
```

### 12.4 Simulator properties (`MARKET_SIMULATOR.md` §8)

```python
# tests/market/test_simulator.py (additions)
import math, subprocess, sys
import numpy as np
from app.market.simulator import GBMSimulator
from app.market.seed_prices import SEED_PRICES, seed_price_for


def test_sigma_calibration():
    sim = GBMSimulator(["AAPL"], event_probability=0.0, rng=np.random.default_rng(7))
    prices = [sim._prices["AAPL"]]
    for _ in range(20_000):
        sim.step(); prices.append(sim._prices["AAPL"])
    r = np.diff(np.log(prices))
    assert abs(r.std() / math.sqrt(sim._dt) - 0.22) / 0.22 < 0.10


def test_correlation_structure():
    tick = ["AAPL", "MSFT", "JPM", "V", "TSLA"]
    sim = GBMSimulator(tick, event_probability=0.0, rng=np.random.default_rng(3))
    hist = {t: [sim._prices[t]] for t in tick}
    for _ in range(20_000):
        sim.step()
        for t in tick:
            hist[t].append(sim._prices[t])
    r = {t: np.diff(np.log(hist[t])) for t in tick}
    rho = lambda a, b: np.corrcoef(r[a], r[b])[0, 1]
    assert abs(rho("AAPL", "MSFT") - 0.6) < 0.05
    assert abs(rho("JPM", "V") - 0.5) < 0.05
    assert abs(rho("TSLA", "AAPL") - 0.3) < 0.05


def test_positive_definite_for_random_mixes():
    rng = np.random.default_rng(0)
    pool = list(SEED_PRICES) + [f"U{i}" for i in range(60)]
    for _ in range(200):
        tick = list(rng.choice(pool, size=rng.integers(2, 61), replace=False))
        sim = GBMSimulator(tick)
        assert sim._cholesky is not None
        L = sim._cholesky
        assert np.linalg.eigvalsh(L @ L.T).min() >= 0.39


def test_same_seed_same_path():
    a = GBMSimulator(["AAPL", "TSLA"], rng=np.random.default_rng(5))
    b = GBMSimulator(["AAPL", "TSLA"], rng=np.random.default_rng(5))
    assert [a.step() for _ in range(100)] == [b.step() for _ in range(100)]


def test_seed_price_stable_across_processes():
    code = "from app.market.seed_prices import seed_price_for; print(seed_price_for('PYPL'))"
    outs = {subprocess.check_output([sys.executable, "-c", code], text=True) for _ in range(2)}
    assert len(outs) == 1 and 50 <= seed_price_for("PYPL") < 300


def test_initial_prices_override_only_given():
    sim = GBMSimulator(["AAPL", "MSFT"], initial_prices={"aapl": 201.0})
    assert sim.get_price("AAPL") == 201.0 and sim.get_price("MSFT") == SEED_PRICES["MSFT"]


def test_shock_every_tick_when_probability_one():
    sim = GBMSimulator(["V"], event_probability=1.0, rng=np.random.default_rng(1))
    before = sim._prices["V"]; sim.step()
    assert 0.019 < abs(sim._prices["V"] / before - 1) < 0.051


def test_loop_survives_a_failing_step(monkeypatch):
    ...  # monkeypatch sim.step to raise once; assert cache.version keeps rising
```

### 12.5 SSE

```python
# tests/market/test_stream.py
import asyncio, json
from app.market import PriceCache
from app.market.stream import price_events


class FakeRequest:
    def __init__(self, polls_before_disconnect): self.n = polls_before_disconnect
    async def is_disconnected(self):
        self.n -= 1
        return self.n < 0


async def test_emits_retry_then_snapshot_then_only_on_change():
    cache = PriceCache(); cache.update("AAPL", 190.0)
    frames = [f async for f in price_events(cache, FakeRequest(3), interval=0.001)]
    assert frames[0] == "retry: 1000\n\n"
    data = [f for f in frames if f.startswith("data:")]
    assert len(data) == 1 and json.loads(data[0][5:])["AAPL"]["price"] == 190.0


async def test_removal_emits_empty_map():
    cache = PriceCache(); cache.update("AAPL", 1.0)
    gen = price_events(cache, FakeRequest(10), interval=0.001)
    await gen.__anext__(); await gen.__anext__()       # retry, first snapshot
    cache.remove("AAPL")
    assert await gen.__anext__() == "data: {}\n\n"


async def test_heartbeat_when_idle():
    cache = PriceCache(); cache.update("AAPL", 1.0)
    frames = [f async for f in price_events(cache, FakeRequest(5), interval=0.001, heartbeat=0.0)]
    assert ": ping\n\n" in frames


def test_router_factory_is_reentrant():
    from app.market import create_stream_router
    r1, r2 = create_stream_router(lambda: PriceCache()), create_stream_router(lambda: PriceCache())
    assert len(r1.routes) == len(r2.routes) == 1
```

### 12.6 Factory

```python
def test_factory_selection():
    c = PriceCache()
    assert isinstance(create_market_data_source(c, {}), SimulatorDataSource)
    assert isinstance(create_market_data_source(c, {"MASSIVE_API_KEY": "  "}), SimulatorDataSource)
    m = create_market_data_source(c, {"MASSIVE_API_KEY": "k", "MASSIVE_POLL_INTERVAL": "0.5"})
    assert isinstance(m, MassiveDataSource) and m._interval == 2.0       # floor
    m = create_market_data_source(c, {"MASSIVE_API_KEY": "k", "MASSIVE_POLL_INTERVAL": "abc"})
    assert m._interval == 15.0                                           # bad value → default
```

---

## 13. Checklist → code map

| Source checklist item | Implemented in |
|---|---|
| IF-1 `reference_price`, `day_change*` | §2 `PriceUpdate` |
| IF-2 keep-prior `reference_price`, bump on `remove()` | §3 `PriceCache.update/remove` |
| IF-3 `set_tickers`, `validate_ticker`, `status`, `SourceStatus`, `normalize_ticker`, `TICKER_RE`, sorted `get_tickers` | §4 |
| IF-4 Massive: `sip_timestamp` ns, fallback chain, snapshot/EOD modes, `retries=0`, classification, wake-on-add, in-flight guard, reference | §7.1, §7.2 |
| IF-5 Simulator: normalize, reference, `initial_prices`, `seed` | §6.2 |
| IF-6 Factory: `env` injection, poll/EOD env vars | §8 |
| IF-7 Stream: router in factory, cache getter, heartbeat | §9 |
| IF-8 Massive tests on real models | §12.1, §12.3 |
| IF-9 Conformance suite | §12.2 |
| SIM-1 crc32 `seed_price_for` | §5 |
| SIM-2 `initial_prices`, forwarded by the factory | §6.1, §8, §11.2 |
| SIM-3 single injected `Generator` + `seed` | §6.1, §6.2 |
| SIM-4 normalization | §6.1, §6.2 |
| SIM-5 reference on first write | §6.2 `_track` |
| SIM-6 `LinAlgError` fallback | §6.1 `_rebuild_cholesky` |
| SIM-7 `status()` and `_last_update` | §6.2 |
| SIM-8 O(n³) docstring | §6.1 |
| SIM-9 property tests | §12.4 |
| Archive review: `version` under the lock, `DEFAULT_CORR` vs `CROSS_GROUP_CORR` confusion, SSE test | §3, §5, §12.5 |

Additions made by this doc (beyond the checklists):

- `data: {}` on an empty cache (§9).
- `remove()` bumps the version only when something was actually removed (§3).
- `SimulatorDataSource` scales `dt` with `update_interval` (§6.2).
- `classify` adds a `not_found` kind for `validate_ticker` (§7.1).
- The bounded wait for a price when trading an untracked ticker (§11.3).

**Implementation order.** Each step leaves the suite green:

1. models
2. cache
3. interface
4. seed_prices
5. simulator
6. massive
7. factory
8. stream
9. `__init__`

After that, update `backend/CLAUDE.md` to document the new signatures
(`update(..., *, timestamp, reference_price)` and `create_stream_router(getter)`).

---

## 14. Worked scenarios

**A. Fresh start, no key.** The factory picks the simulator. `start(10
defaults)` writes 10 flat entries with `reference_price` equal to each price.
The first SSE frame carries all 10 tickers with `day_change_percent: 0.0`.
Within a second, prices tick and flash.

**B. User adds PYPL (simulator).** `POST /api/watchlist` calls
`validate_ticker`, which accepts it because it's well-formed. The route then
inserts it and calls `sync_tracked_tickers`, which calls `add_ticker("PYPL")`.
The cache immediately gets $50–$300 from crc32, the same value every restart.
The next SSE frame (≤500ms later) includes PYPL.

**C. Buy NVDA, remove it from the watchlist, restart.** The delete triggers
`sync_tracked_tickers`. NVDA is still in `position_tickers`, so it stays
tracked and its P&L keeps updating. On restart the lifespan passes
`initial_prices={"NVDA": <last fill>}`, so the P&L reopens at about $0 change
instead of jumping to the $800 seed.

**D. Paid key (Starter).** The snapshot probe succeeds, so the source runs in
snapshot mode and the badge shows `DELAYED 15m`. It makes one request every 15s.
The SSE checks `version` 30 times per poll and sends about one frame. Adding
TSLA wakes the poller, and TSLA appears within about a second.

**E. Free key on a Saturday.** The probe returns 403, so the source enters EOD
mode. The walk-back fetches Friday's grouped bars, the whole market in one
call, and all 10 tickers show Friday's close. 13s later it fetches Thursday,
and `reference_price` fills in so the daily change % becomes real. The badge
shows `EOD`, with detail `EOD close of 2026-11-27`. Adding any listed symbol
prices instantly with no request. `validate_ticker("NOTREAL")` returns
`False`, which gives a clean 422.

**F. Bad key.** The probe returns 401. The source logs one ERROR, starts no task,
and reports `healthy=false` with detail `invalid API key`. The app stays up and
`/api/health` returns 200 with that status. The watchlist shows `null` prices,
and trades return 409 with a clear message. Nothing crashes.

**G. Mid-session 429 burst (paid).** The poll delay goes 15s, 30s, 60s and then
resets on the first success. The cache keeps its last prices throughout. After
5 consecutive failures the badge turns red until a poll succeeds.
