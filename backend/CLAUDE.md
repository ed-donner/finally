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

## Application & REST API

Run locally: `uv run uvicorn app.main:app --port 8000` (single worker). `app/main.py`
`create_app()` builds one `Database`, `PriceCache` and market data source. Its lifespan
creates and seeds the DB, starts the source with watchlist ∪ open positions, and records a
portfolio snapshot at startup and every 30s. It serves `backend/static/` (Next.js export) at `/`.

| Layer | Where | Notes |
|---|---|---|
| Schema | `app/db/schema.sql` | PLAN.md §7 tables; `CREATE IF NOT EXISTS` |
| Connections | `app/db/database.py` | `Database.read()` / `Database.transaction()` (BEGIN IMMEDIATE). Lazy init + seed (10 tickers, $10k). Path: `FINALLY_DB_PATH`, default `<repo>/db/finally.db` |
| Queries | `app/db/repository.py` | Functions taking a connection; `tracked_tickers()` = watchlist ∪ positions |
| Logic | `app/services/portfolio.py`, `app/services/watchlist.py` | `execute_trade()` raises `TradeError` (message is user-safe). Reuse these from the LLM chat flow, not the HTTP routes |
| Routes | `app/routes/` | Thin; map service errors to HTTP codes |

Endpoints:

| Method | Path | Success | Errors |
|---|---|---|---|
| GET | `/api/portfolio` | `{cash_balance, positions[], positions_value, total_value, total_cost_basis, unrealized_pnl, unrealized_pnl_percent}`; each position has `ticker, quantity, avg_cost, current_price, price_available, market_value, cost_basis, unrealized_pnl, unrealized_pnl_percent, day_change_percent, weight` (% of invested value, for the heatmap) | |
| POST | `/api/portfolio/trade` `{ticker, quantity, side}` | `{trade, portfolio}` | 400 insufficient cash/shares, bad symbol, no price yet; 422 bad payload |
| GET | `/api/portfolio/history?limit=` | `[{total_value, recorded_at}]` oldest first | 422 bad limit |
| GET | `/api/watchlist` | `[{ticker, added_at, price, ..., day_change_percent}]` (`PriceUpdate.to_dict()` fields, null until priced) | |
| POST | `/api/watchlist` `{ticker}` | 201 entry | 400 bad symbol, 409 duplicate |
| DELETE | `/api/watchlist/{ticker}` | 204 | 404 not watched |
| POST | `/api/chat` `{message}` | `{id, role, message, actions: {trades[], watchlist_changes[]}, error, created_at, portfolio}`; each action has a `status` (`executed`/`failed`, `added`/`removed`/`unchanged`/`failed`) and `error` when failed | 422 empty message. LLM unavailable → still 200, with `error` set and an apology `message` |
| GET | `/api/chat/history?limit=50` | `[{id, role, content, actions, created_at}]` oldest first | |
| GET | `/api/health` | `{status, database, market_source, tickers_tracked, tickers_priced}` | |
| GET | `/api/stream/prices` | SSE (see above) | |

Rules the services enforce: market orders fill at the cached price. Buying averages the
cost; selling keeps avg_cost; selling to zero deletes the position. A ticker stays priced
while it's on the watchlist **or** held. Buying an unwatched ticker starts tracking it, and
selling out of it stops. Every trade records a portfolio snapshot.

AI chat (`app/services/chat.py`) follows PLAN.md §9. It calls LiteLLM → OpenRouter
(`openrouter/openai/gpt-oss-120b`, Cerebras provider) with `response_format=LLMReply`
(strict: every field required, empty lists for no actions). The prompt has the system
prompt, the live account state as JSON, and the last 20 messages; past assistant turns carry
`[Executed actions: ...]` so the model knows what really happened. Replies are parsed
leniently: fenced/embedded JSON is accepted, plain text becomes the message, and invalid
action items are reported as failed without discarding the rest. Actions run through the
same services as manual trades (watchlist changes first, max 10 of each per reply).
`LLM_MOCK=true` swaps in a deterministic regex mock ("buy 5 AAPL", "sell 2 shares of MSFT",
"add PYPL", "remove GOOGL"). Needs `OPENROUTER_API_KEY` otherwise (see `/.env.example`).

Tests: `tests/api/` runs the real app against a temp DB with `FrozenSimulator` (seed prices,
never moves: AAPL 190, MSFT 420), so amounts can be asserted exactly.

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
