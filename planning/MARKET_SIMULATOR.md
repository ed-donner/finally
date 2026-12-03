# Market Simulator

How FinAlly simulates stock prices when no `MASSIVE_API_KEY` is set (the default). It covers the price model, the parameters, and the code structure for `backend/app/market/simulator.py`. The simulator implements the `MarketDataSource` interface from `MARKET_INTERFACE.md`; PLAN.md §6 is the requirement it satisfies.

---

## 1. Goals

| Goal                                   | How                                                                    |
| -------------------------------------- | ---------------------------------------------------------------------- |
| Prices look like real stocks           | Geometric Brownian motion (GBM): log-normal, never negative, % moves scale with price |
| The grid is lively but not a strobe    | 500 ms ticks, but each tick moves only ~⅓ of tickers                   |
| Related stocks move together           | One market factor plus one factor per sector                            |
| Occasional drama                       | Rare sudden 2–5 % jumps on a single ticker                              |
| Any valid symbol works                 | Unknown tickers get a stable, hash-derived seed price                   |
| Testable                               | Pure engine with an injectable `random.Random`; the async wrapper is a thin loop |
| No dependencies                        | Standard library only (`random`, `math`, `hashlib`, `asyncio`); no numpy |

Not a goal: realism over long horizons, market hours, or persistence. Prices restart from seed on every restart. PLAN.md §6 accepts this; do not "fix" it.

## 2. The price model

### 2.1 GBM step

For a ticker with annual drift μ and annual volatility σ, one step of length Δt (in years) is

```
S_new = S · exp( (μ − σ²/2)·Δt + σ·√Δt·Z )
```

where `Z ~ N(0, 1)`. This is the exact solution of GBM over Δt, so there is no discretisation error and `S` can never go negative. The `−σ²/2` term makes the *expected* price grow at μ.

### 2.2 Time scale

A real trading year is 252 days × 6.5 h = **5,896,800 s**. Simulating in real time would be dull: a σ = 30 % stock would move ~0.004 % per tick, less than a cent on most tickers. So simulated time runs **20× faster** than wall-clock time:

```
Δt_tick = TICK_SECONDS × SPEED / SECONDS_PER_YEAR        = 0.5 × 20 / 5,896,800
```

Only about a third of tickers move each tick. A ticker that moves takes the whole time since its expected last move, so its variance per wall-clock second doesn't depend on `MOVE_FRACTION`:

```
Δt_move = Δt_tick / MOVE_FRACTION   ≈ 5.09e-6 years
```

What that looks like for σ = 30 %:

| Horizon                   | Typical (1 sd) move |
| ------------------------- | ------------------- |
| One move                  | ±0.07 % (≈ $0.13 on a $190 stock) |
| One minute (~40 moves)    | ±0.43 %             |
| One hour                  | ±3.3 %              |

This is enough to see a trend on the main chart within a minute or two, without prices wandering off absurdly during a demo session. `SPEED` is the single knob for "how busy the market feels".

Drift μ is included for correctness, but at this time scale `μ·Δt` is tiny; volatility dominates.

### 2.3 Correlated moves

Each tick draws one shared **market** factor `M`, and one factor per **sector** `F_sector`, all independent `N(0, 1)`. A ticker's shock is

```
Z_i = β_m·M + β_s·F_sector(i) + √(1 − β_m² − β_s²)·ε_i        ε_i ~ N(0, 1)
```

Because the three terms are independent with weights whose squares sum to 1, `Z_i` is still exactly `N(0, 1)`: each ticker's own volatility is unchanged, and only the co-movement is added. The correlation between two tickers is

- same sector: `β_m² + β_s²`
- different sectors: `β_m·β_m'`

| Sector    | β_m  | β_s  | Same-sector corr | Members (seed table)                    |
| --------- | ---- | ---- | ---------------- | --------------------------------------- |
| `tech`    | 0.50 | 0.50 | 0.50             | AAPL, GOOGL, MSFT, AMZN, NVDA, META, NFLX, AMD, INTC, ORCL, CRM |
| `finance` | 0.50 | 0.40 | 0.41             | JPM, V, MA, BAC, GS, PYPL, BRK.B        |
| `consumer`| 0.40 | 0.35 | 0.28             | WMT, KO, DIS, NKE, MCD                  |
| `energy`  | 0.35 | 0.55 | 0.42             | XOM, CVX                                |
| `auto`    | 0.45 | 0.30 | n/a (one member) | TSLA                                    |
| `crypto`  | 0.30 | 0.60 | n/a (one member) | COIN                                    |
| `other`   | 0.40 | 0.00 | 0.16             | every unknown ticker                    |

Tech vs finance: 0.5 × 0.5 = 0.25. When the market factor has a big draw, most of the moving tickers flash the same colour together, which reads as "the market moved".

Factors are drawn for every tick, and only the tickers chosen to move use them. The movers within one tick are therefore correlated, which is what's visible on screen.

### 2.4 Which tickers move each tick

Each ticker independently moves with probability `MOVE_FRACTION = 1/3`. With 10 tickers that is ~3 per tick, ~6–7 per second. A ticker that doesn't move is not written to the cache, so its `timestamp` and `direction` stay as they were (PLAN.md §6).

### 2.5 Random events

Every tick, every priced ticker independently has `EVENT_PROB = 0.0005` chance of a jump:

```
S_new = S · (1 ± U(0.02, 0.05))      sign 50/50
```

With 10 tickers at 2 ticks/s that is about **one event every 100 s** across the grid. The jump is applied after the GBM step, and an event ticker always counts as moved that tick. Events are logged at INFO (`sim event: TSLA -3.8%`), which helps when a demo audience asks why something spiked.

### 2.6 Price floor and rounding

- The engine keeps full-precision prices internally.
- It **publishes** prices rounded to cents (`round(price, 2)`). If a mover's rounded price equals its last published price, nothing is published for it, so no "flat" updates clutter the cache or flash.
- A floor of $1.00 guards against a long run of down-events pushing a cheap stock to zero. GBM alone can't reach zero, but repeated −5 % jumps on a $50 stock over a very long session could make prices look silly.

## 3. Seed prices

### 3.1 Known tickers

Approximate late-2026 levels; exact values don't matter, only that they look plausible.

| Ticker | Seed  | σ    | Sector   |   | Ticker | Seed | σ    | Sector   |
| ------ | ----- | ---- | -------- | - | ------ | ---- | ---- | -------- |
| AAPL   | 190   | 0.25 | tech     |   | AMD    | 160  | 0.45 | tech     |
| GOOGL  | 175   | 0.28 | tech     |   | INTC   | 35   | 0.40 | tech     |
| MSFT   | 420   | 0.24 | tech     |   | ORCL   | 200  | 0.35 | tech     |
| AMZN   | 185   | 0.30 | tech     |   | CRM    | 260  | 0.32 | tech     |
| TSLA   | 250   | 0.55 | auto     |   | MA     | 520  | 0.20 | finance  |
| NVDA   | 180   | 0.45 | tech     |   | BAC    | 45   | 0.25 | finance  |
| META   | 600   | 0.35 | tech     |   | GS     | 550  | 0.25 | finance  |
| JPM    | 240   | 0.20 | finance  |   | PYPL   | 70   | 0.35 | finance  |
| V      | 330   | 0.18 | finance  |   | BRK.B  | 480  | 0.15 | finance  |
| NFLX   | 110   | 0.35 | tech     |   | WMT    | 100  | 0.18 | consumer |
|        |       |      |          |   | KO     | 70   | 0.15 | consumer |
|        |       |      |          |   | DIS    | 110  | 0.25 | consumer |
|        |       |      |          |   | NKE    | 75   | 0.30 | consumer |
|        |       |      |          |   | MCD    | 300  | 0.18 | consumer |
|        |       |      |          |   | XOM    | 115  | 0.25 | energy   |
|        |       |      |          |   | CVX    | 155  | 0.25 | energy   |
|        |       |      |          |   | COIN   | 300  | 0.70 | crypto   |

The left column is the default watchlist. All tickers use drift μ = 0.05.

### 3.2 Unknown tickers

Any symbol that passes `normalize_ticker` but isn't in the table gets:

```python
seed = 50 + int(hashlib.sha256(sym.encode()).hexdigest(), 16) % 25001 / 100   # $50.00 – $300.00
```

with σ = 0.30, μ = 0.05, sector `other`. The SHA-256 hash is stable across processes and machines, unlike Python's `hash()` (randomised per process), so the same symbol always starts at the same price. Examples, useful as test fixtures: `XYZ` → **80.26**, `ZZZZ` → **201.25**.

### 3.3 Re-seeding

`remove_ticker` forgets the ticker entirely. A later `add_ticker` starts again from the seed price, so `session_open` resets (PLAN.md §6). `add_ticker` on a ticker that is already priced does nothing.

`session_open` is the seed price, set once when the ticker is first priced. `change_pct` is therefore "% move since this ticker started being simulated".

## 4. Code structure

```
backend/app/market/simulator.py
├── constants          TICK_SECONDS, SPEED, MOVE_FRACTION, EVENT_PROB, …
├── TickerSpec         frozen dataclass: seed_price, volatility, drift, sector
├── KNOWN_TICKERS      dict[str, TickerSpec]  (Section 3.1)
├── SECTOR_LOADINGS    dict[str, tuple[β_m, β_s]]  (Section 2.3)
├── stable_seed_price(sym) -> float
├── spec_for(sym) -> TickerSpec
├── GBMEngine          pure, synchronous; owns prices; step() -> {sym: new_published_price}
└── SimulatorSource    MarketDataSource: wraps GBMEngine, runs the 500 ms asyncio loop, writes PriceCache
```

The split matters for testing: `GBMEngine` has no asyncio, no clock and no cache, so tests drive it step by step with a seeded RNG. `SimulatorSource` is ~40 lines of glue.

### 4.1 Specs and seeds

```python
from __future__ import annotations

import asyncio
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
SECONDS_PER_YEAR = 252 * 6.5 * 3600      # trading seconds
SPEED = 20.0                              # simulated seconds per wall-clock second
MOVE_FRACTION = 1 / 3
EVENT_PROB = 0.0005                       # per ticker per tick
EVENT_MIN, EVENT_MAX = 0.02, 0.05
PRICE_FLOOR = 1.0
DEFAULT_VOL, DEFAULT_DRIFT = 0.30, 0.05


@dataclass(frozen=True)
class TickerSpec:
    seed_price: float
    volatility: float
    drift: float = DEFAULT_DRIFT
    sector: str = "other"


SECTOR_LOADINGS: dict[str, tuple[float, float]] = {
    "tech": (0.50, 0.50),
    "finance": (0.50, 0.40),
    "consumer": (0.40, 0.35),
    "energy": (0.35, 0.55),
    "auto": (0.45, 0.30),
    "crypto": (0.30, 0.60),
    "other": (0.40, 0.00),
}

KNOWN_TICKERS: dict[str, TickerSpec] = {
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
    # ... rest of the Section 3.1 table
}


def stable_seed_price(sym: str) -> float:
    return 50 + int(hashlib.sha256(sym.encode()).hexdigest(), 16) % 25001 / 100


def spec_for(sym: str) -> TickerSpec:
    return KNOWN_TICKERS.get(sym) or TickerSpec(stable_seed_price(sym), DEFAULT_VOL)
```

### 4.2 The engine

```python
class GBMEngine:
    """Pure price engine. Not async, no clock, no cache. Deterministic for a seeded rng."""

    def __init__(self, rng: random.Random | None = None, *, speed: float = SPEED,
                 move_fraction: float = MOVE_FRACTION, event_prob: float = EVENT_PROB) -> None:
        self.rng = rng or random.Random()
        self.move_fraction = move_fraction
        self.event_prob = event_prob
        self.dt = TICK_SECONDS * speed / SECONDS_PER_YEAR / move_fraction   # Δt per move, in years
        self._specs: dict[str, TickerSpec] = {}
        self._price: dict[str, float] = {}        # full precision
        self._published: dict[str, float] = {}    # last value handed out (cents)

    def add(self, sym: str) -> float:
        """Start simulating sym (idempotent). Returns its current published price."""
        if sym not in self._specs:
            spec = spec_for(sym)
            self._specs[sym] = spec
            self._price[sym] = spec.seed_price
            self._published[sym] = round(spec.seed_price, 2)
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
                if spec.sector not in sector_shock:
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
```

Sector shocks are drawn lazily, at most once per sector per tick, so a tick where no tech stock moves doesn't consume a tech draw. Lazy drawing keeps determinism (same seed → same sequence) and saves a few calls.

### 4.3 The async source

```python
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
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def add_ticker(self, ticker: str) -> None:
        if self.cache.get(ticker) is None:
            price = self.engine.add(ticker)
            self.cache.seed(ticker, price)               # session_open = seed price

    async def remove_ticker(self, ticker: str) -> None:
        self.engine.remove(ticker)
        self.cache.remove(ticker)

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.tick_seconds)
            try:
                for sym, price in self.engine.step().items():
                    self.cache.update(sym, price)
            except Exception:                            # never let one bad tick kill the feed
                log.exception("simulator tick failed")
```

Notes:

- `asyncio.sleep(0.5)` after the work means the real period is 0.5 s plus the step time (microseconds for dozens of tickers). Drift-free scheduling isn't needed.
- `step()` is synchronous and fast, so it never blocks the event loop meaningfully. Even 1,000 tickers take well under a millisecond.
- `add_ticker` and `remove_ticker` run on the same event loop as `_run`, between ticks, so the engine and the cache never disagree mid-tick.

## 5. Configuration

The simulator needs no environment variables. The constants at the top of `simulator.py` are the tuning knobs:

| Constant        | Default | Effect                                           |
| --------------- | ------- | ------------------------------------------------ |
| `TICK_SECONDS`  | 0.5     | Engine update period (PLAN.md: ~500 ms)          |
| `SPEED`         | 20      | Higher → bigger moves per tick (√SPEED scaling)  |
| `MOVE_FRACTION` | 1/3     | Share of tickers that move each tick             |
| `EVENT_PROB`    | 0.0005  | Per ticker per tick; ≈ 1 event / 100 s with 10 tickers |
| `EVENT_MIN/MAX` | 2 % / 5 % | Event jump size                                |

Keep them as module constants and constructor arguments, not env vars. Tests pass their own values; users have no reason to tune them.

## 6. Tests (`backend/tests/market/test_simulator.py`)

| Test                               | Assertion                                                                 |
| ---------------------------------- | ------------------------------------------------------------------------- |
| Known seed                         | `engine.add("AAPL") == 190.0`                                             |
| Stable unknown seed                | `stable_seed_price("XYZ") == 80.26`, `"ZZZZ" → 201.25`; always in [50, 300] |
| Deterministic                      | Two engines with `Random(42)` produce identical `step()` sequences        |
| Prices valid                       | 10,000 steps: every published price ≥ 1.00 and has ≤ 2 decimals          |
| Only changes are returned          | Every returned price differs from the previous published one              |
| Move fraction                      | Over 3,000 steps with `event_prob=0`, share of tickers touched ≈ ⅓ (±5 %)  |
| GBM math                           | `move_fraction=1`, `event_prob=0`, one ticker, 20,000 steps: mean and std of `log(S_new/S)` match `(μ−σ²/2)Δt` and `σ√Δt` within tolerance (use full-precision `engine._price`, not the rounded output) |
| Correlation                        | `move_fraction=1`, `event_prob=0`: log-return correlation AAPL–MSFT ≈ 0.50 and AAPL–JPM ≈ 0.25 (±0.1) |
| Events                             | `event_prob=1`, `move_fraction=0`: every step moves every ticker by 2–5 % |
| Remove / re-add                    | After `remove` + `add`, the price is back at the seed                     |
| Source: seeding                    | After `await start(["AAPL", "XYZ"])`, the cache holds both with `session_open` = seed |
| Source: tick writes cache          | Tiny `tick_seconds`, await a few ticks, at least one `timestamp` advanced and `previous_price` = the old price |
| Source: stop                       | `stop()` cancels the task and can be called twice                         |

Use a seeded `random.Random` everywhere so failures reproduce.
