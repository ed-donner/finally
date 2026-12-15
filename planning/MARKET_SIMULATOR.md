# Market Simulator

How FinAlly simulates stock prices when `MASSIVE_API_KEY` is not set, and how the code is organised.

The simulator exists in `backend/app/market/simulator.py` and `seed_prices.py`. The one required change, starting prices, is marked **(change)**. It implements the interface in [MARKET_INTERFACE.md](MARKET_INTERFACE.md).

The figures in this document are calculated from the formulas, not measured from a run.

## 1. Goals

- Prices that look alive: an update every 500 ms, with different behaviour per ticker
- Related stocks move together
- Occasional sudden moves, for drama
- No network, no API key, no external service

It does not model market hours, volume, bid/ask spreads or real current prices.

## 2. Approach

### Price model

Each price follows geometric Brownian motion (GBM):

```
S(t+dt) = S(t) × exp((μ − σ²/2)·dt + σ·√dt·Z)
```

| Symbol | Meaning | Example (AAPL) |
|---|---|---|
| `S(t)` | Current price | 190.00 |
| `μ` | Expected yearly return | 0.05 |
| `σ` | Yearly volatility | 0.22 |
| `dt` | Step length in trading years | 8.48e-8 |
| `Z` | Standard normal random number | |

Moves are percentages, so a price never goes negative and a $600 stock moves more dollars than a $190 one.

`dt` is 0.5 seconds as a fraction of a trading year: `0.5 / (252 days × 6.5 hours × 3600) = 8.48e-8`. Simulated time runs at real speed, so 6.5 hours of running is one trading day.

Typical sizes from GBM alone:

| Ticker | σ | One step | One hour | One trading day |
|---|---|---|---|---|
| V | 0.17 | $0.014 | 0.42% | 1.1% |
| AAPL | 0.22 | $0.012 | 0.54% | 1.4% |
| TSLA | 0.50 | $0.036 | 1.2% | 3.1% |

These are standard deviations. Since prices are rounded to cents, roughly 30% of AAPL's steps show no change. That is normal: those updates are `"flat"` and should not flash.

### Correlation

One random number per ticker would make every stock independent. Instead, a correlation matrix `C` is factored as `C = L·Lᵀ` (Cholesky), and each step uses `Z = L · Z_independent`.

| Pair | Correlation |
|---|---|
| Both tech (AAPL, GOOGL, MSFT, AMZN, META, NVDA, NFLX) | 0.6 |
| Both finance (JPM, V) | 0.5 |
| TSLA with anything | 0.3 |
| Everything else, including unknown tickers | 0.3 |

Cholesky needs a positive definite matrix. This structure always is one: it is a 0.3 base shared by all, plus a non-negative amount within each group, plus a positive diagonal. Adding tickers cannot break it. **If you change the constants, keep each group's value at or above the cross-group value and below 1.**

### Random events

On each step, each ticker has a 0.1% chance of jumping 2–5% up or down. With 10 tickers, that is one event about every 50 seconds somewhere on the screen, and one every 8 minutes or so per ticker.

**Events dominate longer-term movement.** Each ticker gets about 47 per trading day, which adds up to:

| | GBM alone (AAPL) | Events alone |
|---|---|---|
| One hour | 0.54% | about 10% |
| One trading day | 1.4% | about 25% |

So after a few hours, prices can be far from their starting values, whatever `σ` says. Events are also independent per ticker, so correlation is visible between events but mostly lost over longer periods. The archived design's claim of a realistic intraday range holds only with events turned off.

This suits a short demo, and the current default stays. For a calmer long session, lower `event_probability`:

| `event_probability` | Events on screen (10 tickers) | Daily movement from events |
|---|---|---|
| 0.001 (default) | Every 50 seconds | about 25% |
| 0.0001 | Every 8 minutes | about 8% |
| 0 | Never | None |

### Starting prices

The first match wins:

1. `starting_prices`, the position's `avg_cost`, at startup only **(change)**
2. `SEED_PRICES`, for the ten default tickers
3. A random price between $50 and $300

Prices are not saved, so a restart begins again from these. Starting held tickers at `avg_cost` avoids a large artificial gain or loss. Unrealized P&L then restarts at zero, and the P&L chart may show a step. PLAN.md §6 accepts this.

## 3. Code structure

```
seed_prices.py   constants only: SEED_PRICES, TICKER_PARAMS, DEFAULT_PARAMS,
                 CORRELATION_GROUPS and the correlation values
simulator.py
  GBMSimulator          the maths. Synchronous, no I/O, no knowledge of the cache
  SimulatorDataSource   runs it in an asyncio task and writes to PriceCache
```

Keeping the two classes apart means the maths can be tested without asyncio or waiting.

### seed_prices.py

| Ticker | Start | σ | μ |
|---|---|---|---|
| AAPL | 190 | 0.22 | 0.05 |
| GOOGL | 175 | 0.25 | 0.05 |
| MSFT | 420 | 0.20 | 0.05 |
| AMZN | 185 | 0.28 | 0.05 |
| TSLA | 250 | 0.50 | 0.03 |
| NVDA | 800 | 0.40 | 0.08 |
| META | 500 | 0.30 | 0.05 |
| JPM | 195 | 0.18 | 0.04 |
| V | 280 | 0.17 | 0.04 |
| NFLX | 600 | 0.35 | 0.05 |
| Any other | random | 0.25 | 0.05 |

Start prices are plausible, not current. To give another ticker its own behaviour, add it to `SEED_PRICES` and `TICKER_PARAMS`, and to a correlation group if it belongs in one.

### GBMSimulator

```python
class GBMSimulator:
    TRADING_SECONDS_PER_YEAR = 252 * 6.5 * 3600
    DEFAULT_DT = 0.5 / TRADING_SECONDS_PER_YEAR

    def __init__(
        self,
        tickers: list[str],
        dt: float = DEFAULT_DT,
        event_probability: float = 0.001,
        starting_prices: dict[str, float] | None = None,     # (change)
    ) -> None:
        ...
        starting_prices = starting_prices or {}
        for ticker in tickers:
            self._add_ticker_internal(ticker, starting_prices.get(ticker))
        self._rebuild_cholesky()

    def step(self) -> dict[str, float]: ...          # advance once, return rounded prices
    def add_ticker(self, ticker: str) -> None: ...
    def remove_ticker(self, ticker: str) -> None: ...
    def get_price(self, ticker: str) -> float | None: ...
    def get_tickers(self) -> list[str]: ...

    def _add_ticker_internal(self, ticker: str, starting_price: float | None = None) -> None:
        if ticker in self._prices:
            return
        if starting_price is None:
            starting_price = SEED_PRICES.get(ticker, random.uniform(50.0, 300.0))
        self._tickers.append(ticker)
        self._prices[ticker] = starting_price
        self._params[ticker] = TICKER_PARAMS.get(ticker, dict(DEFAULT_PARAMS))
```

The core of `step()`:

```python
z = self._cholesky @ np.random.standard_normal(n)      # plain draws when n is 1

for i, ticker in enumerate(self._tickers):
    mu, sigma = self._params[ticker]["mu"], self._params[ticker]["sigma"]
    drift = (mu - 0.5 * sigma**2) * self._dt
    diffusion = sigma * math.sqrt(self._dt) * z[i]
    self._prices[ticker] *= math.exp(drift + diffusion)

    if random.random() < self._event_prob:
        self._prices[ticker] *= 1 + random.uniform(0.02, 0.05) * random.choice([-1, 1])

    result[ticker] = round(self._prices[ticker], 2)
```

- **Full precision is kept in `_prices`; only the output is rounded.** One step is about a cent, so rounding the stored price would distort the path.
- **The starting price must be set inside `GBMSimulator`,** not just written to the cache. Otherwise the next step overwrites it 0.5 seconds later.
- **The matrix is rebuilt when tickers are added or removed,** not on each step. The cost is negligible for a watchlist-sized set.

### SimulatorDataSource

```python
class SimulatorDataSource(MarketDataSource):
    def __init__(
        self,
        price_cache: PriceCache,
        update_interval: float = 0.5,
        event_probability: float = 0.001,
        starting_prices: dict[str, float] | None = None,     # (change)
    ) -> None: ...

    async def _run_loop(self) -> None:
        while True:
            try:
                for ticker, price in self._sim.step().items():
                    self._cache.update(ticker=ticker, price=price)
            except Exception:
                logger.exception("Simulator step failed")
            await asyncio.sleep(self._interval)
```

- `start()` passes `starting_prices` to `GBMSimulator`, then writes the initial prices to the cache before the loop begins, so the first SSE event already has data.
- `add_ticker()` writes a price immediately, so a newly added ticker can be traded straight away.
- `remove_ticker()` also clears the cache entry.
- `step()` runs on the event loop without a thread. It is short, and it means add, remove and step never overlap.
- `update_interval` and `dt` are separate. Changing only the interval makes simulated time run faster or slower.

## 4. Testing

Existing tests are in `backend/tests/market/test_simulator.py` and `test_simulator_source.py`. Add these for starting prices:

- A ticker in `starting_prices` starts at that price, and is still close to it after one step with `event_probability=0`
- A ticker not in `starting_prices` uses its seed price
- A ticker added later ignores `starting_prices`
- `SimulatorDataSource` has the starting price in the cache right after `start()`

For repeatable runs, seed **both** generators, because GBM uses NumPy and events use `random`:

```python
np.random.seed(42)
random.seed(42)
```

Avoid asserting exact prices. Check that prices are positive, that the right tickers are returned, and that statistics fall within wide bounds with events turned off.

To watch it run:

```bash
cd backend
uv run market_data_demo.py
```

The demo always uses the simulator, even when `MASSIVE_API_KEY` is set.
