# Market Simulator — Approach and Code Structure

The default market data source. It needs zero configuration, no API key and
no network, and it has to look convincing on screen for a whole demo.

It implements `MarketDataSource` (`MARKET_INTERFACE.md` §5), so it can be
swapped for the Massive poller. The code is in `backend/app/market/simulator.py`
(the model and adapter) and `backend/app/market/seed_prices.py` (the tunable
tables). Most of it exists today. **§11 lists the changes this design makes.**

Every number quoted below was **measured** by running the current
`GBMSimulator` (seeded RNG, 40,000 ticks, all 10 default tickers) unless it's
marked as derived.

---

## 1. What "realistic" has to mean

The simulator is judged by eye, not by a backtest:

1. **It moves constantly.** Most 500ms ticks change the displayed price, so the
   flash animation fires.
2. **Moves are small.** About a cent per tick for a $190 stock, building up
   into a plausible intraday path.
3. **Prices stay positive**, however long the container runs.
4. **Volatile names look volatile.** TSLA visibly bounces more than V.
5. **Related names move together.** A green tech tape reads as a market with a
   mood. This is the single biggest contributor to looking real.
6. **There's occasional drama.** A sudden 2–5% move now and then.
7. **Continuity.** A restart mustn't make a held position's P&L jump.

Geometric Brownian Motion gives 1–4. Cholesky-correlated draws give 5. Shock
injection gives 6. Seeding from known prices gives 7.

---

## 2. The model: Geometric Brownian Motion

This is the exact discrete solution of the GBM SDE:

```
S(t+dt) = S(t) · exp( (μ − σ²/2)·dt  +  σ·√dt·Z ),     Z ~ N(0,1)
```

| Symbol | Meaning | Example |
|---|---|---|
| `μ` | annualized drift | 0.05 |
| `σ` | annualized volatility | 0.22 (AAPL) |
| `dt` | tick length as a fraction of a **trading** year | 8.48e-8 |

Why GBM:

- **It's multiplicative, so prices stay positive.** `exp(·) > 0`, so no
  clamping is needed.
- **σ controls *percentage* moves.** A $1 move means different things at
  $800 and at $195, and GBM accounts for that.
- **`−σ²/2` is the Itô correction.** Without it the median path drifts above
  `μ`, because `E[eˣ] > e^{E[x]}`.

### Choosing `dt`

```
TRADING_SECONDS_PER_YEAR = 252 × 6.5 × 3600 = 5,896,800
DEFAULT_DT               = 0.5 / 5,896,800 ≈ 8.48e-8
```

**Simulated time equals wall-clock time.** An hour of running produces an
hour of trading-session price action. Measured results:

| Ticker | σ | Per-tick 1-sd move | Implied σ from samples |
|---|---|---|---|
| AAPL | 0.22 | **$0.012** | 0.220 |
| V | 0.17 | $0.014 | 0.170 |
| TSLA | 0.50 | $0.037 | 0.502 |
| NVDA | 0.40 | $0.093 | 0.400 |

Over one hour, AAPL's accumulated 1-sd move is **0.54%** (derived:
0.22·√(3600/5,896,800)). That's what an ordinary hour of AAPL looks like.

**The flash-rate caveat.** At about a cent per tick, **31% of AAPL ticks leave
the 2-dp price unchanged**, so those ticks don't flash. That's realistic
enough. If the demo needs a busier tape, see §9. Don't round the internal
state to fix it (§6).

---

## 3. Correlated moves: Cholesky

Independent draws give a watchlist that's always half green and half red,
which is statistically fine but looks dead. Instead, each tick draws
independent normals and multiplies them by the Cholesky factor `L` of the
target correlation matrix `C = L·Lᵀ`:

```
Z_corr = L · Z_ind          # still N(0,1) marginals, pairwise correlation = C
```

### The correlation structure (a lookup table, not an estimate)

| Pair | ρ | Measured |
|---|---|---|
| Tech ∧ tech (AAPL GOOGL MSFT AMZN META NVDA NFLX) | 0.6 | AAPL–MSFT 0.599 |
| Finance ∧ finance (JPM V) | 0.5 | JPM–V 0.501 |
| Anything with TSLA | 0.3 | TSLA–NVDA 0.301 |
| Cross-sector, or any unknown ticker | 0.3 | AAPL–JPM 0.302 |

### Why `cholesky()` can never fail on this matrix

`np.linalg.cholesky` raises `LinAlgError` unless `C` is positive definite.
Write `C` as a sum of simpler parts. Let `J` be the all-ones matrix and `J_g`
the all-ones block for group g:

```
C = 0.3·J  +  0.3·J_tech  +  0.2·J_fin  +  D,
D = diag(0.4 for tech, 0.5 for finance, 0.7 for everything else)
```

Every `J` term is positive semidefinite, and `D` is positive definite, so `C`
is positive definite **for any set of tickers**, with smallest eigenvalue
≥ 0.4. Measured over 200 random mixes of 2–60 tickers (known and unknown),
the minimum eigenvalue was **0.400**.

The invariant for anyone editing `seed_prices.py`: with a common floor
`CROSS` and in-group values `INTRA_g`, the matrix stays positive definite as
long as `CROSS ≥ 0` and `INTRA_g ≥ CROSS` and `INTRA_g < 1`, and each ticker
is in at most one group. A test pins this (§8). The `try/except LinAlgError`
fallback to independent draws is therefore belt and braces. Keep it anyway,
because it's cheap.

Rebuilding costs `O(n³)`. It happens only on add or remove, and `n < 100`, so
it's negligible.

---

## 4. Shock events

Each ticker, on each tick, independently:

```python
if rng.random() < event_probability:                 # 0.001
    price *= 1 + rng.uniform(0.02, 0.05) * rng.choice((-1, 1))
```

The expected rate is 10 tickers × 2 ticks/s × 0.001 = **1.2 shocks per
minute**. The measured rate was 1.33/min (counting moves above 1.5%, so it
includes a few large ordinary moves). A demo sees several, and they still read
as events. Shocks are idiosyncratic, so they deliberately bypass the
correlation. Because they're multiplicative, prices stay positive.

---

## 5. Seed data (`seed_prices.py`)

Keep the tuning tables separate from the math:

```python
SEED_PRICES = {"AAPL": 190.00, "GOOGL": 175.00, "MSFT": 420.00, "AMZN": 185.00,
               "TSLA": 250.00, "NVDA": 800.00, "META": 500.00, "JPM": 195.00,
               "V": 280.00, "NFLX": 600.00}

TICKER_PARAMS = {                 # σ is the main visual dial
    "AAPL": {"sigma": 0.22, "mu": 0.05}, "GOOGL": {"sigma": 0.25, "mu": 0.05},
    "MSFT": {"sigma": 0.20, "mu": 0.05}, "AMZN":  {"sigma": 0.28, "mu": 0.05},
    "TSLA": {"sigma": 0.50, "mu": 0.03}, "NVDA":  {"sigma": 0.40, "mu": 0.08},
    "META": {"sigma": 0.30, "mu": 0.05}, "JPM":   {"sigma": 0.18, "mu": 0.04},
    "V":    {"sigma": 0.17, "mu": 0.04}, "NFLX":  {"sigma": 0.35, "mu": 0.05},
}
DEFAULT_PARAMS = {"sigma": 0.25, "mu": 0.05}

CORRELATION_GROUPS = {"tech": {"AAPL","GOOGL","MSFT","AMZN","META","NVDA","NFLX"},
                      "finance": {"JPM","V"}}
INTRA_TECH_CORR, INTRA_FINANCE_CORR, CROSS_GROUP_CORR, TSLA_CORR = 0.6, 0.5, 0.3, 0.3
```

The levels are plausible, not live. What matters is the **spread**, $175 to
$800, which exercises number formatting.

### Unknown tickers must get a *deterministic* seed price

When a user adds `PYPL`, the current code seeds it with
`random.uniform(50, 300)`, which is a different number on every process start.
Buy PYPL at $212, restart the container, and it reopens at $67, an instant
fake −68% P&L. The fix is to derive the seed from the symbol:

```python
import zlib

def seed_price_for(ticker: str) -> float:
    if ticker in SEED_PRICES:
        return SEED_PRICES[ticker]
    # crc32 is stable across processes (unlike hash(), which is salted per run)
    return round(50.0 + (zlib.crc32(ticker.encode()) % 25_000) / 100, 2)   # $50.00–$299.99
```

Unknown tickers use `DEFAULT_PARAMS` and correlate at 0.3 with everything. The
simulator never rejects a well-formed symbol, because it has no universe to
check against (`MARKET_INTERFACE.md` §7).

### Continuity across restarts: `initial_prices`

The deterministic seed stops random jumps. It still snaps AAPL back to $190
after a day of drift. To fix that, the app passes the **last traded price** of
each open position at startup:

```python
# lifespan, before start()
initial = db.last_trade_price_by_ticker(tickers=db.position_tickers())   # {ticker: price}
SimulatorDataSource(cache, initial_prices=initial)    # factory forwards it
```

The priority is `initial_prices` first, then `SEED_PRICES`, then
`seed_price_for()`. Watchlist-only tickers starting from seed after a restart
is fine, because nothing is valued against them.

---

## 6. Code structure

There are two classes, split along one line: **pure math** and **async
plumbing**.

### `GBMSimulator`: the model (no asyncio, no cache, no I/O)

```python
class GBMSimulator:
    TRADING_SECONDS_PER_YEAR = 252 * 6.5 * 3600
    DEFAULT_DT = 0.5 / TRADING_SECONDS_PER_YEAR

    def __init__(self, tickers: Iterable[str], *, dt: float = DEFAULT_DT,
                 event_probability: float = 0.001,
                 initial_prices: Mapping[str, float] | None = None,
                 rng: np.random.Generator | None = None) -> None: ...

    def step(self) -> dict[str, float]          # advance one tick → {ticker: price (2dp)}
    def add_ticker(self, ticker: str) -> None   # idempotent; rebuilds Cholesky
    def remove_ticker(self, ticker: str) -> None
    def get_price(self, ticker: str) -> float | None
    def get_tickers(self) -> list[str]

    def _add_ticker_internal(self, ticker: str) -> None   # no rebuild (batch init)
    def _rebuild_cholesky(self) -> None                   # try/except LinAlgError → None
    @staticmethod
    def _pairwise_correlation(a: str, b: str) -> float
```

The state is `_tickers` (ordered, since the order defines the matrix rows),
`_prices` (**full precision**), `_params`, `_cholesky` and `_rng`.

**One RNG, injected.** The current code draws from two *global* generators,
`np.random` and `random`, so tests have to seed both, and anything else in
the process can disturb the sequence. Instead it should use a single
`np.random.Generator` for normals, shocks and signs, built from `seed`:

```python
self._rng = rng or np.random.default_rng()
```

### `step()`

```python
def step(self) -> dict[str, float]:
    n = len(self._tickers)
    if n == 0:
        return {}
    z = self._rng.standard_normal(n)
    if self._cholesky is not None:
        z = self._cholesky @ z
    sqrt_dt = math.sqrt(self._dt)
    out = {}
    for i, t in enumerate(self._tickers):
        mu, sigma = self._params[t]["mu"], self._params[t]["sigma"]
        self._prices[t] *= math.exp((mu - 0.5 * sigma * sigma) * self._dt + sigma * sqrt_dt * z[i])
        if self._rng.random() < self._event_prob:
            self._prices[t] *= 1 + self._rng.uniform(0.02, 0.05) * (1 if self._rng.random() < 0.5 else -1)
        out[t] = round(self._prices[t], 2)
    return out
```

`_prices` keeps full precision, and only the returned value is rounded.
Rounding the state would quantize every step to whole cents. At about a cent
per tick, that would wipe out the drift and pin low-σ tickers in place.

### `SimulatorDataSource`: the adapter, implementing `MarketDataSource`

```python
class SimulatorDataSource(MarketDataSource):
    def __init__(self, price_cache: PriceCache, update_interval: float = 0.5,
                 event_probability: float = 0.001,
                 initial_prices: Mapping[str, float] | None = None,
                 seed: int | None = None) -> None: ...

    async def start(self, tickers) -> None    # normalize; build sim; seed cache (with reference_price); launch task
    async def stop(self) -> None              # cancel + await; idempotent
    async def add_ticker(self, t) -> None     # normalize; add to sim; write cache immediately
    async def remove_ticker(self, t) -> None  # normalize; remove from sim and cache
    def get_tickers(self) -> list[str]        # sorted copy
    def status(self) -> SourceStatus          # ("simulator", "simulated", healthy=True, last_update, "")
```

**`reference_price` (the daily-change baseline)** is the ticker's price when
the simulator started tracking it. The adapter records it in
`_reference: dict[str, float]` at `start()` and `add_ticker()`, and passes it
on the **first** cache write. After that the cache's keep-prior semantics
carry it (`MARKET_INTERFACE.md` §4). The watchlist's "daily change %" then
reads as "since session open", which is the natural meaning for a simulated
session.

The loop:

```python
async def _run_loop(self) -> None:
    while True:
        try:
            for ticker, price in self._sim.step().items():
                self._cache.update(ticker, price)
            self._last_update = time.time()
        except Exception:
            logger.exception("Simulator step failed")     # log and keep ticking
        await asyncio.sleep(self._interval)
```

The `try` sits **inside** the `while`, so one bad step is logged and the loop
carries on. The other way round, the loop would die silently and the prices
would freeze for the life of the process, which is the failure hardest to
spot in a demo.

`start()` writes every ticker to the cache before returning, so the first SSE
frame already carries the full watchlist.

---

## 7. Performance

Each tick does one vectorized normal draw, one `n×n` mat-vec, and `n` scalar
`exp` calls. At `n=10` that's tens of µs against a 500ms budget. Don't
vectorize the inner loop: the explicit version is clearer and stays cheap past
`n=100`. Cache writes are `n` uncontended lock acquisitions (~50ns each).

---

## 8. Testing

| Property | Test |
|---|---|
| Positivity / finiteness | 100k steps, every price `> 0` and `math.isfinite` |
| σ calibration | Seeded, 20k steps: std of log-returns / √dt within ±10% of σ |
| Drift | Long run: mean log-return ≈ `(μ − σ²/2)·dt` (loose tolerance) |
| Correlation | Tech pair ≈ 0.6, finance pair ≈ 0.5, cross ≈ 0.3 (±0.05, 20k steps) |
| Positive-definite invariant | `_rebuild_cholesky` succeeds and min eigenvalue ≥ 0.39 over random mixes of 1–60 known and unknown tickers |
| n = 0 / 1 | `step()` returns `{}`; single ticker means `_cholesky is None` |
| Deterministic seed | `seed_price_for("PYPL")` is identical across two **subprocesses** and in [50, 300) |
| `initial_prices` | Overrides `SEED_PRICES` for the given tickers only |
| Determinism | Two sims with the same `seed` produce identical `step()` sequences |
| Shocks | `event_probability=1.0` gives every tick moving 2–5% (beyond the GBM part) |
| Normalization | `add_ticker(" pypl")` tracks `"PYPL"`; `remove_ticker("pypl")` removes it |
| reference_price | Set on the first cache write; unchanged after many ticks |
| Lifecycle | `start` seeds the cache; `stop` is idempotent and halts writes; a step that raises doesn't kill the loop |

Statistical tests need fixed seeds and honest tolerances. ±10% on 10–20k
samples is fine. Anything tighter will be flaky in CI.

---

## 9. Tuning guide

| Knob | Where | Effect |
|---|---|---|
| `sigma` | `TICKER_PARAMS` | Per-ticker choppiness. The main visual dial. |
| `dt` | `GBMSimulator(dt=…)` | Simulated time per tick. **Raise it to compress time.** A larger `dt` moves the *path* faster, and each tick still looks like a tick. |
| `update_interval` | `SimulatorDataSource` | Wall-clock tick rate. 0.5s matches the SSE cadence. If you change it, scale `dt` with it to keep simulated time equal to wall time. |
| `event_probability` | `SimulatorDataSource` | Shock rate. 0.001 gives ~1.2/min across 10 tickers. |
| Correlation constants | `seed_prices.py` | How bloc-like the tape looks. Respect the invariant in §3. |
| `SEED_PRICES` | `seed_prices.py` | Starting levels. |

**If the demo looks too flat, or too many ticks don't flash,** raise `dt`
before raising σ. For example, `dt = 4 × DEFAULT_DT` (1 real second = 2
simulated seconds) doubles each tick's move and cuts unchanged ticks roughly
in half. Raising σ instead makes the tape jitter unrealistically.

---

## 10. Deliberate omissions

| Not modeled | Why |
|---|---|
| Market hours / weekends | Prices move 24/7. A 9pm demo still needs a live tape. |
| Bid/ask spread | Market orders fill at the single quoted price (`PLAN.md` §3). |
| Volume | Nothing displays it. |
| Volatility clustering (GARCH), mean reversion (OU), Merton jumps | Invisible over a demo-length session. Shocks are the crude jump term. |
| Market impact | A $10k account doesn't move markets. |
| Splits, dividends, halts | There's no corporate-action machinery anywhere. |

All of these would live inside `GBMSimulator.step()`.
`SimulatorDataSource` would never have to change.

---

## 11. Changes from the current code

| # | Change | Why |
|---|---|---|
| 1 | `seed_price_for()` using crc32 replaces `random.uniform(50, 300)` | Restart P&L jump on unknown tickers (§5) |
| 2 | `initial_prices` on `GBMSimulator` and `SimulatorDataSource`; the factory forwards it | Restart continuity for held positions |
| 3 | A single injected `np.random.Generator`, plus a `seed` parameter | Determinism without seeding two global RNGs |
| 4 | Normalize (`strip().upper()`) in `start`, `add_ticker`, `remove_ticker` | Contract parity with Massive (`MARKET_INTERFACE.md` §5) |
| 5 | Record a reference price and pass `reference_price` on the first cache write | Watchlist daily change % |
| 6 | `try/except LinAlgError` in `_rebuild_cholesky` that falls back to independent draws | Insurance if someone breaks the §3 invariant |
| 7 | `status()` and `_last_update` | `/api/health` and the header badge |
| 8 | Fix the docstring: the rebuild is O(n³), not O(n²) | Accuracy |
| 9 | Tests for every §8 row not covered today | |
