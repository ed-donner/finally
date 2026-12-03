# Market Data Backend — Detailed Design

The implementation design for FinAlly's market data layer: the unified interface and price cache, the GBM simulator, the Massive REST client, the SSE stream, and how they plug into the FastAPI app. It is written to be implemented directly: every module is given in full, and the code in this document was run against the test suite in Section 9 (35 tests, all passing) before it was written down.

| Doc | Role |
| --- | --- |
| `PLAN.md` §6, §8 | **The requirement.** Wins over this document where they disagree. |
| `MARKET_INTERFACE.md` | Earlier interface design. This doc implements it and closes the gaps listed in Section 1.2. |
| `MARKET_SIMULATOR.md` | The simulator's maths and parameter rationale. Section 5 here is its code. |
| `MASSIVE_API.md` | Massive endpoint reference (shapes, plans, errors). Section 6 here is its client. |

---

## 1. Overview

### 1.1 Architecture

```
                         ┌───────────────────────────────────┐
  create_market_source() │ MarketDataSource (ABC)            │
  MASSIVE_API_KEY set? ─►│  start(tickers) / stop()          │
                         │  add_ticker(t) / remove_ticker(t) │
                         │  tickers()                        │
                         └──────┬─────────────────────┬──────┘
                                │                     │
                    SimulatorSource            MassiveSource
                    GBMEngine, tick 500 ms     snapshot mode: poll 15 s
                                │              eod mode: refresh 1 h
                                │                     │  (massive_api.py → httpx)
                                ▼ the only writer     ▼
                         ┌───────────────────────────────────┐
                         │ PriceCache {ticker: PriceEntry}   │◄── trade function (fill price)
                         │ keys = the priced set             │◄── /api/portfolio, /api/watchlist
                         └─────────────────┬─────────────────┘◄── 30 s snapshot task
                                           │ snapshot() every 500 ms
                                           ▼
                             GET /api/stream/prices  (SSE)
```

Invariants every module relies on:

1. **One writer.** Only the active source writes to the cache. Everything else reads.
2. **Cache keys = priced tickers = tradeable tickers.** `cache.get_price(t) is None` means "No price available for T".
3. **`add_ticker` returns only once the ticker is in the cache**, or raises and changes nothing. This is what lets a ticker be traded straight after it's added (PLAN.md §6).
4. **Callers are source-agnostic.** Nothing outside `factory.py` knows which source runs; routes catch only the exceptions exported by `app.market`, never `httpx` errors.
5. **Single asyncio event loop, no threads.** The cache needs no lock. All network I/O is `httpx.AsyncClient`. Nothing blocks the loop.
6. **Only real moves change an entry.** An unchanged price keeps `previous_price`, `timestamp` and therefore `direction` (PLAN.md §6, Shared Price Cache).

### 1.2 Decisions this document adds or changes

Relative to `MARKET_INTERFACE.md`, found while implementing and testing:

| # | Gap | Resolution |
| - | --- | ---------- |
| 1 | Routes had to catch `httpx.HTTPError` from `add_ticker`, breaking invariant 4 | New `MarketDataUnavailableError` in `base.py`. Massive wraps network/HTTP failures in it; routes map it to `400 "No price available for XYZ"`. |
| 2 | A ticker that failed to price at startup (network down) was never priced again, because polls used `cache.update`, which ignores unknown tickers | `MassiveSource` keeps its own wanted set (`_wanted`). Polls **seed** wanted tickers that aren't cached yet, and update the rest. `tickers()` returns the wanted set. |
| 3 | Plan detection (snapshot vs EOD) with an empty priced set would send `tickers=` (empty), which returns the **whole market** | Never send an empty list (`fetch_snapshots` raises). With nothing to price, detection probes with one fixed ticker (`AAPL`). |
| 4 | If the first call fails, the mode was undefined | Explicit `mode`: `"unknown"` until a call succeeds. Unknown mode retries at the poll interval; `add_ticker` in unknown mode detects first. |
| 5 | 429 back-off "doubling up to 5 min" would *shorten* the hourly EOD interval | Back-off doubles in snapshot mode only. In EOD mode a 429 retries after 60 s (the free tier's limit is per minute). |
| 6 | The EOD hourly refresh spent a call per hour for nothing on most hours | It computes the newest weekday that could have data and calls only if that is newer than the stored day. Steady state: **zero** calls until the next session closes. |
| 7 | Grouped-daily 403 ("not entitled to this date yet") was handled only in one example | `fetch_grouped_daily` returns `{}` on 403, the same as a holiday. |
| 8 | "Yesterday" was ambiguous (container clocks are UTC) | Market dates use `America/New_York`. Add the `tzdata` package: slim images have no system zoneinfo. |
| 9 | The SSE generator was hard to unit-test | `price_events(cache, is_disconnected, interval)` is a plain async generator; the route is a two-line wrapper. |
| 10 | Timestamps were untestable | `PriceCache(clock=time.time)` takes an injectable clock. |
| 11 | Massive REST helpers mixed with source state | Split into `massive_api.py` (stateless HTTP + parsing) and `massive.py` (the source). |
| 12 | Open SSE connections stall shutdown | Run uvicorn with `--timeout-graceful-shutdown 5` (Section 8.5). |

---

## 2. Package layout and dependencies

```
backend/
├── pyproject.toml
├── app/
│   ├── main.py                 # FastAPI app + lifespan (Section 8)
│   └── market/
│       ├── __init__.py         # public API (re-exports)
│       ├── tickers.py          # normalize_ticker, InvalidTickerError
│       ├── models.py           # PriceEntry
│       ├── cache.py            # PriceCache
│       ├── base.py             # MarketDataSource, UnknownTickerError, MarketDataUnavailableError
│       ├── factory.py          # create_market_source()
│       ├── simulator.py        # GBMEngine, SimulatorSource
│       ├── massive_api.py      # stateless Massive REST helpers (httpx)
│       ├── massive.py          # MassiveSource (snapshot + eod modes)
│       └── stream.py           # GET /api/stream/prices
└── tests/
    └── market/
        ├── fake_massive.py     # httpx.MockTransport fake of the Massive API
        ├── test_tickers_cache.py
        ├── test_simulator.py
        ├── test_massive.py
        ├── test_conformance.py
        └── test_stream_factory.py
```

`app` is the backend's package name; adjust imports if the backend agent picks another.

Dependencies (`backend/pyproject.toml`); the simulator uses only the standard library:

```toml
[project]
dependencies = [
    "fastapi>=0.115",
    "uvicorn[standard]>=0.30",
    "httpx>=0.27",          # Massive client (async)
    "tzdata>=2024.1",       # zoneinfo data for America/New_York on slim images
    "python-dotenv>=1.0",
    # ... litellm etc. for the rest of the backend
]

[dependency-groups]
dev = ["pytest>=8", "pytest-asyncio>=0.24"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
```

Public API, the only names other backend modules import:

```python
from app.market import (
    normalize_ticker, InvalidTickerError,                  # input validation
    UnknownTickerError, MarketDataUnavailableError,        # add_ticker failures
    PriceEntry, PriceCache, MarketDataSource,              # types
    create_market_source, stream_router,                   # wiring
)
```

---

## 3. The unified API

### 3.1 Ticker normalisation — `tickers.py`

Shared by watchlist routes, the trade function and LLM actions (PLAN.md §6). Sources assume their input is already normalised.

```python
"""Ticker normalisation shared by watchlist routes, the trade function and LLM actions."""
import re

TICKER_RE = re.compile(r"^[A-Z]{1,5}(\.[A-Z]{1,2})?$")


class InvalidTickerError(ValueError):
    """Ticker fails the format check. Routes map it to 400 'Invalid ticker: XYZ'."""

    def __init__(self, raw: str) -> None:
        self.ticker = raw.strip().upper()
        super().__init__(f"Invalid ticker: {self.ticker}")


def normalize_ticker(raw: str) -> str:
    sym = raw.strip().upper()
    if not TICKER_RE.fullmatch(sym):
        raise InvalidTickerError(raw)
    return sym
```

```python
normalize_ticker(" aapl ")   # 'AAPL'
normalize_ticker("brk.b")    # 'BRK.B'
normalize_ticker("A1")       # InvalidTickerError: Invalid ticker: A1
```

### 3.2 Price entry — `models.py`

```python
from dataclasses import dataclass


@dataclass(slots=True)
class PriceEntry:
    ticker: str
    price: float
    previous_price: float  # price before the last real update
    session_open: float    # baseline for change_pct (sim seed price / Massive previous close)
    timestamp: float       # Unix seconds of the last real update

    @property
    def direction(self) -> str:
        if self.price > self.previous_price:
            return "up"
        if self.price < self.previous_price:
            return "down"
        return "flat"

    @property
    def change_pct(self) -> float:
        if not self.session_open:
            return 0.0
        return (self.price - self.session_open) / self.session_open * 100

    def to_dict(self) -> dict:
        """Exact SSE item shape from PLAN.md §8."""
        return {
            "ticker": self.ticker,
            "price": self.price,
            "previous_price": self.previous_price,
            "session_open": self.session_open,
            "change_pct": self.change_pct,
            "direction": self.direction,
            "timestamp": self.timestamp,
        }
```

`direction` and `change_pct` are derived, never stored, so they can't drift out of step with the prices.

### 3.3 Price cache — `cache.py`

```python
import time
from collections.abc import Callable

from .models import PriceEntry


class PriceCache:
    """In-memory latest price per priced ticker. One writer (the active source), many readers.
    Everything runs on the asyncio event loop, so no lock is needed."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._entries: dict[str, PriceEntry] = {}
        self._clock = clock

    # ---- writes: called only by the active MarketDataSource ----

    def seed(self, ticker: str, price: float, session_open: float | None = None) -> PriceEntry:
        """Create (or reset) an entry. previous_price = price, so direction starts 'flat'."""
        entry = PriceEntry(ticker, price, price, session_open or price, self._clock())
        self._entries[ticker] = entry
        return entry

    def update(self, ticker: str, price: float) -> bool:
        """Record a real price change. Returns False and changes nothing when the ticker
        isn't priced (any more) or the price is unchanged, so timestamp and direction
        keep describing the last real move (PLAN.md §6)."""
        entry = self._entries.get(ticker)
        if entry is None or price == entry.price:
            return False
        entry.previous_price, entry.price, entry.timestamp = entry.price, price, self._clock()
        return True

    def set_session_open(self, ticker: str, value: float) -> None:
        """Massive only: the previous close rolls over once per trading day."""
        if (entry := self._entries.get(ticker)) is not None:
            entry.session_open = value

    def remove(self, ticker: str) -> None:
        self._entries.pop(ticker, None)

    # ---- reads: anyone ----

    def get(self, ticker: str) -> PriceEntry | None:
        return self._entries.get(ticker)

    def get_price(self, ticker: str) -> float | None:
        entry = self._entries.get(ticker)
        return entry.price if entry else None

    def tickers(self) -> set[str]:
        return set(self._entries)

    def snapshot(self) -> dict[str, dict]:
        """The SSE payload: every priced ticker."""
        return {t: e.to_dict() for t, e in self._entries.items()}
```

Behaviour, step by step:

```python
cache = PriceCache()
cache.seed("AAPL", 190.0)            # price 190.0, previous 190.0, session_open 190.0, 'flat', 0 %
cache.update("AAPL", 191.9)          # True:  previous 190.0 → price 191.9, 'up', +1.0 %, new timestamp
cache.update("AAPL", 191.9)          # False: unchanged, timestamp and 'up' kept
cache.remove("AAPL")
cache.update("AAPL", 200.0)          # False: a late poll result can't resurrect a removed ticker
```

Readers receive the live `PriceEntry` and must treat it as read-only. If code holds an entry across an `await`, it should copy the fields it needs first.

### 3.4 The interface and its errors — `base.py`

```python
from abc import ABC, abstractmethod
from collections.abc import Iterable

from .cache import PriceCache


class UnknownTickerError(Exception):
    """The source answered and does not recognise a well-formed ticker.
    Routes map it to 400 'Invalid ticker: XYZ'. Only Massive raises it."""

    def __init__(self, ticker: str) -> None:
        self.ticker = ticker
        super().__init__(f"Invalid ticker: {ticker}")


class MarketDataUnavailableError(Exception):
    """The source could not be reached to price a ticker (network error, 5xx, 429, 401).
    Not a verdict on the ticker. Routes map it to 400 'No price available for XYZ'."""

    def __init__(self, ticker: str) -> None:
        self.ticker = ticker
        super().__init__(f"No price available for {ticker}")


class MarketDataSource(ABC):
    def __init__(self, cache: PriceCache) -> None:
        self.cache = cache

    @abstractmethod
    async def start(self, tickers: Iterable[str]) -> None:
        """Seed every ticker into the cache, then start the background update task.
        Returns once seeding is done; the task runs until stop(). Must not raise for a
        network problem: log it and leave those tickers to be priced by a later poll."""

    @abstractmethod
    async def stop(self) -> None:
        """Cancel the background task and release resources. Idempotent."""

    @abstractmethod
    async def add_ticker(self, ticker: str) -> None:
        """Add a normalised ticker to the priced set. On return it has a price in the cache.
        Idempotent: an already-priced ticker is left untouched (session_open kept).
        Raises UnknownTickerError or MarketDataUnavailableError; on raise nothing changes."""

    @abstractmethod
    async def remove_ticker(self, ticker: str) -> None:
        """Drop from the priced set and from the cache. No-op if not priced."""

    def tickers(self) -> set[str]:
        """The current priced set."""
        return self.cache.tickers()
```

Why `add_ticker` is `async` even though the simulator needs no I/O: Massive must call the network inside it, and one signature keeps every caller source-agnostic.

The four errors a caller can see, and how routes map them (PLAN.md §8 allows only 400/404/422):

| Raised by | Exception | HTTP | `detail` |
| --------- | --------- | ---- | -------- |
| `normalize_ticker` | `InvalidTickerError` | 400 | `Invalid ticker: XYZ` |
| `add_ticker` (Massive: API doesn't know it) | `UnknownTickerError` | 400 | `Invalid ticker: XYZ` |
| `add_ticker` (Massive: network, 401, 429, 5xx) | `MarketDataUnavailableError` | 400 | `No price available for XYZ` |
| trade function, `cache.get_price(t) is None` | (trade code) | 400 | `No price available for XYZ` |

`str(exc)` is already the exact `detail` string for all three exception classes.

### 3.5 Choosing the source — `factory.py`

```python
import logging
import os

from .base import MarketDataSource
from .cache import PriceCache

log = logging.getLogger(__name__)
MIN_POLL_SECONDS = 2.0


def create_market_source(cache: PriceCache) -> MarketDataSource:
    """MASSIVE_API_KEY set and non-empty -> MassiveSource, else the simulator.
    Call after python-dotenv has loaded the project-root .env."""
    api_key = os.getenv("MASSIVE_API_KEY", "").strip()
    if api_key:
        from .massive import MassiveSource
        try:
            poll = float(os.getenv("MASSIVE_POLL_SECONDS") or 15)
        except ValueError:
            log.warning("MASSIVE_POLL_SECONDS is not a number; using 15")
            poll = 15.0
        return MassiveSource(cache, api_key=api_key, poll_seconds=max(poll, MIN_POLL_SECONDS))
    from .simulator import SimulatorSource
    return SimulatorSource(cache)
```

The imports are lazy so a simulator-only run never imports `httpx`. The minimum poll of 2 s stops a typo like `MASSIVE_POLL_SECONDS=0.1` from hammering the API.

### 3.6 Package exports — `__init__.py`

```python
"""Market data layer. Everything other backend modules may import is re-exported here."""
from .base import MarketDataSource, MarketDataUnavailableError, UnknownTickerError
from .cache import PriceCache
from .factory import create_market_source
from .models import PriceEntry
from .stream import router as stream_router
from .tickers import InvalidTickerError, normalize_ticker

__all__ = [
    "InvalidTickerError", "MarketDataSource", "MarketDataUnavailableError", "PriceCache",
    "PriceEntry", "UnknownTickerError", "create_market_source", "normalize_ticker", "stream_router",
]
```

---

## 4. Lifecycle of the priced set

The priced set is **watchlist ∪ open positions** (PLAN.md §6). The source knows nothing about the database; the app keeps the two in step at four points:

| Event | Market call | Order |
| ----- | ----------- | ----- |
| App startup | `await market.start(watchlist ∪ positions)` | after `init_db()`, before the snapshot task and before serving |
| `POST /api/watchlist`, LLM `add` | `await market.add_ticker(t)` | **before** the DB insert; if it raises, nothing is inserted |
| `DELETE /api/watchlist/{t}`, LLM `remove` | `release_if_unused(t)` | after the row is deleted |
| Sell that deletes the position | `release_if_unused(t)` | after the trade transaction commits |
| Buy | none | only an already-priced ticker can be bought |

A removed ticker that is added again is re-seeded, which resets `session_open` (PLAN.md §6). Section 8 has the code.

---

## 5. Simulator — `simulator.py`

### 5.1 Model in brief

Full rationale in `MARKET_SIMULATOR.md`; this is what the code implements.

- **GBM, exact step:** `S ← S·exp((μ − σ²/2)·Δt + σ·√Δt·Z)`. Never negative; % moves scale with price.
- **Time scale:** simulated time runs `SPEED = 20×` wall clock over a 252 × 6.5 h trading year. Δt per *move* = `0.5 s × 20 / 5,896,800 s / (1/3) ≈ 5.09e-6` years. For σ = 30 % that is ±0.07 % per move, ±0.43 % per minute, ±3.3 % per hour.
- **Sparse ticks:** each tick, each ticker moves with probability ⅓ (~3 of 10 per tick), so the grid doesn't strobe.
- **Correlation:** `Z_i = β_m·M + β_s·F_sector + √(1−β_m²−β_s²)·ε_i`, still exactly N(0,1). Tech–tech correlation 0.50, tech–finance 0.25.
- **Events:** each ticker each tick has a 0.0005 chance of a ±2–5 % jump (about one per 100 s across 10 tickers), logged at INFO.
- **Publishing:** full precision internally, published rounded to cents, floored at $1.00. A mover whose rounded price didn't change is not published, so the cache sees only real moves.
- **Seeds:** a table of known tickers; anything else gets a stable SHA-256 seed in $50–$300 (`XYZ` → 80.26, `ZZZZ` → 201.25), σ = 30 %, sector `other`.

### 5.2 Code

```python
"""GBM market simulator: the default MarketDataSource (no MASSIVE_API_KEY)."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import math
import random
from collections.abc import Iterable
from dataclasses import dataclass

from .base import MarketDataSource
from .cache import PriceCache

log = logging.getLogger(__name__)

TICK_SECONDS = 0.5
SECONDS_PER_YEAR = 252 * 6.5 * 3600   # trading seconds in a year
SPEED = 20.0                          # simulated seconds per wall-clock second
MOVE_FRACTION = 1 / 3                 # share of tickers that move each tick
EVENT_PROB = 0.0005                   # per ticker per tick
EVENT_MIN, EVENT_MAX = 0.02, 0.05
PRICE_FLOOR = 1.0
DEFAULT_VOL, DEFAULT_DRIFT = 0.30, 0.05


@dataclass(frozen=True)
class TickerSpec:
    seed_price: float
    volatility: float
    drift: float = DEFAULT_DRIFT
    sector: str = "other"


SECTOR_LOADINGS: dict[str, tuple[float, float]] = {   # (beta_market, beta_sector)
    "tech": (0.50, 0.50),
    "finance": (0.50, 0.40),
    "consumer": (0.40, 0.35),
    "energy": (0.35, 0.55),
    "auto": (0.45, 0.30),
    "crypto": (0.30, 0.60),
    "other": (0.40, 0.00),
}

KNOWN_TICKERS: dict[str, TickerSpec] = {
    # default watchlist
    "AAPL": TickerSpec(190, 0.25, sector="tech"),
    "GOOGL": TickerSpec(175, 0.28, sector="tech"),
    "MSFT": TickerSpec(420, 0.24, sector="tech"),
    "AMZN": TickerSpec(185, 0.30, sector="tech"),
    "TSLA": TickerSpec(250, 0.55, sector="auto"),
    "NVDA": TickerSpec(180, 0.45, sector="tech"),
    "META": TickerSpec(600, 0.35, sector="tech"),
    "JPM": TickerSpec(240, 0.20, sector="finance"),
    "V": TickerSpec(330, 0.18, sector="finance"),
    "NFLX": TickerSpec(110, 0.35, sector="tech"),
    # other well-known symbols users are likely to add
    "AMD": TickerSpec(160, 0.45, sector="tech"),
    "INTC": TickerSpec(35, 0.40, sector="tech"),
    "ORCL": TickerSpec(200, 0.35, sector="tech"),
    "CRM": TickerSpec(260, 0.32, sector="tech"),
    "MA": TickerSpec(520, 0.20, sector="finance"),
    "BAC": TickerSpec(45, 0.25, sector="finance"),
    "GS": TickerSpec(550, 0.25, sector="finance"),
    "PYPL": TickerSpec(70, 0.35, sector="finance"),
    "BRK.B": TickerSpec(480, 0.15, sector="finance"),
    "WMT": TickerSpec(100, 0.18, sector="consumer"),
    "KO": TickerSpec(70, 0.15, sector="consumer"),
    "DIS": TickerSpec(110, 0.25, sector="consumer"),
    "NKE": TickerSpec(75, 0.30, sector="consumer"),
    "MCD": TickerSpec(300, 0.18, sector="consumer"),
    "XOM": TickerSpec(115, 0.25, sector="energy"),
    "CVX": TickerSpec(155, 0.25, sector="energy"),
    "COIN": TickerSpec(300, 0.70, sector="crypto"),
}


def stable_seed_price(sym: str) -> float:
    """$50.00-$300.00, identical on every process and machine (unlike built-in hash())."""
    return 50 + int(hashlib.sha256(sym.encode()).hexdigest(), 16) % 25001 / 100


def spec_for(sym: str) -> TickerSpec:
    return KNOWN_TICKERS.get(sym) or TickerSpec(stable_seed_price(sym), DEFAULT_VOL)


class GBMEngine:
    """Pure price engine: no asyncio, no clock, no cache. Deterministic for a seeded rng."""

    def __init__(self, rng: random.Random | None = None, *, speed: float = SPEED,
                 move_fraction: float = MOVE_FRACTION, event_prob: float = EVENT_PROB) -> None:
        self.rng = rng or random.Random()
        self.move_fraction = move_fraction
        self.event_prob = event_prob
        # Δt per move, in years. A mover takes the whole time since its expected last move,
        # so variance per wall-clock second does not depend on move_fraction.
        self.dt = TICK_SECONDS * speed / SECONDS_PER_YEAR / max(move_fraction, 1e-9)
        self._specs: dict[str, TickerSpec] = {}
        self._price: dict[str, float] = {}       # full precision
        self._published: dict[str, float] = {}   # last value handed out (cents)

    def add(self, sym: str) -> float:
        """Start simulating sym (idempotent). Returns its current published price."""
        if sym not in self._specs:
            spec = spec_for(sym)
            self._specs[sym] = spec
            self._price[sym] = float(spec.seed_price)
            self._published[sym] = round(self._price[sym], 2)
        return self._published[sym]

    def remove(self, sym: str) -> None:
        for d in (self._specs, self._price, self._published):
            d.pop(sym, None)

    def step(self) -> dict[str, float]:
        """Advance one tick. Returns {sym: new published price} for tickers whose price changed."""
        if not self._specs:
            return {}
        gauss, rand = self.rng.gauss, self.rng.random
        market = gauss(0, 1)
        sector_shock: dict[str, float] = {}
        touched: list[str] = []

        for sym, spec in self._specs.items():
            moved = False
            if rand() < self.move_fraction:
                bm, bs = SECTOR_LOADINGS.get(spec.sector, SECTOR_LOADINGS["other"])
                if spec.sector not in sector_shock:          # drawn lazily, once per sector per tick
                    sector_shock[spec.sector] = gauss(0, 1)
                z = bm * market + bs * sector_shock[spec.sector] + math.sqrt(1 - bm * bm - bs * bs) * gauss(0, 1)
                sigma = spec.volatility
                self._price[sym] *= math.exp((spec.drift - sigma * sigma / 2) * self.dt
                                             + sigma * math.sqrt(self.dt) * z)
                moved = True
            if rand() < self.event_prob:
                jump = self.rng.uniform(EVENT_MIN, EVENT_MAX) * self.rng.choice((1, -1))
                self._price[sym] *= 1 + jump
                log.info("sim event: %s %+.1f%%", sym, jump * 100)
                moved = True
            if moved:
                self._price[sym] = max(self._price[sym], PRICE_FLOOR)
                touched.append(sym)

        changes: dict[str, float] = {}
        for sym in touched:
            published = round(self._price[sym], 2)
            if published != self._published[sym]:
                self._published[sym] = published
                changes[sym] = published
        return changes


class SimulatorSource(MarketDataSource):
    def __init__(self, cache: PriceCache, engine: GBMEngine | None = None,
                 tick_seconds: float = TICK_SECONDS) -> None:
        super().__init__(cache)
        self.engine = engine or GBMEngine()
        self.tick_seconds = tick_seconds
        self._task: asyncio.Task | None = None

    async def start(self, tickers: Iterable[str]) -> None:
        for sym in tickers:
            await self.add_ticker(sym)
        self._task = asyncio.create_task(self._run(), name="market-simulator")
        log.info("Market data: simulator (%d tickers)", len(self.cache.tickers()))

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def add_ticker(self, ticker: str) -> None:
        if self.cache.get(ticker) is None:
            self.cache.seed(ticker, self.engine.add(ticker))   # session_open = seed price

    async def remove_ticker(self, ticker: str) -> None:
        self.engine.remove(ticker)
        self.cache.remove(ticker)

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.tick_seconds)
            try:
                for sym, price in self.engine.step().items():
                    self.cache.update(sym, price)
            except Exception:                        # one bad tick must not kill the feed
                log.exception("simulator tick failed")
```

Design points:

- `GBMEngine` is pure (no asyncio, no clock, no cache), so tests drive it step by step with a seeded `random.Random`. `SimulatorSource` is the thin async glue.
- `add_ticker`/`remove_ticker` run on the same loop as `_run`, between ticks, so the engine and the cache never disagree mid-tick.
- `step()` is microseconds for dozens of tickers; it does not need `to_thread`.
- The period is 0.5 s plus the step time. Drift-free scheduling is unnecessary.
- Prices are not persisted. A restart starts from seed prices again; PLAN.md §6 accepts this. Do not "fix" it.

### 5.3 Example: watching the engine

```python
import random
from app.market.simulator import GBMEngine

engine = GBMEngine(random.Random(42))
for t in ["AAPL", "MSFT", "JPM", "XYZ"]:
    print(t, engine.add(t))          # AAPL 190.0, MSFT 420.0, JPM 240.0, XYZ 80.26

for _ in range(4):
    print(engine.step())             # {'XYZ': 80.25}  {'MSFT': 419.67}  {'AAPL': 190.16}  {'XYZ': 80.29}
```

Only the tickers whose published price changed appear in each dict, and that is exactly what `SimulatorSource` writes to the cache.

---

## 6. Massive API source

### 6.1 Two modes

The plan behind the key decides what is possible (MASSIVE_API.md §3), and the source discovers it from the first response:

| Mode | Chosen when | Price | `session_open` | Refresh | Calls |
| ---- | ----------- | ----- | -------------- | ------- | ----- |
| `snapshot` | snapshot call succeeds (Starter+) | `lastTrade.p` → `min.c` → `day.c` → `prevDay.c`, first > 0 | `prevDay.c` | every `MASSIVE_POLL_SECONDS` (15) | 1 per poll (per 100 tickers) + 1 per add |
| `eod` | snapshot call returns **403** (free Basic) | latest session's close (`D1.c`) | the session before's close (`D0.c`), else `D1.o` | hourly check | 2–4 at start, then 1 per new session; adds are free |
| `unknown` | no call has succeeded yet | – | – | retry every poll interval | – |

```
                 snapshot call OK
   ┌─────────┐ ─────────────────────► ┌──────────┐
   │ unknown │                        │ snapshot │  (403 later = logged poll failure,
   └─────────┘ ─────────────────────► └──────────┘   no mode change)
     │  ▲        snapshot call 403    ┌──────────┐
     │  └─ network error / 5xx        │   eod    │  (for the life of the process)
     │     (stay, retry next poll)    └──────────┘
     └──────────────────────────────────────▲
```

Once a mode is chosen it never changes, so a transient 403 on a paid key can't demote it to EOD.

### 6.2 REST helpers — `massive_api.py`

Stateless functions over `httpx.AsyncClient`. The official SDK is synchronous and would block the loop, so it isn't used.

```python
"""Thin async client for the three Massive REST endpoints FinAlly uses (MASSIVE_API.md §7.1).
Pure functions over httpx; no state, no cache. HTTP errors propagate as httpx exceptions."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

BASE_URL = "https://api.massive.com"
SNAPSHOT_PATH = "/v2/snapshot/locale/us/markets/stocks/tickers"
GROUPED_PATH = "/v2/aggs/grouped/locale/us/market/stocks/{day}"
MARKET_TZ = ZoneInfo("America/New_York")   # needs the `tzdata` package on slim images


def make_client(api_key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {api_key}"},   # header, not ?apiKey=, so the key stays out of logs
        timeout=10.0,
        transport=transport,
    )


# ---------- snapshot mode (Starter plan and above) ----------

async def fetch_snapshots(client: httpx.AsyncClient, tickers: list[str]) -> dict[str, dict]:
    """One call for all tickers. {ticker: raw snapshot}; unknown tickers are simply absent.
    Never call with an empty list: an empty `tickers` param returns the whole market."""
    if not tickers:
        raise ValueError("fetch_snapshots needs at least one ticker")
    resp = await client.get(SNAPSHOT_PATH, params={"tickers": ",".join(tickers)})
    resp.raise_for_status()
    return {t["ticker"]: t for t in resp.json().get("tickers") or [] if "ticker" in t}


def _positive(value) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def current_price(snap: dict) -> float | None:
    """lastTrade -> minute bar -> day bar -> previous close; first value present and > 0.
    Zeros appear right after the overnight reset, so 0 counts as missing."""
    for value in (
        (snap.get("lastTrade") or {}).get("p"),
        (snap.get("min") or {}).get("c"),
        (snap.get("day") or {}).get("c"),
        (snap.get("prevDay") or {}).get("c"),
    ):
        if (v := _positive(value)) is not None:
            return v
    return None


def previous_close(snap: dict) -> float | None:
    return _positive((snap.get("prevDay") or {}).get("c"))


# ---------- end-of-day mode (free Basic plan) ----------

async def fetch_grouped_daily(client: httpx.AsyncClient, day: date) -> dict[str, dict]:
    """Every US stock's daily bar for one date, in one call. {} when there was no session
    (holiday) or the plan cannot see that date yet (403)."""
    resp = await client.get(GROUPED_PATH.format(day=day.isoformat()), params={"adjusted": "true"})
    if resp.status_code == 403:
        return {}
    resp.raise_for_status()
    return {bar["T"]: bar for bar in resp.json().get("results") or [] if "T" in bar}


def market_today() -> date:
    return datetime.now(MARKET_TZ).date()


def previous_weekday(d: date) -> date:
    """The closest Mon-Fri strictly before d (holidays are discovered by an empty result)."""
    d -= timedelta(days=1)
    while d.weekday() >= 5:   # 5 = Saturday, 6 = Sunday
        d -= timedelta(days=1)
    return d


async def latest_session(client: httpx.AsyncClient, before: date, max_calls: int = 5) -> tuple[date, dict[str, dict]]:
    """The newest trading day strictly before `before` that has data. Weekends cost no
    calls; each holiday costs one. Raises LookupError if nothing is found in max_calls."""
    d = before
    for _ in range(max_calls):
        d = previous_weekday(d)
        if bars := await fetch_grouped_daily(client, d):
            return d, bars
    raise LookupError(f"no end-of-day data in the {max_calls} weekdays before {before}")
```

Parsing examples (shapes from MASSIVE_API.md §4.1):

```python
current_price({"lastTrade": {"p": 190.12}, "min": {"c": 190.0}, "prevDay": {"c": 189.5}})   # 190.12  Developer+
current_price({"min": {"c": 421.0}, "day": {"c": 420.5}, "prevDay": {"c": 418.0}})          # 421.0   Starter (no lastTrade)
current_price({"lastTrade": {"p": 0}, "min": {"c": 0}, "day": {"c": 0}, "prevDay": {"c": 175.0}})  # 175.0  just after the overnight reset
previous_close({"prevDay": {"c": 189.5}})                                                   # 189.5   → session_open
previous_weekday(date(2026, 11, 30))                                                        # 2026-11-27 (Mon → Fri)
```

### 6.3 The source — `massive.py`

```python
"""MassiveSource: real prices from the Massive (ex-Polygon) REST API.

Two modes, decided by the first successful call:
  snapshot  Starter plan and above. One multi-ticker snapshot call per poll.
  eod       Free Basic plan (snapshot call answers 403). Daily bars, refreshed hourly.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

import httpx

from .base import MarketDataSource, MarketDataUnavailableError, UnknownTickerError
from .cache import PriceCache
from .massive_api import (
    current_price, fetch_grouped_daily, fetch_snapshots, latest_session,
    make_client, market_today, previous_close, previous_weekday,
)

log = logging.getLogger(__name__)

Mode = Literal["unknown", "snapshot", "eod"]
CHUNK = 100                    # tickers per snapshot call; FinAlly normally needs one call
PROBE_TICKER = "AAPL"          # used only to detect the plan when nothing is priced yet
EOD_REFRESH_SECONDS = 3600.0
MAX_BACKOFF_SECONDS = 300.0
RATE_LIMIT_RETRY_SECONDS = 60  # eod mode: the free tier's limit is per minute


@dataclass
class EodDays:
    d1: date                   # latest session with data
    bars1: dict[str, dict]
    d0: date                   # the session before it
    bars0: dict[str, dict]

    def price(self, sym: str) -> tuple[float | None, float | None]:
        """(price, session_open) for sym: latest close, and the close the session before
        (falling back to the latest session's open if sym didn't trade on d0)."""
        bar = self.bars1.get(sym)
        if not bar or not bar.get("c"):
            return None, None
        prev = (self.bars0.get(sym) or {}).get("c") or bar.get("o")
        return float(bar["c"]), float(prev) if prev else None


class MassiveSource(MarketDataSource):
    def __init__(self, cache: PriceCache, *, api_key: str = "", poll_seconds: float = 15.0,
                 client: httpx.AsyncClient | None = None,
                 today: Callable[[], date] = market_today) -> None:
        super().__init__(cache)
        self._client = client or make_client(api_key)    # tests inject httpx.MockTransport
        self._poll = poll_seconds
        self._today = today
        self._wanted: set[str] = set()   # the priced set, including tickers not priced yet
        self._mode: Mode = "unknown"
        self._eod: EodDays | None = None
        self._task: asyncio.Task | None = None
        self._auth_logged = False

    @property
    def mode(self) -> Mode:
        return self._mode

    def tickers(self) -> set[str]:
        return set(self._wanted)

    # ---------------- lifecycle ----------------

    async def start(self, tickers: Iterable[str]) -> None:
        self._wanted.update(tickers)
        try:
            await self._refresh()
        except Exception as e:           # start() must not raise for network problems
            self._log_failure(e)
        missing = sorted(self._wanted - self.cache.tickers())
        log.info("Market data: Massive (%s mode, %d tickers priced)", self._mode, len(self.cache.tickers()))
        if missing:
            log.warning("Massive: not priced yet: %s", ", ".join(missing))
        self._task = asyncio.create_task(self._run(), name="market-massive")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self._client.aclose()      # idempotent in httpx

    # ---------------- priced-set changes ----------------

    async def add_ticker(self, ticker: str) -> None:
        if self.cache.get(ticker) is not None:
            self._wanted.add(ticker)
            return
        try:
            if self._mode == "unknown" or (self._mode == "eod" and self._eod is None):
                await self._refresh()                         # settles the mode first
            if self._mode == "eod":
                price, session_open = self._eod.price(ticker)  # stored day: no API call
            else:
                snap = (await fetch_snapshots(self._client, [ticker])).get(ticker)
                price = current_price(snap) if snap else None
                session_open = previous_close(snap) if snap else None
        except (httpx.HTTPError, LookupError) as e:
            self._log_failure(e)
            raise MarketDataUnavailableError(ticker) from e
        if price is None:
            raise UnknownTickerError(ticker)
        self._wanted.add(ticker)
        if self.cache.get(ticker) is None:   # a concurrent add/poll may have seeded it meanwhile
            self.cache.seed(ticker, price, session_open)

    async def remove_ticker(self, ticker: str) -> None:
        self._wanted.discard(ticker)
        self.cache.remove(ticker)

    # ---------------- polling ----------------

    def _interval(self) -> float:
        return EOD_REFRESH_SECONDS if self._mode == "eod" else self._poll

    async def _run(self) -> None:
        delay = self._interval()
        while True:
            await asyncio.sleep(delay)
            try:
                await self._refresh()
                delay = self._interval()
            except httpx.HTTPStatusError as e:
                self._log_failure(e)
                if e.response.status_code == 429:
                    delay = (RATE_LIMIT_RETRY_SECONDS if self._mode == "eod"
                             else min(delay * 2, MAX_BACKOFF_SECONDS))
                else:
                    delay = self._interval()
            except Exception as e:       # network errors, bad JSON: keep the last good prices
                self._log_failure(e)
                delay = self._interval()

    async def _refresh(self) -> None:
        """One poll in the current mode. In 'unknown' mode the snapshot call doubles as
        plan detection: 403 switches to eod for the life of the process."""
        if self._mode != "eod":
            try:
                await self._refresh_snapshots()
                self._mode = "snapshot"
                return
            except httpx.HTTPStatusError as e:
                if e.response.status_code != 403 or self._mode == "snapshot":
                    raise
                log.warning("Massive: plan has no snapshot access, using end-of-day prices")
                self._mode = "eod"
        await self._refresh_eod()

    async def _refresh_snapshots(self) -> None:
        tickers = sorted(self._wanted)
        if not tickers:
            if self._mode == "unknown":
                await fetch_snapshots(self._client, [PROBE_TICKER])   # detect plan only
            return
        for i in range(0, len(tickers), CHUNK):
            snaps = await fetch_snapshots(self._client, tickers[i:i + CHUNK])
            for sym, snap in snaps.items():
                self._apply(sym, current_price(snap), previous_close(snap))

    async def _refresh_eod(self) -> None:
        if self._eod is None:
            d1, bars1 = await latest_session(self._client, before=self._today())
            d0, bars0 = await latest_session(self._client, before=d1)
            self._eod = EodDays(d1, bars1, d0, bars0)
            log.info("Massive EOD: prices from %s, change vs %s", d1, d0)
        else:
            candidate = previous_weekday(self._today())
            if candidate <= self._eod.d1:
                return                                   # nothing newer can exist yet: no call
            bars = await fetch_grouped_daily(self._client, candidate)
            if not bars:
                return                                   # holiday or not published yet; retry next hour
            self._eod = EodDays(candidate, bars, self._eod.d1, self._eod.bars1)
            log.info("Massive EOD: rolled to %s", candidate)
        for sym in list(self._wanted):
            self._apply(sym, *self._eod.price(sym))

    def _apply(self, sym: str, price: float | None, session_open: float | None) -> None:
        """Write one result. Ignores tickers removed while the poll was in flight."""
        if sym not in self._wanted or price is None:
            return
        if self.cache.get(sym) is None:
            self.cache.seed(sym, price, session_open)     # was unpriced (e.g. startup failure)
        else:
            self.cache.update(sym, price)                 # no-op if unchanged
            if session_open:
                self.cache.set_session_open(sym, session_open)

    def _log_failure(self, e: Exception) -> None:
        if isinstance(e, httpx.HTTPStatusError):
            status = e.response.status_code
            if status == 401:
                if not self._auth_logged:
                    log.error("Massive: MASSIVE_API_KEY was rejected (401); prices will not update")
                    self._auth_logged = True
                return
            log.warning("Massive request failed: HTTP %s", status)
        else:
            log.warning("Massive request failed: %s", e)   # httpx messages never contain the header
```

### 6.4 How it behaves

**Startup, paid key, `["AAPL", "MSFT"]`:** one snapshot call → mode `snapshot`, both seeded with `session_open = prevDay.c` → poll task starts, first poll 15 s later.

**Startup, free key, Monday 2026-11-30 (ET):**

```
GET /v2/snapshot/...?tickers=AAPL,MSFT        403 → mode eod
GET /v2/aggs/grouped/.../2026-11-27           Fri: results → D1
GET /v2/aggs/grouped/.../2026-11-26           Thanksgiving: empty
GET /v2/aggs/grouped/.../2026-11-25           Wed: results → D0
```

Four calls, inside the free tier's 5/min. Weekends are skipped locally without a call. Then:

- `add_ticker("NVDA")` looks NVDA up in the stored D1. **No call.** Not in D1 → `UnknownTickerError`.
- Hourly, on Monday: newest possible session is Fri 11-27 = D1 → **no call**.
- Tuesday 12-01: newest possible is Mon 11-30 > D1 → one call → shift (`D0 = 11-27`, `D1 = 11-30`) → `cache.update` and `set_session_open` for every priced ticker. The grid flashes once, which is correct for a new day's close.

**Startup with the network down:** `start()` logs a warning and returns, mode `unknown`, nothing cached. Every ticker stays in `tickers()`. The next poll (15 s) detects the mode and seeds them all. Meanwhile trades in those tickers fail with "No price available", and `/api/portfolio` falls back to `avg_cost` (PLAN.md §8).

**Failures during polling** never touch the cache. SSE keeps sending the last good prices:

| Failure | Log | Next attempt |
| ------- | --- | ------------ |
| 401 | one ERROR (`MASSIVE_API_KEY was rejected`), then silent | normal interval |
| 429, snapshot mode | WARNING | interval doubles: 15 → 30 → 60 → 120 → 240 → 300 (cap), reset after a success |
| 429, eod mode | WARNING | 60 s |
| 403 in snapshot mode, 5xx, timeout, bad JSON | WARNING | normal interval |

**`add_ticker` in snapshot mode** makes the immediate one-off fetch PLAN.md §6 requires, which doubles as validation: ticker absent from the response → `UnknownTickerError` (400 "Invalid ticker"); transport/HTTP failure → `MarketDataUnavailableError` (400 "No price available"). Neither adds the ticker.

**Races** (all on one loop, interleaving only at `await`):

- A poll in flight while a ticker is removed: `_apply` checks `_wanted`, so the late result is dropped.
- Two concurrent `add_ticker` calls for one ticker: the second re-checks the cache after its `await` and doesn't re-seed.
- A poll seeds a ticker while `add_ticker` is awaiting its fetch: same re-check.

### 6.5 Manual smoke test against the real API

Not a unit test (never call Massive from tests). With a key in `.env`:

```bash
cd backend && uv run python -c "
import asyncio, logging, os
from dotenv import load_dotenv; load_dotenv('../.env')
from app.market import PriceCache
from app.market.massive import MassiveSource
logging.basicConfig(level=logging.INFO)
async def main():
    cache = PriceCache(); src = MassiveSource(cache, api_key=os.environ['MASSIVE_API_KEY'])
    await src.start(['AAPL', 'MSFT', 'NVDA'])
    print(src.mode, cache.snapshot())
    await src.stop()
asyncio.run(main())"
```

Expect `snapshot` on Starter and above and `eod` on a free key, with three priced tickers either way.

---

## 7. SSE stream — `stream.py`

```python
import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from .cache import PriceCache

router = APIRouter()
PUSH_INTERVAL = 0.5
RETRY_MS = 1000


async def price_events(cache: PriceCache, is_disconnected: Callable[[], Awaitable[bool]],
                       interval: float = PUSH_INTERVAL) -> AsyncIterator[str]:
    """SSE frames: a retry hint, then one unnamed data event per interval with every priced ticker."""
    yield f"retry: {RETRY_MS}\n\n"
    while not await is_disconnected():
        yield f"data: {json.dumps(cache.snapshot(), separators=(',', ':'))}\n\n"
        await asyncio.sleep(interval)


@router.get("/api/stream/prices")
async def stream_prices(request: Request) -> StreamingResponse:
    return StreamingResponse(
        price_events(request.app.state.cache, request.is_disconnected),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )
```

On the wire (one frame every ~500 ms, compact JSON, every priced ticker):

```
retry: 1000

data: {"AAPL":{"ticker":"AAPL","price":189.92,"previous_price":190.0,"session_open":190.0,"change_pct":-0.0421,"direction":"down","timestamp":1796284773.65},"MSFT":{...}}

data: {...}
```

- One unnamed `data:` event per interval, as PLAN.md §8 requires. It is sent even when nothing moved; that doubles as the keep-alive, and an unchanged `timestamp` tells the frontend not to append a chart point.
- The push rate doesn't depend on the source. In Massive mode it re-sends the cached values between polls (PLAN.md §6).
- The payload is every **priced** ticker, which may include held tickers that aren't watched. An empty set sends `data: {}`.
- `retry: 1000` makes `EventSource` reconnect after 1 s instead of the browser default (~3 s), so the status dot recovers quickly in the E2E resilience test.
- `X-Accel-Buffering: no` stops a reverse proxy (App Runner, nginx) from buffering the stream.
- Each connection serialises the cache itself. That is ~2 KB per frame for 10 tickers; with a single user there is no need to share one serialisation between clients.

---

## 8. Wiring into the FastAPI app

### 8.1 Lifespan and startup order (PLAN.md §6)

```python
# app/main.py
import asyncio
import contextlib
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.market import PriceCache, create_market_source, stream_router

load_dotenv(Path(__file__).resolve().parents[2] / ".env")   # project-root .env; real env vars win


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()                                                # 1. schema + seed
    cache = PriceCache()
    market = create_market_source(cache)
    await market.start(load_priced_tickers())                # 2. watchlist ∪ positions, seeded
    snapshots = asyncio.create_task(snapshot_loop(cache))    # 3. every 30 s
    app.state.cache, app.state.market = cache, market
    try:
        yield                                                # 4. serve requests
    finally:
        snapshots.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await snapshots
        await market.stop()


app = FastAPI(lifespan=lifespan)
app.include_router(stream_router)
# ... portfolio, watchlist, chat, health routers ...
app.mount("/", StaticFiles(directory="static", html=True), name="static")   # last
```

`load_priced_tickers()`:

```python
def load_priced_tickers(user_id: str = "default") -> list[str]:
    rows = db.execute(
        "SELECT ticker FROM watchlist WHERE user_id = ? "
        "UNION SELECT ticker FROM positions WHERE user_id = ?",
        (user_id, user_id),
    ).fetchall()
    return [r[0] for r in rows]
```

### 8.2 Dependencies

```python
from fastapi import Request
from app.market import MarketDataSource, PriceCache


def get_cache(request: Request) -> PriceCache:
    return request.app.state.cache


def get_market(request: Request) -> MarketDataSource:
    return request.app.state.market
```

### 8.3 Watchlist routes

One helper adds a ticker for both the REST route and the LLM `add` action, so both get the same validation and errors:

```python
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.market import (
    InvalidTickerError, MarketDataUnavailableError, UnknownTickerError, normalize_ticker,
)

router = APIRouter()


class TickerIn(BaseModel):
    ticker: str


class WatchlistError(Exception):
    """Business-rule failure; str(e) is the 400 detail / the chat action's error."""


async def add_to_watchlist(db, market, cache, raw: str, user_id: str = "default") -> dict:
    try:
        ticker = normalize_ticker(raw)
        await market.add_ticker(ticker)          # priced in the cache after this line
    except (InvalidTickerError, UnknownTickerError, MarketDataUnavailableError) as e:
        raise WatchlistError(str(e)) from e
    row = insert_watchlist_row_if_missing(db, user_id, ticker)   # INSERT OR IGNORE, then SELECT
    return watchlist_item(cache, ticker, row["added_at"])


def watchlist_item(cache, ticker: str, added_at: str) -> dict:
    entry = cache.get(ticker)
    return {
        "ticker": ticker,
        "price": entry.price if entry else None,
        "session_open": entry.session_open if entry else None,
        "change_pct": entry.change_pct if entry else None,
        "added_at": added_at,
    }


async def release_if_unused(db, market, ticker: str, user_id: str = "default") -> None:
    """Keep the priced set = watchlist ∪ positions after something was removed."""
    watched = db.execute("SELECT 1 FROM watchlist WHERE user_id=? AND ticker=?", (user_id, ticker)).fetchone()
    held = db.execute("SELECT 1 FROM positions WHERE user_id=? AND ticker=?", (user_id, ticker)).fetchone()
    if not watched and not held:
        await market.remove_ticker(ticker)


@router.post("/api/watchlist")
async def post_watchlist(body: TickerIn, db=Depends(get_db), market=Depends(get_market), cache=Depends(get_cache)):
    try:
        return await add_to_watchlist(db, market, cache, body.ticker)
    except WatchlistError as e:
        raise HTTPException(400, str(e))


@router.delete("/api/watchlist/{ticker}", status_code=204)
async def delete_watchlist(ticker: str, db=Depends(get_db), market=Depends(get_market)):
    sym = ticker.strip().upper()
    if not delete_watchlist_row(db, "default", sym):          # returns rowcount
        raise HTTPException(404, f"{sym} is not on the watchlist")
    await release_if_unused(db, market, sym)
    return Response(status_code=204)


@router.get("/api/watchlist")
async def get_watchlist(db=Depends(get_db), cache=Depends(get_cache)):
    rows = db.execute(
        "SELECT ticker, added_at FROM watchlist WHERE user_id='default' ORDER BY added_at"
    ).fetchall()
    return [watchlist_item(cache, r["ticker"], r["added_at"]) for r in rows]
```

### 8.4 Trades and portfolio read the cache

The shared trade function (PLAN.md §7) reads the price after the ticker check and before the quantity check, once, and uses it for both the cash check and the fill:

```python
def execute_trade(db, cache, raw_ticker: str, side: str, quantity: float, user_id="default") -> dict:
    ticker = normalize_ticker(raw_ticker)                      # (1) InvalidTickerError → 400
    price = cache.get_price(ticker)                            # (2)
    if price is None:
        raise TradeError(f"No price available for {ticker}")
    # (3) quantity, (4) cash/shares, inside BEGIN IMMEDIATE ... (portfolio design)
```

After a sell commits and deletes the position row, the route calls `await release_if_unused(db, market, ticker)`. A ticker that is still watched stays priced.

`/api/portfolio` uses `cache.get_price(t)` for each position, falling back to `avg_cost` when it is `None`. The 30 s snapshot task does the same.

### 8.5 Process settings

- Uvicorn: add `--timeout-graceful-shutdown 5` to the Dockerfile `CMD`. An open `EventSource` keeps its connection alive indefinitely, and without a timeout `docker stop` waits for its own 10 s kill instead of shutting down cleanly.
- Run a **single worker**. The cache and the source live in process memory; several workers would each run their own simulator with diverging prices.
- Log level INFO shows the chosen source (`Market data: simulator (10 tickers)` / `Market data: Massive (snapshot mode, 10 tickers priced)`), simulator events and Massive failures. The API key is never logged: it is sent only as a header, and `httpx` error messages contain the URL, not the headers.

---

## 9. Tests

All tests use in-memory fakes. Massive is faked with `httpx.MockTransport`; nothing calls the real API. Run with `cd backend && uv run pytest tests/market -q`. Imports below assume the files live in `tests/market/` (with an `__init__.py`).

### 9.1 Fake Massive API

```python
"""A fake Massive API on httpx.MockTransport (never call the real API from tests)."""
import json
import httpx

SNAPS = {
    "AAPL": {"ticker": "AAPL", "lastTrade": {"p": 190.12}, "min": {"c": 190.0}, "day": {"c": 189.9}, "prevDay": {"c": 189.5}},
    "MSFT": {"ticker": "MSFT", "min": {"c": 421.0}, "day": {"c": 420.5}, "prevDay": {"c": 418.0}},          # Starter: no lastTrade
    "NVDA": {"ticker": "NVDA", "lastTrade": {"p": 0}, "min": {"c": 0}, "day": {"c": 0}, "prevDay": {"c": 175.0}},  # just after reset
}
GROUPED = {
    "2026-11-27": [{"T": "AAPL", "o": 188.0, "c": 190.0}, {"T": "MSFT", "o": 419.0, "c": 421.0}, {"T": "NVDA", "o": 176, "c": 177.0}],
    "2026-11-25": [{"T": "AAPL", "o": 187.0, "c": 188.0}, {"T": "MSFT", "o": 417.0, "c": 418.0}],
    "2026-11-30": [{"T": "AAPL", "o": 190.0, "c": 192.0}, {"T": "MSFT", "o": 421.0, "c": 420.0}],
}


class FakeMassive:
    def __init__(self, *, snapshot_status=200, fail_with=None):
        self.snapshot_status = snapshot_status
        self.fail_with = fail_with           # None | int status | "network"
        self.calls: list[str] = []
        self.snaps = {k: dict(v) for k, v in SNAPS.items()}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        assert request.headers["authorization"].startswith("Bearer ")
        if self.fail_with == "network":
            raise httpx.ConnectError("boom", request=request)
        if isinstance(self.fail_with, int):
            return httpx.Response(self.fail_with, json={"status": "ERROR", "error": "x"})
        path = request.url.path
        if path == "/v2/snapshot/locale/us/markets/stocks/tickers":
            if self.snapshot_status != 200:
                return httpx.Response(self.snapshot_status, json={"status": "ERROR", "error": "NOT_AUTHORIZED"})
            wanted = request.url.params["tickers"].split(",")
            assert wanted and all(wanted)
            return httpx.Response(200, json={"status": "OK", "tickers": [self.snaps[t] for t in wanted if t in self.snaps]})
        if path.startswith("/v2/aggs/grouped/"):
            day = path.rsplit("/", 1)[1]
            return httpx.Response(200, json={"status": "OK", "results": GROUPED.get(day, [])})
        return httpx.Response(404, json={"status": "NOT_FOUND"})

    def client(self) -> httpx.AsyncClient:
        from app.market.massive_api import make_client
        return make_client("test-key", transport=httpx.MockTransport(self.handler))
```

### 9.2 Tickers and cache

```python
import json
import pytest
from app.market import InvalidTickerError, PriceCache, normalize_ticker


@pytest.mark.parametrize("raw,expected", [(" aapl ", "AAPL"), ("brk.b", "BRK.B"), ("V", "V"), ("googl", "GOOGL")])
def test_normalize_ok(raw, expected):
    assert normalize_ticker(raw) == expected


@pytest.mark.parametrize("raw", ["", "  ", "TOOLONG", "A1", "BRK.BBB", "BRK.", ".B", "AA-B"])
def test_normalize_rejects(raw):
    with pytest.raises(InvalidTickerError) as e:
        normalize_ticker(raw)
    assert str(e.value) == f"Invalid ticker: {raw.strip().upper()}"


class FakeClock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t


def test_cache_lifecycle():
    clock = FakeClock()
    cache = PriceCache(clock)
    e = cache.seed("AAPL", 190.0)
    assert (e.direction, e.change_pct, e.session_open, e.timestamp) == ("flat", 0.0, 190.0, 1000.0)
    clock.t = 1001.0
    assert cache.update("AAPL", 191.9)
    e = cache.get("AAPL")
    assert (e.previous_price, e.price, e.direction, e.timestamp) == (190.0, 191.9, "up", 1001.0)
    assert e.change_pct == pytest.approx(1.0)
    clock.t = 1002.0
    assert not cache.update("AAPL", 191.9)          # unchanged: nothing moves
    assert (e.direction, e.timestamp) == ("up", 1001.0)
    assert cache.update("AAPL", 191.0) and e.direction == "down"
    cache.remove("AAPL")
    assert not cache.update("AAPL", 200.0)          # late write after removal is ignored
    assert cache.get("AAPL") is None and cache.snapshot() == {}


def test_snapshot_shape():
    cache = PriceCache(lambda: 1764316800.5)
    cache.seed("AAPL", 189.5)
    cache.update("AAPL", 190.12)
    item = json.loads(json.dumps(cache.snapshot()))["AAPL"]
    assert set(item) == {"ticker", "price", "previous_price", "session_open", "change_pct", "direction", "timestamp"}
    assert item["direction"] == "up" and item["change_pct"] == pytest.approx(0.327, abs=1e-3)
```

### 9.3 Simulator

```python
import asyncio
import math
import random
import statistics
import pytest
from app.market import PriceCache
from app.market.simulator import GBMEngine, SimulatorSource, stable_seed_price, KNOWN_TICKERS

DEFAULT = ["AAPL", "GOOGL", "MSFT", "AMZN", "TSLA", "NVDA", "META", "JPM", "V", "NFLX"]


def test_seeds():
    assert GBMEngine().add("AAPL") == 190.0
    assert stable_seed_price("XYZ") == 80.26 and stable_seed_price("ZZZZ") == 201.25
    assert all(50 <= stable_seed_price(s) <= 300 for s in ["A", "QQQQ", "BRK.A", "ZZZZZ"])
    assert all(t in KNOWN_TICKERS for t in DEFAULT)


def test_deterministic():
    a, b = GBMEngine(random.Random(42)), GBMEngine(random.Random(42))
    for e in (a, b):
        for t in DEFAULT: e.add(t)
    assert [a.step() for _ in range(200)] == [b.step() for _ in range(200)]


def test_prices_valid_and_only_changes():
    e = GBMEngine(random.Random(1), event_prob=0.01)
    for t in DEFAULT + ["XYZ"]: e.add(t)
    last = {t: e.add(t) for t in DEFAULT + ["XYZ"]}
    for _ in range(10_000):
        for sym, p in e.step().items():
            assert p >= 1.0 and round(p, 2) == p and p != last[sym]
            last[sym] = p


def test_move_fraction():
    e = GBMEngine(random.Random(2), event_prob=0)
    for t in DEFAULT: e.add(t)
    touched = 0
    for _ in range(3000):
        before = dict(e._price); e.step()
        touched += sum(e._price[t] != before[t] for t in DEFAULT)
    assert touched / (3000 * 10) == pytest.approx(1 / 3, abs=0.05)


def test_gbm_math():
    e = GBMEngine(random.Random(3), move_fraction=1, event_prob=0)
    e.add("AAPL"); spec = KNOWN_TICKERS["AAPL"]
    rets = []
    for _ in range(20_000):
        p = e._price["AAPL"]; e.step(); rets.append(math.log(e._price["AAPL"] / p))
    sd = spec.volatility * math.sqrt(e.dt)
    assert statistics.pstdev(rets) == pytest.approx(sd, rel=0.03)
    assert abs(statistics.fmean(rets) - (spec.drift - spec.volatility**2 / 2) * e.dt) < 4 * sd / math.sqrt(20_000)


def test_correlation():
    e = GBMEngine(random.Random(4), move_fraction=1, event_prob=0)
    for t in ("AAPL", "MSFT", "JPM"): e.add(t)
    r = {t: [] for t in ("AAPL", "MSFT", "JPM")}
    for _ in range(5000):
        before = dict(e._price); e.step()
        for t in r: r[t].append(math.log(e._price[t] / before[t]))
    assert statistics.correlation(r["AAPL"], r["MSFT"]) == pytest.approx(0.50, abs=0.1)
    assert statistics.correlation(r["AAPL"], r["JPM"]) == pytest.approx(0.25, abs=0.1)


def test_events():
    e = GBMEngine(random.Random(5), move_fraction=0, event_prob=1)
    e.add("AAPL")
    for _ in range(100):
        p = e._price["AAPL"]; e.step()
        assert 0.02 <= abs(e._price["AAPL"] / p - 1) <= 0.05 + 1e-12


def test_remove_readd():
    e = GBMEngine(random.Random(6), move_fraction=1)
    e.add("AAPL"); [e.step() for _ in range(50)]
    e.remove("AAPL")
    assert e.add("AAPL") == 190.0


async def test_source_seeds_ticks_and_stops():
    cache = PriceCache()
    src = SimulatorSource(cache, GBMEngine(random.Random(7), move_fraction=1), tick_seconds=0.001)
    await src.start(["AAPL", "XYZ"])
    assert cache.get("XYZ").session_open == 80.26
    ts0 = cache.get("AAPL").timestamp
    await asyncio.sleep(0.05)
    e = cache.get("AAPL")
    assert e.timestamp > ts0 and e.previous_price != e.price
    await src.stop(); await src.stop()
```

### 9.4 Interface conformance (both sources)

```python
import httpx
import pytest
from app.market import PriceCache, MarketDataSource
from app.market.massive import MassiveSource
from app.market.simulator import SimulatorSource
from tests.market.fake_massive import FakeMassive


def make_sim(cache):
    return SimulatorSource(cache)


def make_massive(cache):
    return MassiveSource(cache, client=FakeMassive().client(), poll_seconds=3600)


@pytest.fixture(params=[make_sim, make_massive], ids=["simulator", "massive"])
async def source(request):
    cache = PriceCache()
    src: MarketDataSource = request.param(cache)
    yield src
    await src.stop()


async def test_interface(source):
    await source.start(["AAPL", "MSFT"])
    assert source.tickers() == {"AAPL", "MSFT"} == source.cache.tickers()
    await source.add_ticker("NVDA")
    assert source.cache.get_price("NVDA") is not None
    source.cache.set_session_open("NVDA", 1.0)
    await source.add_ticker("NVDA")                       # idempotent: entry untouched
    assert source.cache.get("NVDA").session_open == 1.0
    await source.remove_ticker("NVDA")
    assert "NVDA" not in source.tickers() and source.cache.get("NVDA") is None
    await source.remove_ticker("NVDA")                    # no-op
```

### 9.5 Massive source

```python
import asyncio
from datetime import date
import pytest
from app.market import PriceCache, MarketDataUnavailableError, UnknownTickerError
from app.market import massive as massive_mod
from app.market.massive import MassiveSource
from app.market.massive_api import current_price, previous_weekday
from tests.market.fake_massive import FakeMassive, SNAPS


class Today:
    def __init__(self, d): self.d = d
    def __call__(self): return self.d


def make(fake, today=date(2026, 11, 30), poll=3600):
    cache = PriceCache()
    return cache, MassiveSource(cache, client=fake.client(), poll_seconds=poll, today=Today(today))


def test_price_chain():
    assert current_price(SNAPS["AAPL"]) == 190.12      # lastTrade
    assert current_price(SNAPS["MSFT"]) == 421.0       # minute bar (Starter)
    assert current_price(SNAPS["NVDA"]) == 175.0       # zeros after reset -> prevDay
    assert current_price({}) is None
    assert previous_weekday(date(2026, 11, 30)) == date(2026, 11, 27)   # Mon -> Fri


async def test_snapshot_mode_start_and_poll():
    fake = FakeMassive()
    cache, src = make(fake)
    await src.start(["AAPL", "MSFT"])
    assert src.mode == "snapshot" and len(fake.calls) == 1
    a = cache.get("AAPL")
    assert (a.price, a.session_open) == (190.12, 189.5)
    fake.snaps["AAPL"] = {**SNAPS["AAPL"], "lastTrade": {"p": 191.0}}
    await src._refresh()
    assert (a.price, a.previous_price, a.direction) == (191.0, 190.12, "up")
    await src.stop()


async def test_add_unknown_and_network_errors():
    fake = FakeMassive()
    cache, src = make(fake)
    await src.start(["AAPL"])
    with pytest.raises(UnknownTickerError):
        await src.add_ticker("ZZZZ")
    assert "ZZZZ" not in src.tickers()
    fake.fail_with = "network"
    with pytest.raises(MarketDataUnavailableError):
        await src.add_ticker("MSFT")
    fake.fail_with = 500
    with pytest.raises(MarketDataUnavailableError):
        await src.add_ticker("MSFT")
    assert cache.get("MSFT") is None and src.tickers() == {"AAPL"}
    await src.stop()


async def test_failed_poll_keeps_cache_and_backs_off(monkeypatch):
    fake = FakeMassive()
    cache, src = make(fake, poll=10)
    await src.start(["AAPL"])
    src._task.cancel()                       # drive _run() by hand instead
    delays = []
    real_sleep = asyncio.sleep

    async def fake_sleep(d):
        delays.append(d)
        if len(delays) > 5:
            raise asyncio.CancelledError
        await real_sleep(0)
    monkeypatch.setattr(massive_mod.asyncio, "sleep", fake_sleep)
    fake.fail_with = 429
    with pytest.raises(asyncio.CancelledError):
        await src._run()
    assert delays == [10, 20, 40, 80, 160, 300]
    assert cache.get_price("AAPL") == 190.12
    await src.stop()


async def test_startup_failure_then_poll_seeds():
    fake = FakeMassive(fail_with="network")
    cache, src = make(fake)
    await src.start(["AAPL"])               # must not raise
    assert src.mode == "unknown" and cache.get("AAPL") is None and src.tickers() == {"AAPL"}
    fake.fail_with = None
    await src._refresh()
    assert src.mode == "snapshot" and cache.get_price("AAPL") == 190.12
    await src.stop()


async def test_empty_set_probes_plan():
    fake = FakeMassive(snapshot_status=403)
    cache, src = make(fake)
    await src.start([])
    assert src.mode == "eod"
    await src.stop()


async def test_remove_during_poll_is_not_resurrected():
    fake = FakeMassive()
    cache, src = make(fake)
    await src.start(["AAPL", "MSFT"])
    await src.remove_ticker("MSFT")
    src._apply("MSFT", 500.0, 400.0)          # late result for a removed ticker
    assert cache.get("MSFT") is None
    await src.stop()


async def test_eod_mode():
    fake = FakeMassive(snapshot_status=403)
    today = Today(date(2026, 11, 30))
    cache = PriceCache()
    src = MassiveSource(cache, client=fake.client(), today=today)
    await src.start(["AAPL", "MSFT"])
    assert src.mode == "eod"
    # snapshot 403, then 11-27 (found), 11-26 (holiday: empty), 11-25 (found)
    assert len(fake.calls) == 4
    a = cache.get("AAPL")
    assert (a.price, a.session_open) == (190.0, 188.0)
    n = len(fake.calls)
    await src.add_ticker("NVDA")                       # from stored day, no call
    assert len(fake.calls) == n
    assert cache.get("NVDA").session_open == 176       # not in D0 -> D1 open
    with pytest.raises(UnknownTickerError):
        await src.add_ticker("ZZZZ")
    await src._refresh()                               # same day: nothing newer, no call
    assert len(fake.calls) == n
    today.d = date(2026, 12, 1)
    await src._refresh()                               # rolls to 11-30
    assert (a.price, a.previous_price, a.session_open) == (192.0, 190.0, 190.0)
    assert cache.get("MSFT").direction == "down"
    await src.stop()
```

### 9.6 SSE generator and factory

```python
import json
from app.market import PriceCache, create_market_source
from app.market.massive import MassiveSource
from app.market.simulator import SimulatorSource
from app.market.stream import price_events


async def test_stream_frames():
    cache = PriceCache()
    cache.seed("AAPL", 190.0)
    calls = 0

    async def disconnected():
        nonlocal calls
        calls += 1
        return calls > 2
    frames = [f async for f in price_events(cache, disconnected, interval=0)]
    assert frames[0] == "retry: 1000\n\n" and len(frames) == 3
    assert frames[1].startswith("data: ") and frames[1].endswith("\n\n")
    assert json.loads(frames[1][6:])["AAPL"]["price"] == 190.0


async def test_factory(monkeypatch):
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    assert isinstance(create_market_source(PriceCache()), SimulatorSource)
    monkeypatch.setenv("MASSIVE_API_KEY", "  ")
    assert isinstance(create_market_source(PriceCache()), SimulatorSource)
    monkeypatch.setenv("MASSIVE_API_KEY", "k")
    monkeypatch.setenv("MASSIVE_POLL_SECONDS", "0.1")
    src = create_market_source(PriceCache())
    assert isinstance(src, MassiveSource) and src._poll == 2.0
    await src.stop()
```

### 9.7 Route tests elsewhere

API route tests (portfolio, watchlist, chat) should not depend on random prices. Give them a fixed-price source:

```python
from app.market import MarketDataSource, UnknownTickerError


class FakeSource(MarketDataSource):
    """Deterministic prices set by the test. Unknown symbols in `reject` raise like Massive."""

    def __init__(self, cache, prices: dict[str, float], reject: set[str] = frozenset()):
        super().__init__(cache)
        self.prices, self.reject = prices, reject

    async def start(self, tickers):
        for t in tickers:
            await self.add_ticker(t)

    async def stop(self):
        pass

    async def add_ticker(self, ticker):
        if ticker in self.reject:
            raise UnknownTickerError(ticker)
        if self.cache.get(ticker) is None:
            self.cache.seed(ticker, self.prices.get(ticker, 100.0))

    async def remove_ticker(self, ticker):
        self.cache.remove(ticker)

    def set_price(self, ticker, price):          # test helper: simulate a tick
        self.cache.update(ticker, price)
```

Inject it by building the app with a lifespan override, or by setting `app.state.market` / `app.state.cache` in a fixture before using `TestClient`.

---

## 10. Implementation checklist

1. `tickers.py`, `models.py`, `cache.py`, `base.py` → tests 9.2 pass.
2. `simulator.py` → tests 9.3 pass.
3. `stream.py`, `factory.py`, `__init__.py`, and the lifespan in `main.py` → `curl -N localhost:8000/api/stream/prices` shows a frame every ~500 ms.
4. Watchlist add/remove and trade wiring (Section 8) as the portfolio and watchlist APIs are built.
5. Stretch: `massive_api.py`, `massive.py` → tests 9.4 and 9.5 pass; smoke test 6.5 with a real key.

Definition of done for this layer: all `tests/market` tests pass; the app starts with no `MASSIVE_API_KEY` and streams 10 tickers; adding `PYPL` returns a price in the same response, and it can be traded immediately.

### Known limitations (accepted)

- Simulator prices restart from seed on every restart, so the P&L chart shows a step (PLAN.md §6).
- Snapshot mode on Starter/Developer is 15 minutes delayed; only Advanced+ is real-time.
- EOD mode prices change once per trading day; there are no flashes in between.
- Market holidays are found by an empty response, not a calendar, which costs one call per holiday on EOD startup.
