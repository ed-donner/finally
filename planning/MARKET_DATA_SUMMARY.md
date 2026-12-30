# Market Data Backend — Summary

**Status:** Complete and tested. Revised 2026-12-30: simulator shocks now fade, and the Massive API client was removed because of its cost. See `MARKETPLACE_INTERFACE.md` and `MARKET_SIMULATOR.md`. Files in `archive/` predate this and still describe Massive.

## What Was Built

A complete market data subsystem in `backend/app/market/` providing live price simulation behind a source-agnostic interface.

### Architecture

```
MarketDataSource (ABC)
└── SimulatorDataSource  →  GBM simulator (no API key needed)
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
| `models.py` | `PriceUpdate` — immutable frozen dataclass (ticker, price, previous_price, timestamp, previous_close, change, direction, day change) |
| `interface.py` | `MarketDataSource` — abstract base class defining `start/stop/add_ticker/remove_ticker/get_tickers` |
| `cache.py` | `PriceCache` — thread-safe price store with version counter for SSE change detection |
| `seed_prices.py` | Realistic seed prices, per-ticker GBM params (drift/volatility), correlation groups |
| `simulator.py` | `GBMSimulator` (Geometric Brownian Motion with Cholesky-correlated moves) + `SimulatorDataSource` |
| `stream.py` | `create_stream_router()` — FastAPI SSE endpoint factory using version-based change detection |

### Key Design Decisions

- **Strategy pattern** — the data source implements an ABC; downstream code is source-agnostic
- **PriceCache as single point of truth** — producers write, consumers read; no direct coupling
- **GBM with correlated moves** — Cholesky decomposition of sector-based correlation matrix; tech stocks correlate at 0.6, finance at 0.5, cross-sector at 0.3
- **Random shock events** — ~0.1% chance per tick per ticker of a 2-5% move for visual drama, fading with a 60-second half-life
- **SSE over WebSockets** — simpler, one-way push, universal browser support

## Test Suite

**67 tests, all passing.** 5 test modules in `backend/tests/market/`.

| Module | Tests | Coverage |
|--------|-------|----------|
| test_models.py | 13 | models.py: 100% |
| test_cache.py | 15 | cache.py: 100% |
| test_simulator.py | 23 | simulator.py: 98% |
| test_simulator_source.py | 12 | (integration tests) |
| test_stream.py | 4 | SSE event generator and router |

Overall coverage: 99%.

## Code Review & Fixes Applied

A comprehensive code review identified 7 issues. All were resolved; the five that still apply:

1. **pyproject.toml build config** — added `[tool.hatch.build.targets.wheel] packages = ["app"]`
2. **SSE return type fixed** — `_generate_events` annotated as `AsyncGenerator[str, None]`
3. **Public `get_tickers()`** — added to `GBMSimulator` to avoid private attribute access
4. **Correlation constants cleaned up** — removed unused `DEFAULT_CORR`, consolidated into `CROSS_GROUP_CORR`
5. **Unused test imports removed** — `pytest`, `math`, `asyncio` cleaned from 4 test files

## Stream Fixes (2026-12-30)

1. **Router per call** — `create_stream_router()` builds its own router; it was shared, so a second app streamed the first app's prices
2. **Empty snapshot** — removing the last ticker now sends `{}`; previously clients kept showing it

Still to do: run Uvicorn with `--timeout-graceful-shutdown 3`, or an open stream blocks shutdown. See `MARKET_DATA_DESIGN.md`.

## Demo

A Rich terminal demo is available at `backend/market_data_demo.py`:

```bash
cd backend
uv run market_data_demo.py
```

Displays a live-updating dashboard with all 10 tickers, sparklines, color-coded direction arrows, and an event log for notable price moves. Runs 60 seconds or until Ctrl+C.

## Usage for Downstream Code

```python
from app.market import PriceCache, SimulatorDataSource

# Startup
cache = PriceCache()
source = SimulatorDataSource(cache)
await source.start(["AAPL", "GOOGL", "MSFT", ...])

# Read prices
update = cache.get("AAPL")          # PriceUpdate or None
price = cache.get_price("AAPL")     # float or None
all_prices = cache.get_all()        # dict[str, PriceUpdate]

# Dynamic watchlist
await source.add_ticker("TSLA")
await source.remove_ticker("GOOGL")

# Shutdown
await source.stop()
```
