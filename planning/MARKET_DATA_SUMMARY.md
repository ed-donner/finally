# Market Data Backend — Summary

**Status:** Complete, tested, reviewed. Updated to v2 of `MARKET_DATA_DESIGN.md` (Massive parsing fix, daily change %, review follow-ups).

## What Was Built

A complete market data subsystem in `backend/app/market/` (8 modules, ~500 lines) providing live price simulation and real market data via a unified interface.

### Architecture

```
MarketDataSource (ABC)
├── SimulatorDataSource  →  GBM simulator (default, no API key needed)
└── MassiveDataSource    →  Polygon.io REST poller (when MASSIVE_API_KEY set)
        │
        ▼
   PriceCache (thread-safe, in-memory)
        │
        ├──→ SSE stream endpoint (/api/stream/prices)
        ├──→ Portfolio valuation
        └──→ Trade execution
```

### Modules

| File | Purpose |
|------|---------|
| `models.py` | `PriceUpdate` — immutable frozen dataclass (ticker, price, previous_price, timestamp, session_open; derived change, direction, day_change, day_change_percent) + `normalize_ticker()` |
| `interface.py` | `MarketDataSource` — abstract base class defining `start/stop/add_ticker/remove_ticker/get_tickers` |
| `cache.py` | `PriceCache` — thread-safe price store with version counter (bumped on update and removal) and atomic `snapshot()` |
| `seed_prices.py` | `DEFAULT_TICKERS`, seed prices, per-ticker GBM params, correlation groups, deterministic `seed_price_for()` |
| `simulator.py` | `GBMSimulator` (Geometric Brownian Motion with Cholesky-correlated moves) + `SimulatorDataSource` |
| `massive_client.py` | `parse_snapshot()` + `MassiveDataSource` — REST polling client for Polygon.io via the `massive` package |
| `factory.py` | `create_market_data_source()` — selects simulator or Massive based on `MASSIVE_API_KEY`; `MASSIVE_POLL_INTERVAL` sets the poll rate |
| `stream.py` | `create_stream_router()` — FastAPI SSE endpoint factory using version-based change detection |

### Key Design Decisions

- **Strategy pattern** — both data sources implement the same ABC; downstream code is source-agnostic
- **PriceCache as single point of truth** — producers write, consumers read; no direct coupling
- **GBM with correlated moves** — Cholesky decomposition of sector-based correlation matrix; tech stocks correlate at 0.6, finance at 0.5, cross-sector at 0.3
- **Random shock events** — ~0.1% chance per tick per ticker of a 2-5% move for visual drama
- **SSE over WebSockets** — simpler, one-way push, universal browser support

## Test Suite

**145 tests, all passing; 98% coverage.** 9 test modules in `backend/tests/market/`
(`test_models`, `test_cache`, `test_seed_prices`, `test_simulator`, `test_simulator_source`,
`test_massive`, `test_factory`, `test_stream`). Massive tests build snapshots with the real
`TickerSnapshot.from_dict` instead of `MagicMock`, so wrong attribute names fail the tests.

## v2 Update

- **Bug fixed:** the Massive poller read `last_trade.timestamp`, which doesn't exist (it is
  `sip_timestamp`, in nanoseconds), so real prices never reached the cache.
- **Daily change %:** `session_open` = seed price (simulator) or previous close (Massive).
- Ticker normalization, removal bumps cache version, SSE keep-alive and `id:` lines,
  router built per call, seeded/deterministic simulator, Massive backoff and mid-poll
  removal guard. Full list: `MARKET_DATA_DESIGN.md` §2.

## Code Review & Fixes Applied

A comprehensive code review identified 7 issues. All were resolved:

1. **pyproject.toml build config** — added `[tool.hatch.build.targets.wheel] packages = ["app"]`
2. **Lazy imports removed** — `massive` is a core dependency; imports moved to top level
3. **SSE return type fixed** — `_generate_events` annotated as `AsyncGenerator[str, None]`
4. **Public `get_tickers()`** — added to `GBMSimulator` to avoid private attribute access
5. **Correlation constants cleaned up** — removed unused `DEFAULT_CORR`, consolidated into `CROSS_GROUP_CORR`
6. **Unused test imports removed** — `pytest`, `math`, `asyncio` cleaned from 4 test files
7. **Massive test mocks fixed** — `source._client` set in tests, patches target correct names

## Demo

A Rich terminal demo is available at `backend/market_data_demo.py`:

```bash
cd backend
uv run market_data_demo.py
```

Displays a live-updating dashboard with all 10 tickers, sparklines, color-coded direction arrows, and an event log for notable price moves. Runs 60 seconds or until Ctrl+C.

## Usage for Downstream Code

```python
from app.market import PriceCache, create_market_data_source

# Startup
cache = PriceCache()
# tickers = watchlist ∪ positions (DEFAULT_TICKERS on first run)
source = create_market_data_source(cache)  # Reads MASSIVE_API_KEY
await source.start(["AAPL", "GOOGL", "MSFT", ...])

# Read prices
update = cache.get("AAPL")          # PriceUpdate or None
update.day_change_percent           # daily change % for the watchlist
price = cache.get_price("AAPL")     # float or None
all_prices = cache.get_all()        # dict[str, PriceUpdate]

# Dynamic watchlist
await source.add_ticker("TSLA")
await source.remove_ticker("GOOGL")

# Shutdown
await source.stop()
```
