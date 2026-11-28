# Backend — Developer Guide

## Project Setup

```bash
cd backend
uv sync --extra dev   # Install all dependencies including test/lint tools
```

## Market Data API

The market data subsystem lives in `app/market/`. Use these imports:

```python
from app.market import (
    DEFAULT_TICKERS, MarketDataSource, PriceCache, PriceUpdate,
    create_market_data_source, create_stream_router, normalize_ticker,
)
```

### Core Types

- **`PriceUpdate`** — Immutable dataclass: `ticker`, `price`, `previous_price`, `timestamp`, `session_open` (reference price for the day; may be `None`), plus properties `change`, `change_percent`, `direction` ("up"/"down"/"flat", vs. previous tick — drives the flash), `day_change`, `day_change_percent` (vs. `session_open` — the watchlist's daily change %; `None` without `session_open`), and `to_dict()` for JSON serialization.

- **`normalize_ticker(raw) -> str`** — Strips/uppercases and validates a symbol (`"brk.b"` → `"BRK.B"`); raises `ValueError`. Call it in API routes before touching the DB or the data source.

- **`PriceCache`** — Thread-safe in-memory store. Key methods:
  - `update(ticker, price, timestamp=None, session_open=None) -> PriceUpdate` — `session_open` carries over when omitted; raises `ValueError` for non-positive/non-finite prices
  - `get(ticker) -> PriceUpdate | None`
  - `get_price(ticker) -> float | None`
  - `get_all() -> dict[str, PriceUpdate]`
  - `snapshot() -> (version, dict[str, PriceUpdate])` — atomic read used by SSE
  - `remove(ticker)`
  - `version` property — monotonic counter, increments on every update and removal (for SSE change detection)

- **`MarketDataSource`** — Abstract interface implemented by `SimulatorDataSource` and `MassiveDataSource`. Lifecycle: `start(tickers)` -> `add_ticker()` / `remove_ticker()` -> `stop()`.

- **`create_market_data_source(cache, env=None)`** — Factory. Returns `MassiveDataSource` if `MASSIVE_API_KEY` is set (poll interval from `MASSIVE_POLL_INTERVAL`, default 15s, min 1s), otherwise `SimulatorDataSource`. Returns an unstarted source; `start()` twice raises `RuntimeError`. Simulator: `add_ticker()` prices immediately. Massive: price arrives on the next poll.

- Keep the source's tickers = watchlist ∪ open positions (see `planning/MARKET_DATA_DESIGN.md` §13). Run a single uvicorn worker.

### SSE Streaming

```python
from app.market import create_stream_router

router = create_stream_router(price_cache)  # Returns FastAPI APIRouter
# Endpoint: GET /api/stream/prices (text/event-stream)
# Each `data:` frame is a full snapshot {ticker: PriceUpdate.to_dict()}, sent when the
# cache version changes; `: keep-alive` comments after 15s idle. Clients replace, not merge.
```

### Seed Data

Default tickers: AAPL, GOOGL, MSFT, AMZN, TSLA, NVDA, META, JPM, V, NFLX. Seed prices and per-ticker volatility/drift params are in `app/market/seed_prices.py`.

## Running Tests

```bash
uv run --extra dev pytest -v              # All tests
uv run --extra dev pytest --cov=app       # With coverage
uv run --extra dev ruff check app/ tests/ # Lint
```

## Demo

```bash
uv run market_data_demo.py   # Live terminal dashboard with simulated prices
```
