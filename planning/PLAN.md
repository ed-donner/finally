# FinAlly — AI Trading Workstation

## Project Specification

## 1. Vision

FinAlly (Finance Ally) is a visually stunning AI-powered trading workstation that streams live market data, lets users trade a simulated portfolio, and integrates an LLM chat assistant that can analyze positions and execute trades on the user's behalf. It looks and feels like a modern Bloomberg terminal with an AI copilot.

This is the capstone project for an agentic AI coding course. It is built entirely by Coding Agents demonstrating how orchestrated AI agents can produce a production-quality full-stack application. Agents interact through files in `planning/`.

## 2. User Experience

### First Launch

The user runs a single command (`docker compose up -d --build`). A browser opens to `http://localhost:8000`. No login, no signup. They immediately see:

- A watchlist of 10 default tickers with live-updating prices in a grid
- $10,000 in virtual cash
- A dark, data-rich trading terminal aesthetic
- An AI chat panel ready to assist

### What the User Can Do

- **Watch prices stream** — prices flash green (uptick) or red (downtick) with subtle CSS animations that fade
- **View sparkline mini-charts** — price action beside each ticker in the watchlist, accumulated on the frontend from the SSE stream since page load (sparklines fill in progressively)
- **Click a ticker** to see a larger detailed chart in the main chart area
- **Buy and sell shares** — market orders only, instant fill at current price, no fees, no confirmation dialog. Quantity is in shares, up to 2 decimal places.
- **Monitor their portfolio** — a heatmap (treemap) showing positions sized by weight and colored by P&L, plus a P&L chart tracking total portfolio value over the last hour
- **View a positions table** — ticker, quantity, average cost, current price, unrealized P&L, % change
- **Chat with the AI assistant** — ask about their portfolio, get analysis, and have the AI execute trades and manage the watchlist through natural language. Conversation history is restored on page reload.
- **Manage the watchlist** — add/remove tickers manually or via the AI chat

### Visual Design

- **Dark theme**: backgrounds around `#0d1117` or `#1a1a2e`, muted gray borders, no pure black
- **Price flash animations**: brief green/red background highlight on price change, fading over ~500ms via CSS transitions
- **Connection status indicator**: a small colored dot (green = connected, yellow = reconnecting, red = disconnected) visible in the header
- **Professional, data-dense layout**: inspired by Bloomberg/trading terminals — every pixel earns its place
- **Responsive but desktop-first**: optimized for wide screens, functional on tablet

### Color Scheme
- Accent Yellow: `#ecad0a`
- Blue Primary: `#209dd7`
- Purple Secondary: `#753991` (submit buttons)

## 3. Architecture Overview

### Single Container, Single Port

```
┌─────────────────────────────────────────────────┐
│  Docker Container (port 8000)                   │
│                                                 │
│  FastAPI (Python/uv)                            │
│  ├── /api/*          REST endpoints             │
│  ├── /api/stream/*   SSE streaming              │
│  └── /*              Static file serving        │
│                      (Next.js export)           │
│                                                 │
│  SQLite database (volume-mounted)               │
│  Background task: market data polling/sim       │
└─────────────────────────────────────────────────┘
```

- **Frontend**: Next.js with TypeScript, built as a static export (`output: 'export'`), served by FastAPI as static files
- **Backend**: FastAPI (Python), managed as a `uv` project
- **Database**: SQLite, single file at `db/finally.db`, volume-mounted for persistence
- **Real-time data**: Server-Sent Events (SSE) — simpler than WebSockets, one-way server→client push, works everywhere
- **AI integration**: LiteLLM → OpenRouter (Cerebras for fast inference), with structured outputs for trade execution
- **Market data**: Environment-variable driven — simulator by default, real data via Massive API if key provided

### Why These Choices

| Decision | Rationale |
|---|---|
| SSE over WebSockets | One-way push is all we need; simpler, no bidirectional complexity, universal browser support |
| Static Next.js export | Single origin, no CORS issues, one port, one container, simple deployment |
| SQLite over Postgres | No auth = no multi-user = no need for a database server; self-contained, zero config |
| Single Docker container | Students run one command; `docker compose` works the same on every OS |
| uv for Python | Fast, modern Python project management; reproducible lockfile; what students should learn |
| Market orders only | Eliminates order book, limit order logic, partial fills — dramatically simpler portfolio math |

### Background Tasks

There is exactly one background task: the market data source (simulator or Massive poller). It is started and stopped in FastAPI's `lifespan` handler (do not use the deprecated `@app.on_event`). Portfolio snapshots piggyback on this loop rather than running as a separate task (see Section 7).

---

## 4. Directory Structure

```
finally/
├── frontend/                 # Next.js TypeScript project (static export)
├── backend/                  # FastAPI uv project (Python)
│   └── app/
│       ├── market/           # Market data (complete)
│       └── db/               # Schema definitions, seed data, lazy init
├── planning/                 # Project-wide documentation for agents
│   ├── PLAN.md               # This document
│   └── ...                   # Additional agent reference docs
├── test/                     # Playwright E2E tests + docker-compose.test.yml
├── db/                       # Volume mount target (SQLite file lives here at runtime)
│   └── .gitkeep              # Directory exists in repo; finally.db is gitignored
├── Dockerfile                # Multi-stage build (Node → Python)
├── docker-compose.yml        # Start/stop the app on any OS
├── .env                      # Environment variables (gitignored, .env.example committed)
└── .gitignore
```

### Key Boundaries

- **`frontend/`** is a self-contained Next.js project. It knows nothing about Python. It talks to the backend via `/api/*` endpoints and `/api/stream/*` SSE endpoints. Internal structure is up to the Frontend Engineer agent.
- **`backend/`** is a self-contained uv project with its own `pyproject.toml`. It owns all server logic including database initialization, schema, seed data, API routes, SSE streaming, market data, and LLM integration. All code lives in the `app` package (`backend/app/`).
- **`backend/app/db/`** contains schema SQL definitions and seed logic. The backend lazily initializes the database on startup — creating tables and seeding default data if the SQLite file doesn't exist or is empty.
- **`db/`** at the top level is the runtime volume mount point. The SQLite file (`db/finally.db`) is created here by the backend and persists across container restarts via Docker volume.
- **`planning/`** contains project-wide documentation, including this plan. All agents reference files here as the shared contract.
- **`test/`** contains Playwright E2E tests and supporting infrastructure (`docker-compose.test.yml`). Unit tests live within `frontend/` and `backend/` respectively, following each framework's conventions.

---

## 5. Environment Variables

```bash
# Required: OpenRouter API key for LLM chat functionality
OPENROUTER_API_KEY=your-openrouter-api-key-here

# Optional: Massive (Polygon.io) API key for real market data
# If not set, the built-in market simulator is used (recommended for most users)
MASSIVE_API_KEY=

# Optional: Set to "true" for deterministic mock LLM responses (testing)
LLM_MOCK=false
```

### Behavior

- If `MASSIVE_API_KEY` is set and non-empty → backend uses Massive REST API for market data
- If `MASSIVE_API_KEY` is absent or empty → backend uses the built-in market simulator
- If `LLM_MOCK=true` → backend returns deterministic mock LLM responses (for E2E tests)
- If `OPENROUTER_API_KEY` is missing and `LLM_MOCK` is not `true` → the app still runs; the chat endpoint returns a friendly assistant message explaining that AI chat is not configured (see Section 10)

### Loading `.env`

- **Docker**: `docker-compose.yml` passes the root `.env` via `env_file: .env`. The `.env` file is never copied into the image (listed in `.dockerignore`).
- **Local development** (running `uv run uvicorn app.main:app` from `backend/`): `app/main.py` calls `python-dotenv`'s `load_dotenv()` once at import, with an explicit path to the project root: `load_dotenv(Path(__file__).resolve().parents[2] / ".env")`. `load_dotenv` does not override variables already set, so it is a harmless no-op inside Docker.

---

## 6. Market Data

### Two Implementations, One Interface

Both the simulator and the Massive client implement the same abstract interface. The backend selects which to use based on the environment variable. All downstream code (SSE streaming, price cache, frontend) is agnostic to the source.

### Simulator (Default)

- Generates prices using geometric Brownian motion (GBM) with configurable drift and volatility per ticker
- Updates at ~500ms intervals
- Correlated moves across tickers (e.g., tech stocks move together)
- Occasional random "events" — sudden 2-5% moves on a ticker for drama
- Starts from realistic seed prices (e.g., AAPL ~$190, GOOGL ~$175, etc.); unknown tickers get a random seed price between $50 and $300
- Runs as an in-process background task — no external dependencies

### Massive API (Optional)

- REST API polling (not WebSocket) — simpler, works on all tiers
- Polls for all tracked tickers on a configurable interval
- Free tier (5 calls/min): poll every 15 seconds
- Paid tiers: poll every 2-15 seconds depending on tier
- Parses REST response into the same format as the simulator

### Tracked Tickers

The market data source tracks the **union of watchlist tickers and held tickers** (tickers with an open position).

- On startup, the source is started with `watchlist ∪ positions`.
- Removing a ticker from the watchlist only calls `source.remove_ticker()` if the user holds no position in it. Otherwise prices keep streaming so portfolio valuation stays live; the ticker is just hidden from the watchlist UI.
- When a position is fully sold and the ticker is not on the watchlist, it is removed from the source.

### Ticker Validation

- All tickers are uppercased and trimmed, then must match `^[A-Z]{1,5}$`; otherwise 400.
- **Simulator**: any valid symbol is accepted and gets a price immediately.
- **Massive**: the backend fetches the ticker once before accepting it; if Massive returns no data, the request fails with 400 `"Unknown ticker: XYZQ"`.

### Session Open Price ("Change %")

There is no trading day in the simulator, so the reference price for "change %" is the **session open price**: the first price the backend records for a ticker after it starts being tracked (seed price in the simulator; first polled price in Massive mode). `PriceCache` stores it per ticker and it is included in every SSE event, so the frontend does not compute it. If a ticker is removed from the source and later re-added, its open price resets.

*Required change to the completed market module:* `PriceCache` records `open_price` on a ticker's first update, and `PriceUpdate` gains `open_price` and `session_change_percent` fields in `to_dict()`.

### Shared Price Cache

- A single background task (simulator or Massive poller) writes to an in-memory price cache
- The cache holds the latest price, previous price, session open price, and timestamp for each ticker
- SSE streams read from this cache and push updates to connected clients
- Trades and portfolio valuation read prices from the same cache

### SSE Streaming

- Endpoint: `GET /api/stream/prices`
- Long-lived SSE connection; client uses native `EventSource` API
- The server checks the cache every ~500ms and, **only if any price has changed** (cache version counter), sends one batched event containing all tracked tickers
- In Massive mode prices only change once per poll (e.g. every 15s), so events arrive at the poll cadence; the frontend should not expect continuous flashes
- The first message is `retry: 1000` so the browser reconnects after 1s if the connection drops

**Event payload** (one `data:` line per event, a JSON object keyed by ticker):

```
data: {"AAPL": {"ticker": "AAPL", "price": 191.75, "previous_price": 191.62, "open_price": 190.00, "timestamp": 1766491200.512, "change": 0.13, "change_percent": 0.0678, "session_change_percent": 0.9211, "direction": "up"}, "GOOGL": {...}}
```

| Field | Meaning |
|---|---|
| `price` | Latest price |
| `previous_price` | Price at the previous update (drives flash direction) |
| `open_price` | Session open price (see above) |
| `timestamp` | Unix seconds (float) |
| `change`, `change_percent` | Change vs `previous_price` |
| `session_change_percent` | Change vs `open_price` — shown as "Chg %" in the watchlist |
| `direction` | `"up"`, `"down"` or `"flat"` vs `previous_price` |

The stream includes held tickers that are not on the watchlist; the frontend filters the watchlist panel using `GET /api/watchlist`.

---

## 7. Database

### SQLite with Lazy Initialization

The backend checks for the SQLite database on startup. If the file doesn't exist or tables are missing, it creates the schema and seeds default data. This means:

- No separate migration step
- No manual database setup
- Fresh Docker volumes start with a clean, seeded database automatically

### Schema

Every table except `users_profile` has a `user_id` column defaulting to `"default"` (`users_profile` is keyed by the user id itself). This is hardcoded for now (single-user) but enables future multi-user support without schema migration.

IDs are `INTEGER PRIMARY KEY AUTOINCREMENT`, except `users_profile.id`.

Timestamps are ISO 8601 UTC strings (e.g. `2026-12-23T14:05:00Z`). Money is stored as REAL and rounded to 2 decimal places; quantities are rounded to 2 decimal places.

**users_profile** — User state (cash balance)
- `id` TEXT PRIMARY KEY (default: `"default"`)
- `cash_balance` REAL (default: `10000.0`)
- `created_at` TEXT

**watchlist** — Tickers the user is watching
- `id` INTEGER PRIMARY KEY
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `added_at` TEXT
- UNIQUE constraint on `(user_id, ticker)`

**positions** — Current holdings (one row per ticker per user; rows are deleted when fully sold)
- `id` INTEGER PRIMARY KEY
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `quantity` REAL (fractional shares, 2 decimal places)
- `avg_cost` REAL
- `updated_at` TEXT
- UNIQUE constraint on `(user_id, ticker)`

**trades** — Trade history (append-only log)
- `id` INTEGER PRIMARY KEY
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `side` TEXT (`"buy"` or `"sell"`)
- `quantity` REAL
- `price` REAL
- `executed_at` TEXT

**portfolio_snapshots** — Portfolio value over time (for P&L chart)
- `id` INTEGER PRIMARY KEY
- `user_id` TEXT (default: `"default"`)
- `total_value` REAL
- `recorded_at` TEXT

**chat_messages** — Conversation history with LLM
- `id` INTEGER PRIMARY KEY
- `user_id` TEXT (default: `"default"`)
- `role` TEXT (`"user"` or `"assistant"`)
- `content` TEXT
- `actions` TEXT (JSON — per-action results, see Section 9; null for user messages)
- `created_at` TEXT

### Portfolio Snapshots

No dedicated background task. A snapshot is recorded:
- immediately after each successful trade, and
- every 30 seconds, piggybacking on the market data loop: the market data source accepts an optional `on_tick` callback, called after each cache update batch; the app registers a callback that records a snapshot if the last one is at least 30s old.

`GET /api/portfolio/history` returns only the last hour of snapshots. Older rows may remain in the table (no cleanup needed).

### Default Seed Data

- One user profile: `id="default"`, `cash_balance=10000.0`
- Ten watchlist entries: AAPL, GOOGL, MSFT, AMZN, TSLA, NVDA, META, JPM, V, NFLX

---

## 8. Portfolio Rules

- **Market orders only**, filled instantly at the current cached price. No fees.
- **A trade requires a cached price.** If the ticker is valid but not tracked, the backend first adds it to the watchlist (and the market data source). In simulator mode the price is available immediately; in Massive mode, if no price is cached yet, the trade fails with 400 `"No price available for XYZ yet, try again in a few seconds"` (the ticker stays on the watchlist).
- **Quantity** is in shares. It must be greater than 0 and is rounded to 2 decimal places; a quantity that is zero, negative, or rounds to 0 is rejected with 400.
- **Buy**: requires `cash_balance >= quantity × price`, else 400 `"Insufficient cash"`. New average cost = `(old_qty × old_avg + qty × price) / (old_qty + qty)`.
- **Sell**: requires `quantity <= held quantity`, else 400 `"Insufficient shares"`. Average cost is unchanged on a sell. If the remaining quantity after the sell is below **0.1 shares** (float tolerance), the residual is sold too at the same price and the position row is deleted.
- **P&L**: only unrealized P&L is tracked and displayed: `(current_price − avg_cost) × quantity`. Realized P&L is not tracked.
- **Total value** = `cash_balance + Σ(quantity × current_price)`.
- **Live header value**: the frontend owns the live total-value calculation, using positions from `GET /api/portfolio` and prices from the SSE stream. It re-fetches `/api/portfolio` after each trade or chat response.

---

## 9. API Endpoints

### Summary

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/stream/prices` | SSE stream of live price updates (Section 6) |
| GET | `/api/portfolio` | Positions, cash balance, total value, unrealized P&L |
| POST | `/api/portfolio/trade` | Execute a trade |
| GET | `/api/portfolio/history` | Portfolio value snapshots for the last hour |
| GET | `/api/portfolio/trades` | Trade history, newest first (last 100) |
| GET | `/api/watchlist` | Watchlist tickers (prices come from the SSE stream) |
| POST | `/api/watchlist` | Add a ticker |
| DELETE | `/api/watchlist/{ticker}` | Remove a ticker |
| GET | `/api/chat` | Conversation history (last 50 messages, oldest first) |
| POST | `/api/chat` | Send a message, receive the assistant reply and executed actions |
| GET | `/api/health` | Health check |

### Errors

All errors use FastAPI's default format with an appropriate status code:

```json
{"detail": "Insufficient cash"}
```

400 for business-rule and validation failures, 404 for unknown resources. (FastAPI's own request-validation errors stay as 422.)

### Payloads

**`GET /api/portfolio`** → 200
```json
{
  "cash_balance": 8082.50,
  "positions_value": 1930.00,
  "total_value": 10012.50,
  "unrealized_pnl": 12.50,
  "positions": [
    {
      "ticker": "AAPL",
      "quantity": 10.0,
      "avg_cost": 191.75,
      "current_price": 193.00,
      "market_value": 1930.00,
      "unrealized_pnl": 12.50,
      "unrealized_pnl_percent": 0.65
    }
  ]
}
```

**`POST /api/portfolio/trade`** — request `{"ticker": "AAPL", "quantity": 10, "side": "buy"}` → 200
```json
{
  "trade": {"id": 1, "ticker": "AAPL", "side": "buy", "quantity": 10.0, "price": 191.75, "executed_at": "2026-12-23T14:05:00Z"},
  "portfolio": {"cash_balance": 8082.50, "positions_value": 1917.50, "total_value": 10000.00, "unrealized_pnl": 0.00, "positions": [...]}
}
```
Error → 400 `{"detail": "Insufficient cash"}`

**`GET /api/portfolio/history`** → 200
```json
[{"total_value": 10000.00, "recorded_at": "2026-12-23T14:00:00Z"}, {"total_value": 10012.50, "recorded_at": "2026-12-23T14:00:30Z"}]
```

**`GET /api/portfolio/trades`** → 200
```json
[{"id": 1, "ticker": "AAPL", "side": "buy", "quantity": 10.0, "price": 191.75, "executed_at": "2026-12-23T14:05:00Z"}]
```

**`GET /api/watchlist`** → 200
```json
[{"ticker": "AAPL", "added_at": "2026-12-23T13:00:00Z"}, {"ticker": "GOOGL", "added_at": "2026-12-23T13:00:00Z"}]
```

**`POST /api/watchlist`** — request `{"ticker": "PYPL"}` → 200 `{"ticker": "PYPL", "added_at": "..."}`. Idempotent: adding a ticker already on the watchlist returns the existing entry. Invalid ticker → 400.

**`DELETE /api/watchlist/{ticker}`** → 204. Not on watchlist → 404.

**`GET /api/chat`** → 200
```json
[
  {"id": 1, "role": "user", "content": "Buy 10 AAPL", "actions": null, "created_at": "..."},
  {"id": 2, "role": "assistant", "content": "Done: bought 10 AAPL at $191.75.", "actions": {"trades": [...], "watchlist_changes": []}, "created_at": "..."}
]
```

**`POST /api/chat`** — request `{"message": "Buy 10 AAPL and watch PYPL"}` → 200 (the stored assistant message)
```json
{
  "id": 2,
  "role": "assistant",
  "content": "Bought 10 AAPL at $191.75 and added PYPL to your watchlist.",
  "actions": {
    "trades": [
      {"ticker": "AAPL", "side": "buy", "quantity": 10.0, "status": "executed", "price": 191.75},
      {"ticker": "TSLA", "side": "buy", "quantity": 500.0, "status": "failed", "error": "Insufficient cash"}
    ],
    "watchlist_changes": [
      {"ticker": "PYPL", "action": "add", "status": "executed"}
    ]
  },
  "created_at": "2026-12-23T14:05:01Z"
}
```

**`GET /api/health`** → 200 `{"status": "ok"}`

---

## 10. LLM Integration

When writing code to make calls to LLMs, use cerebras-inference skill to use LiteLLM via OpenRouter to the `openrouter/openai/gpt-oss-120b` model with Cerebras as the inference provider. Structured Outputs should be used to interpret the results.

There is an OPENROUTER_API_KEY in the .env file in the project root.

### How It Works

When the user sends a chat message, the backend:

1. Loads the user's current portfolio context (cash, positions with P&L, watchlist with live prices, total portfolio value)
2. Loads the last 20 messages from the `chat_messages` table
3. Constructs a prompt with a system message, portfolio context, conversation history, and the user's new message
4. Calls the LLM via LiteLLM → OpenRouter, requesting structured output, using the cerebras-inference skill
5. Parses the complete structured JSON response
6. Auto-executes trades, then watchlist changes, **in order, each independently** — a failed action does not stop the others
7. Stores the user message and the assistant message (with per-action results in `actions`) in `chat_messages`
8. Returns the assistant message to the frontend (no token-by-token streaming — Cerebras inference is fast enough that a loading indicator is sufficient)

The assistant's `content` is the LLM's `message`. Per-action success/failure is reported in `actions`, and the frontend shows each action inline (executed or failed with the error) under the message, so the user sees failures even if the LLM's message does not mention them.

### Structured Output Schema

```json
{
  "message": "Your conversational response to the user",
  "trades": [
    {"ticker": "AAPL", "side": "buy", "quantity": 10}
  ],
  "watchlist_changes": [
    {"ticker": "PYPL", "action": "add"}
  ]
}
```

- `message` (required): The conversational text shown to the user
- `trades` (optional): Array of trades to auto-execute. Each goes through the same rules as manual trades (Section 8)
- `watchlist_changes` (optional): Array of `add`/`remove` watchlist modifications

**Build incrementally**: ship `message` + `trades` first; add `watchlist_changes` as a second increment.

### Auto-Execution

Trades specified by the LLM execute automatically — no confirmation dialog. This is a deliberate design choice:
- It's a simulated environment with fake money, so the stakes are zero
- It creates an impressive, fluid demo experience
- It demonstrates agentic AI capabilities — the core theme of the course

### System Prompt Guidance

The LLM should be prompted as "FinAlly, an AI trading assistant" with instructions to:
- Analyze portfolio composition, risk concentration, and P&L
- Suggest trades with reasoning
- Execute trades when the user asks or agrees
- Manage the watchlist proactively
- Be concise and data-driven in responses
- Always respond with valid structured JSON

### Failure Handling

If `OPENROUTER_API_KEY` is missing (and `LLM_MOCK` is not `true`), or the LLM call or JSON parsing fails, `POST /api/chat` still returns 200 with a friendly assistant message (e.g. *"AI chat is not configured. Add OPENROUTER_API_KEY to your .env file and restart."* or *"Sorry, I couldn't process that request. Please try again."*) and no actions. No trades are executed in these cases.

### LLM Mock Mode

When `LLM_MOCK=true`, the backend returns deterministic responses instead of calling OpenRouter. Rules, checked case-insensitively against the user message, first match wins:

| User message contains | Mock response |
|---|---|
| `buy` | message `"Mock: buying 1 share of AAPL."`, trades `[{"ticker": "AAPL", "side": "buy", "quantity": 1}]` |
| `sell` | message `"Mock: selling 1 share of AAPL."`, trades `[{"ticker": "AAPL", "side": "sell", "quantity": 1}]` |
| `watch` | message `"Mock: adding PYPL to your watchlist."`, watchlist_changes `[{"ticker": "PYPL", "action": "add"}]` |
| anything else | message `"Mock: I am FinAlly, your AI trading assistant."`, no actions |

Mock responses go through the same execution and storage path as real ones.

---

## 11. Frontend Design

### Layout

The frontend is a single-page application with a dense, terminal-inspired layout. The specific component architecture and layout system is up to the Frontend Engineer, but the UI should include these elements:

- **Watchlist panel** — grid/table of watched tickers with: ticker symbol, current price (flashing green/red on change), "Chg %" (`session_change_percent` from SSE), and a sparkline mini-chart (accumulated from SSE since page load). Add-ticker input and a remove button per row.
- **Main chart area** — larger chart for the currently selected ticker, with at minimum price over time (accumulated from SSE since page load). Clicking a ticker in the watchlist selects it here.
- **Positions table** — tabular view of all positions: ticker, quantity, avg cost, current price, unrealized P&L, % change
- **Trade bar** — ticker field, quantity field (shares, step 0.01), buy button, sell button. Market orders, instant fill. Errors from the API are shown inline.
- **AI chat panel** — fixed (non-collapsible) sidebar. Message input, scrolling conversation history (loaded from `GET /api/chat` on page load), loading indicator while waiting for the response. Trade executions and watchlist changes shown inline as confirmations or failures.
- **Header** — portfolio total value (updating live from SSE prices × positions), connection status indicator, cash balance
- **Portfolio heatmap** *(lower priority — build last)* — treemap where each rectangle is a position, sized by portfolio weight, colored by unrealized P&L % (green = profit, red = loss)
- **P&L chart** *(lower priority — build last)* — line chart of total portfolio value over the last hour, from `GET /api/portfolio/history`

### Technical Notes

- Use `EventSource` for SSE connection to `/api/stream/prices`; map `EventSource` state to the connection dot (open = green, connecting = yellow, closed = red)
- **Charts**: TradingView Lightweight Charts (canvas) for the main price chart, sparklines and P&L chart
- **Heatmap**: `d3-hierarchy` treemap layout rendered as absolutely positioned divs
- Price flash effect: on receiving a new price, briefly apply a CSS class with background color transition, then remove it
- All API calls go to the same origin (`/api/*`) — no CORS configuration needed
- Tailwind CSS for styling with a custom dark theme

---

## 12. Docker & Deployment

### Multi-Stage Dockerfile

```
Stage 1: Node 20 slim
  - Copy frontend/
  - npm install && npm run build (produces static export)

Stage 2: Python 3.12 slim
  - Install uv
  - Copy backend/
  - uv sync (install Python dependencies from lockfile)
  - Copy frontend build output into a static/ directory
  - Expose port 8000
  - CMD: uvicorn serving FastAPI app
```

FastAPI serves the static frontend files and all API routes on port 8000. A `.dockerignore` excludes `.env`, `node_modules`, `.venv` and `db/`.

### docker-compose.yml

A single `docker-compose.yml` replaces per-OS start/stop scripts:
- builds the image from the `Dockerfile`
- maps port `8000:8000`
- loads the root `.env` via `env_file`
- mounts a named volume `finally-data` at `/app/db` (data persists across restarts)

```bash
docker compose up -d --build   # start (idempotent)
docker compose down            # stop; the volume and data are kept
```

The README tells the user to open `http://localhost:8000`.

### Optional Cloud Deployment

The container is designed to deploy to AWS App Runner, Render, or any container platform. A Terraform configuration for App Runner may be provided in a `deploy/` directory as a stretch goal, but is not part of the core build.

---

## 13. Testing Strategy

Priority: backend unit tests first, then a small set of E2E smoke tests. Frontend unit tests are kept light.

### Backend Unit Tests (pytest) — primary

- Market data: already complete (73 tests); extend for `open_price` / `session_change_percent` and the `on_tick` callback
- Portfolio: trade execution, average cost, P&L calculations, edge cases (insufficient cash, insufficient shares, zero/negative/rounded-to-zero quantity, sell leaving < 0.1 share, selling at a loss, trading an untracked ticker)
- Watchlist: add/remove, invalid tickers, removing a held ticker keeps it tracked
- LLM: structured output parsing for all valid schemas, malformed responses, per-action independent execution, mock mode rules, missing API key message
- API routes: status codes and response shapes as in Section 9

### Frontend Unit Tests — light

- Pure calculation functions (total value, P&L) and SSE payload handling
- Component tests only where cheap

### E2E Tests (in `test/`)

**Infrastructure**: `test/docker-compose.test.yml` spins up the app container plus a Playwright container. This keeps browser dependencies out of the production image.

**Environment**: Tests run with `LLM_MOCK=true`.

**Smoke scenarios** (keep to this list):
- Fresh start: default watchlist appears, $10k balance shown, prices are streaming
- Add and remove a ticker from the watchlist
- Buy shares: cash decreases, position appears; sell all: position disappears
- AI chat (mocked): send "buy", response appears with the trade shown inline
