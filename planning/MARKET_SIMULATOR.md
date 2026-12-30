# Market Simulator

How FinAlly generates stock prices. It implements the interface in [MARKETPLACE_INTERFACE.md](MARKETPLACE_INTERFACE.md).

## Status

Implemented in `backend/app/market/simulator.py`. Three improvements were applied on 2026-12-30:

| # | Change | Why |
|---|---|---|
| 1 | Shocks fade | Permanent shocks accumulated until they swamped the price model |
| 2 | Unknown tickers have a stable starting price | It was random, so a PYPL position could jump from $280 to $60 after a restart |
| 3 | `previous_close` is set and tickers are normalized | Needed for daily change %; stops `aapl` becoming a second stock |

## Approach

Every 500ms, each price moves by three effects:

1. **Geometric Brownian motion:** small random steps scaled to the stock's volatility.
2. **Correlation:** stocks in a sector tend to move together.
3. **Shocks:** an occasional sudden 2-5% jump, for drama.

## Price model

```
S(t+dt) = S(t) * exp((mu - sigma²/2) * dt + sigma * sqrt(dt) * Z)
```

| Symbol | Meaning |
|---|---|
| `mu` | Annual drift, e.g. 0.05 |
| `sigma` | Annual volatility, e.g. 0.22 |
| `dt` | Tick length in trading years: `0.5 / (252 * 6.5 * 3600)` ≈ 8.48e-8 |
| `Z` | Correlated standard normal draw |

The exponential keeps prices positive. Steps are proportional to price, so a $20 stock and an $800 stock behave alike in percentage terms.

At this `dt`, drift is negligible and a typical tick is one to nine cents: about $0.012 for AAPL, $0.036 for TSLA, $0.093 for NVDA. After rounding to cents, 4-36% of ticks show no change depending on the stock, so not every row flashes at once.

## Correlation

Independent draws are multiplied by the Cholesky factor of a correlation matrix, `Z = L @ Z_independent`.

| Pair | Correlation |
|---|---|
| Both tech (AAPL, GOOGL, MSFT, AMZN, META, NVDA, NFLX) | 0.6 |
| Both finance (JPM, V) | 0.5 |
| Anything else, including TSLA and unknown tickers | 0.3 |

Measured over 20,000 ticks: AAPL/MSFT 0.60, JPM/V 0.50, AAPL/JPM 0.30.

Cholesky needs a positive definite matrix. This structure always is one, because correlation within each group is at least the baseline and below 1. Keep that property if you add groups. The matrix is rebuilt only when tickers change (about 1ms for 111 tickers).

## Shocks

Each ticker has a 0.1% chance per tick of a 2-5% jump, up or down. With ten tickers, one lands roughly every 50 seconds.

**Why they fade.** Permanent shocks, at two ticks per second, dominate everything else. Standard deviation of the price change:

| Run time | GBM only | Permanent shocks | Fading shocks (as built) |
|---|---|---|---|
| 1 hour | 0.5% | **9.6%** | 1.0% |
| 6.5 hours | 1.4% | **24.6%** | 1.7% |
| 24 hours | 2.7% | **47.5%** | – |

The first two columns are for AAPL's volatility; the last averages all ten default tickers. With permanent shocks, prices left running overnight bear little relation to their seeds, and the per-ticker volatilities stop mattering.

Shocks are therefore a separate offset that halves every 60 seconds. The jump looks just as dramatic, then recovers over a few minutes, and the long-run price follows GBM. The alternative, fewer shocks, loses the drama and only partly helps: at a tenth of the frequency, 6.5 hours still gives 8%.

The trade-off is that shocks become predictable: buying a sudden dip usually pays. That is acceptable for a demo with fake money.

## Seed data: `seed_prices.py`

| Ticker | Seed | `sigma` | `mu` |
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

Any other ticker uses `sigma=0.25`, `mu=0.05` and a starting price between $50 and $300. That price is derived from a CRC32 of the symbol. Python's `hash()` would not work, because it is randomized per process.

These are plausible figures, not current market prices.

## Code structure

```
backend/app/market/
├── seed_prices.py    Constants only
└── simulator.py
    ├── seed_price()           Starting price for any ticker
    ├── GBMSimulator           Pure price maths: no async, no cache
    └── SimulatorDataSource    Background task that writes to PriceCache
```

Keeping `GBMSimulator` free of I/O means tests can run thousands of ticks instantly. A step takes about 15 microseconds for ten tickers.

## Implementation: `simulator.py`

```python
"""GBM-based market simulator."""

from __future__ import annotations

import asyncio
import logging
import math
import random
import zlib

import numpy as np

from .cache import PriceCache
from .interface import MarketDataSource, normalize_ticker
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


def seed_price(ticker: str) -> float:
    """Starting price. Unknown tickers get a stable value in $50-$300."""
    if ticker in SEED_PRICES:
        return SEED_PRICES[ticker]
    return 50.0 + zlib.crc32(ticker.encode()) % 25_000 / 100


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
    produces moves of a few cents per tick that accumulate naturally over time.
    """

    # 500ms expressed as a fraction of a trading year
    # 252 trading days * 6.5 hours/day * 3600 seconds/hour = 5,896,800 seconds
    TRADING_SECONDS_PER_YEAR = 252 * 6.5 * 3600  # 5,896,800
    DEFAULT_DT = 0.5 / TRADING_SECONDS_PER_YEAR  # ~8.48e-8
    SHOCK_DECAY = 0.5 ** (1 / 120)  # Per tick; half-life 120 ticks = 60 seconds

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
        self._prices: dict[str, float] = {}  # GBM path, excluding shocks
        self._shocks: dict[str, float] = {}  # Decaying log-price offset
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

            # Random event: ~0.1% chance per tick per ticker, fading over minutes
            self._shocks[ticker] *= self.SHOCK_DECAY
            if random.random() < self._event_prob:
                shock = random.uniform(0.02, 0.05) * random.choice([-1, 1])
                self._shocks[ticker] += math.log1p(shock)
                logger.debug("Random event on %s: %+.1f%%", ticker, shock * 100)

            result[ticker] = round(self.get_price(ticker), 2)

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
        del self._shocks[ticker]
        self._rebuild_cholesky()

    def get_price(self, ticker: str) -> float | None:
        """Current price for a ticker, or None if not tracked."""
        if ticker not in self._prices:
            return None
        return self._prices[ticker] * math.exp(self._shocks[ticker])

    def get_tickers(self) -> list[str]:
        """Return the list of currently tracked tickers."""
        return list(self._tickers)

    # --- Internals ---

    def _add_ticker_internal(self, ticker: str) -> None:
        """Add a ticker without rebuilding Cholesky (for batch initialization)."""
        if ticker in self._prices:
            return
        self._tickers.append(ticker)
        self._prices[ticker] = seed_price(ticker)
        self._shocks[ticker] = 0.0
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

        # TSLA behaves independently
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
        for ticker in tickers:
            price = self._sim.get_price(ticker)
            if price is not None:
                self._cache.update(ticker, price, previous_close=price)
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
                self._cache.update(ticker, price, previous_close=price)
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

## Behaviour to know about

- **Restarts reset prices to their seeds,** while positions persist in SQLite. P&L therefore jumps after a restart. Persisting last prices would fix it, but is not worth the complexity here.
- **Daily change is measured from when the ticker was added.** The simulator has no trading days, so `previous_close` is the starting price.
- **The market never closes.** Prices move around the clock.
- **Removing and re-adding a ticker resets it** to its starting price.

## Testing

See `tests/market/test_simulator.py` (price maths) and `test_simulator_source.py` (background task). For repeatable runs, seed both generators: `random.seed(n)` and `np.random.seed(n)`.
