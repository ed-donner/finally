# FinAlly — AI Trading Workstation

## Project Specification

## 1. Vision

FinAlly (Finance Ally) is a visually stunning AI-powered trading workstation that streams live market data, lets users trade a simulated portfolio, and integrates an LLM chat assistant that can analyze positions and execute trades on the user's behalf. It looks and feels like a modern Bloomberg terminal with an AI copilot.

This is the capstone project for an agentic AI coding course. It is built entirely by Coding Agents demonstrating how orchestrated AI agents can produce a production-quality full-stack application. Agents interact through files in `planning/`.

## 2. User Experience

### First Launch

The user runs a single Docker command (or a provided start script). A browser opens to `http://localhost:8000`. No login, no signup. They immediately see:

- A watchlist of 10 default tickers with live-updating prices in a grid
- $10,000 in virtual cash
- A dark, data-rich trading terminal aesthetic
- An AI chat panel ready to assist

### What the User Can Do

- **Watch prices stream** — prices flash green (uptick) or red (downtick) with subtle CSS animations that fade
- **View sparkline mini-charts** — price action beside each ticker in the watchlist, accumulated on the frontend from the SSE stream since page load (sparklines fill in progressively)
- **Click a ticker** to see a larger detailed chart in the main chart area
- **Buy and sell shares** — market orders only, instant fill at current price, no fees, no confirmation dialog. Only tickers that have a live price (watchlist or held positions) can be traded.
- **Monitor their portfolio** — a heatmap (treemap) showing positions sized by weight and colored by P&L, plus a P&L chart tracking total portfolio value over time
- **View a positions table** — ticker, quantity, average cost, current price, unrealized P&L, % change
- **Chat with the AI assistant** — ask about their portfolio, get analysis, and have the AI execute trades and manage the watchlist through natural language. Chat history survives a page reload.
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
│  Background tasks:                              │
│  ├── market data (simulator or Massive poller)  │
│  └── portfolio snapshots (every 30s)            │
└─────────────────────────────────────────────────┘
```

- **Frontend**: Next.js with TypeScript, built as a static export (`output: 'export'`), served by FastAPI as static files. The app is a single page (`/` only, no dynamic routes).
- **Backend**: FastAPI (Python), managed as a `uv` project
- **Database**: SQLite, single file at `db/finally.db`, volume-mounted for persistence
- **Real-time data**: Server-Sent Events (SSE) — simpler than WebSockets, one-way server→client push, works everywhere
- **AI integration**: LiteLLM → OpenRouter (Cerebras for fast inference), with structured outputs for trade execution
- **Market data**: Environment-variable driven — simulator by default, real data via Massive API if key provided

### Why These Choices

| Decision                | Rationale                                                                                     |
| ----------------------- | --------------------------------------------------------------------------------------------- |
| SSE over WebSockets     | One-way push is all we need; simpler, no bidirectional complexity, universal browser support  |
| Static Next.js export   | Single origin, no CORS issues, one port, one container, simple deployment                     |
| SQLite over Postgres    | No auth = no multi-user = no need for a database server; self-contained, zero config          |
| Single Docker container | Students run one command; no docker-compose for production, no service orchestration          |
| uv for Python           | Fast, modern Python project management; reproducible lockfile; what students should learn     |
| Market orders only      | Eliminates order book, limit order logic, partial fills — dramatically simpler portfolio math |

---

## 4. Directory Structure

```
finally/
├── frontend/                 # Next.js TypeScript project (static export)
├── backend/                  # FastAPI uv project (Python)
│   └── db/                   # Schema SQL + seed logic (source code, NOT the database file)
├── planning/                 # Project-wide documentation for agents
│   ├── PLAN.md               # This document
│   ├── MASSIVE_API.md        # Massive REST API reference (endpoints, plans, code examples)
│   ├── MARKET_INTERFACE.md   # Market data interface, price cache, SSE, Massive source design
│   ├── MARKET_SIMULATOR.md   # Simulator model, parameters and code structure
│   └── ...                   # Additional agent reference docs
├── scripts/
│   ├── start_mac.sh          # Launch Docker container (macOS/Linux)
│   ├── stop_mac.sh           # Stop Docker container (macOS/Linux)
│   ├── start_windows.ps1     # Launch Docker container (Windows PowerShell)
│   └── stop_windows.ps1      # Stop Docker container (Windows PowerShell)
├── test/                     # Playwright E2E tests + docker-compose.test.yml
├── db/                       # Runtime volume mount target (finally.db lives here)
│   └── .gitkeep              # Directory exists in repo; finally.db is gitignored
├── Dockerfile                # Multi-stage build (Node → Python)
├── docker-compose.yml        # Optional convenience wrapper
├── .env                      # Environment variables (gitignored, .env.example committed)
└── .gitignore
```

### Key Boundaries

- **`frontend/`** is a self-contained Next.js project. It knows nothing about Python. It talks to the backend via `/api/*` endpoints and `/api/stream/*` SSE endpoints, using only the contract in Section 8. Internal structure is up to the Frontend Engineer agent.
- **`backend/`** is a self-contained uv project with its own `pyproject.toml`. It owns all server logic including database initialization, schema, seed data, API routes, SSE streaming, market data, and LLM integration. Internal structure is up to the Backend/Market Data agents.
- **`backend/db/`** contains schema SQL definitions and seed logic (code only). The backend lazily initializes the database on startup — creating tables and seeding default data if the SQLite file doesn't exist or is empty.
- **`db/`** at the top level holds the SQLite file **in local development only**. It is created at `DB_PATH`, which defaults to `db/finally.db` relative to the project root. In Docker the database lives in the named volume `finally-data`, mounted at `/app/db` with `DB_PATH=/app/db/finally.db`. The project `db/` folder is not used by Docker.
- **`planning/`** contains project-wide documentation, including this plan. All agents reference files here as the shared contract.
- **`test/`** contains Playwright E2E tests and supporting infrastructure (e.g., `docker-compose.test.yml`). Unit tests live within `frontend/` and `backend/` respectively, following each framework's conventions.
- **`scripts/`** contains start/stop scripts that wrap Docker commands.

---

## 5. Environment Variables

```bash
# OpenRouter API key for LLM chat. The app starts and works without it;
# only /api/chat degrades (see Section 9, "Failure Handling").
OPENROUTER_API_KEY=your-openrouter-api-key-here

# Optional: Massive (Polygon.io) API key for real market data
# If not set, the built-in market simulator is used (recommended for most users)
# A free (Basic) key gives end-of-day prices only; live prices need Starter or above
MASSIVE_API_KEY=

# Optional: Massive snapshot poll interval in seconds (default 15; paid plans only,
# a free key ignores it and refreshes end-of-day prices hourly)
MASSIVE_POLL_SECONDS=15

# Optional: Set to "true" for deterministic mock LLM responses (testing)
LLM_MOCK=false

# Optional: SQLite file location (default: <project root>/db/finally.db;
# the Dockerfile sets /app/db/finally.db)
DB_PATH=
```

### Behavior

- If `MASSIVE_API_KEY` is set and non-empty → backend uses Massive REST API for market data
- If `MASSIVE_API_KEY` is absent or empty → backend uses the built-in market simulator
- If `LLM_MOCK=true` → backend returns deterministic mock LLM responses (for E2E tests)
- **There is one `.env` file, in the project root.** It is the single source of configuration:
  - **Docker**: the start scripts pass it with `docker run --env-file .env` (run from the project root). The image does not contain `.env`. Because `.env` is gitignored and `--env-file` fails if the file is missing, the start scripts first copy `.env.example` to `.env` when `.env` doesn't exist. They then warn that chat stays in its degraded mode until `OPENROUTER_API_KEY` is filled in.
  - **Local dev**: the backend loads the project-root `.env` with `python-dotenv` (resolved relative to the backend package, i.e. `../.env` from `backend/`). Variables already set in the process environment take precedence, so `--env-file` and dotenv never conflict.

---

## 6. Market Data

### Two Implementations, One Interface

Both the simulator and the Massive client implement the same abstract interface. The backend selects which to use based on the environment variable. All downstream code (SSE streaming, price cache, frontend) is agnostic to the source.

The detailed design is in three companion docs: `MARKET_INTERFACE.md` (interface, price cache, SSE, wiring), `MARKET_SIMULATOR.md` (simulator) and `MASSIVE_API.md` (Massive endpoints). This section stays the requirement; where a companion doc disagrees, this section wins.

**Build the simulator first.** The Massive client is a stretch goal, built after the core app works end-to-end, behind the same interface.

### Priced Tickers

The set of tickers that the market data source prices is **the watchlist ∪ tickers with an open position**. Removing a held ticker from the watchlist only hides it from the watchlist panel; it keeps being priced so the position's P&L stays live. When a ticker is added to the watchlist, the data source must put a price for it into the cache **before** the add request returns (simulator: its seed price; Massive: an immediate one-off fetch for that ticker), so it can be traded straight away.

A ticker that leaves the priced set is dropped from the cache and from the SSE payload. This happens when it is removed from the watchlist and not held, or fully sold and not watched. If it is added again later, it is re-seeded, which resets `session_open`.

**Startup order:** initialise the DB, then start the market data source and seed every priced ticker (watchlist ∪ positions), then start the snapshot task, and only then serve requests. This way `/api/portfolio` and the first snapshot never see an unpriced position.

### Ticker Validation

All ticker input (watchlist adds, trades, LLM actions) is trimmed and uppercased, then must match `^[A-Z]{1,5}(\.[A-Z]{1,2})?$` (e.g. `AAPL`, `BRK.B`); otherwise 400.

- **Simulator**: accepts any valid symbol. Known tickers start from realistic seed prices; an unknown ticker gets a seed price between $50 and $300 derived from a **stable** hash of the symbol, and default volatility. For example: `50 + int(hashlib.sha256(sym.encode()).hexdigest(), 16) % 25001 / 100`. Do not use Python's built-in `hash()`, which is randomised per process, so the price would change on every restart.
- **Massive**: the immediate fetch on add doubles as validation — a ticker the API doesn't recognise is rejected with 400 and not added.

### Simulator (Default)

- Generates prices using geometric Brownian motion (GBM) with configurable drift and volatility per ticker
- Ticks at ~500ms intervals, but each tick moves only a random subset (about a third) of tickers. Every ticker changing every tick would make the whole grid flash constantly.
- Correlated moves across tickers (e.g., tech stocks move together)
- Occasional random "events" — sudden 2-5% moves on a ticker for drama
- Starts from realistic seed prices (e.g., AAPL ~$190, GOOGL ~$175, etc.)
- Runs as an in-process background task — no external dependencies
- **Known behaviour:** simulator prices are not persisted. After a restart, every ticker starts again from its seed price, so unrealised P&L jumps and the P&L chart shows a step. This is accepted for the demo, so do not "fix" it.

### Massive API (Optional, Stretch Goal)

- REST API polling (not WebSocket) — simpler; WebSockets aren't on the free tier
- Base URL `https://api.massive.com`, key sent as `Authorization: Bearer <key>`, called with async `httpx` (the official SDK is synchronous and would block the event loop)
- **Plan matters.** The free Basic plan (5 calls/min) has **no snapshot endpoint and only end-of-day data**. Starter and Developer get 15-minute delayed snapshots; Advanced and above are real-time. Paid plans have no per-minute call limit.
- The source picks one of two modes at startup:
  - **Snapshot mode** (Starter and above): the multi-ticker snapshot endpoint, **one call per poll** covering all priced tickers, every `MASSIVE_POLL_SECONDS` (default 15). Price = last trade, else the latest minute bar close, else the day close, else the previous close. `session_open` = previous close.
  - **End-of-day mode** (free key; chosen when the snapshot call returns 403): the daily market summary endpoint returns every ticker's bar for one date in one call. Price = the latest session's close, `session_open` = the session before's close. Refreshed hourly; prices don't move during the day, so nothing flashes. Adding a ticker is looked up in the stored day's results, with no extra call.
- On a 429 the poll interval backs off (doubling, up to 5 minutes). A failed poll leaves the cache unchanged.
- Parses the REST response into the same format as the simulator
- Between polls, SSE keeps pushing every ~500ms, re-sending the cached values

### Shared Price Cache

- A single background task (simulator or Massive poller) writes to an in-memory price cache
- For each ticker the cache holds: `price`, `previous_price` (the prior update), `session_open`, and `timestamp`
- Only an actual update to a ticker changes its entry. A ticker the simulator doesn't move this tick (or that a Massive poll returns unchanged) keeps its `price`, `previous_price` and `timestamp` as they were, so `direction` keeps reporting the last real move. On an update, `previous_price` becomes the old `price` and `timestamp` becomes the update time.
- **`session_open`** is the baseline for "daily change %": the seed price for the simulator (set when the ticker is first priced), and the previous session's close for Massive (in both modes)
- SSE streams read from this cache and push updates to connected clients
- This architecture supports future multi-user scenarios without changes to the data layer

### SSE Streaming

- Endpoint: `GET /api/stream/prices`
- Long-lived SSE connection; client uses native `EventSource` API
- Every ~500ms the server sends **one batched, unnamed `data:` event** containing all priced tickers (see the Section 8 contract for the payload)
- Client handles reconnection automatically (EventSource has built-in retry)

---

## 7. Database

### SQLite with Lazy Initialization

The backend checks for the SQLite database (at `DB_PATH`) on startup. If the file doesn't exist or tables are missing, it creates the schema and seeds default data. This means:

- No separate migration step
- No manual database setup
- Fresh Docker volumes start with a clean, seeded database automatically

### Schema

All tables include a `user_id` column defaulting to `"default"` — except `users_profile`, whose `id` **is** the user id. This is hardcoded for now (single-user) but enables future multi-user support without schema migration.

**users_profile** — User state (cash balance)

- `id` TEXT PRIMARY KEY (the user id; default: `"default"`)
- `cash_balance` REAL (default: `10000.0`)
- `created_at` TEXT (ISO timestamp)

**watchlist** — Tickers the user is watching

- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `added_at` TEXT (ISO timestamp)
- UNIQUE constraint on `(user_id, ticker)`

**positions** — Current holdings (one row per ticker per user)

- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `quantity` REAL (fractional shares supported)
- `avg_cost` REAL
- `updated_at` TEXT (ISO timestamp)
- UNIQUE constraint on `(user_id, ticker)`

**trades** — Trade history (append-only log)

- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `side` TEXT (`"buy"` or `"sell"`)
- `quantity` REAL (fractional shares supported)
- `price` REAL
- `executed_at` TEXT (ISO timestamp)

**portfolio_snapshots** — Portfolio value over time (for P&L chart). Recorded every 30 seconds by a background task, and immediately after each trade execution. All snapshots are kept; there is no retention or aggregation job.

- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `total_value` REAL
- `recorded_at` TEXT (ISO timestamp)

**chat_messages** — Conversation history with LLM

- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `role` TEXT (`"user"` or `"assistant"`)
- `content` TEXT
- `actions` TEXT (JSON array of action results — same shape as `actions` in the `/api/chat` response; null for user messages)
- `created_at` TEXT (ISO timestamp)

### Default Seed Data

- One user profile: `id="default"`, `cash_balance=10000.0`
- Ten watchlist entries: AAPL, GOOGL, MSFT, AMZN, TSLA, NVDA, META, JPM, V, NFLX

### Trade Rules

These apply identically to manual trades and LLM trades (one shared function). The request models check only types (e.g. `side: Literal["buy", "sell"]`, `quantity: float`, so a wrong type gets FastAPI's 422). The ticker and quantity rules below are checked inside the shared trade function and return **400**. Do not use Pydantic `Field(gt=0)` or `pattern=`, because those would return 422 instead.

- **Check order**: the shared function checks in this order and stops at the first failure: (1) normalise and validate the ticker format, (2) price available, (3) quantity, (4) cash (buy) or shares (sell). The order fixes which error a request gets. For example, selling a ticker that is neither held nor watched fails with "No price available", not "Insufficient shares".
- **Error strings** (the `detail` of the 400, and the `error` of a failed chat action), with money formatted to 2 decimals and quantities to up to 4:
  - `"Invalid ticker: XYZ"`
  - `"No price available for XYZ"`
  - `"Quantity must be greater than 0"`
  - `"Insufficient cash: need $1902.40, have $1500.00"`
  - `"Insufficient shares: hold 2"`
- **Ticker** is normalised and validated (Section 6). It must have a price in the cache. Tickers are not auto-added to the watchlist on trade.
- **Quantity** must be > 0 and is rounded to 4 decimal places; a quantity that rounds to 0 is rejected.
- **Price** is the cached price at execution time.
- **Buy**: requires `cash_balance >= quantity × price`. New `avg_cost` = weighted average of the existing and new shares.
- **Sell**: requires `quantity <= held quantity + 1e-9`. The tolerance absorbs float error after fractional buys. `avg_cost` is unchanged. If the remaining quantity is < 1e-9, it is clamped to zero and the position row is **deleted**; a later buy starts fresh.
- **Atomicity**: each trade runs in a single SQLite transaction (`BEGIN IMMEDIATE`) that reads and updates cash, the position, and the trades log together, so concurrent manual and LLM trades cannot double-spend.
- After a successful trade, a portfolio snapshot is recorded.
- Money is stored as full-precision REAL; rounding to cents happens only for display.

---

## 8. API Endpoints

### Endpoint List

| Method | Path                      | Description                                                                 |
| ------ | ------------------------- | --------------------------------------------------------------------------- |
| GET    | `/api/stream/prices`      | SSE stream of live price updates                                            |
| GET    | `/api/portfolio`          | Current positions, cash balance, total value, unrealized P&L                |
| POST   | `/api/portfolio/trade`    | Execute a trade: `{ticker, quantity, side}`                                 |
| GET    | `/api/portfolio/history`  | Portfolio value snapshots over time (for P&L chart)                         |
| GET    | `/api/watchlist`          | Current watchlist tickers with latest prices                                |
| POST   | `/api/watchlist`          | Add a ticker: `{ticker}`                                                    |
| DELETE | `/api/watchlist/{ticker}` | Remove a ticker                                                             |
| POST   | `/api/chat`               | Send a message, receive complete JSON response (message + executed actions) |
| GET    | `/api/chat/history`       | Recent chat messages, to restore the chat panel on page load                |
| GET    | `/api/health`             | Health check (for Docker/deployment)                                        |

### Contract

This section is the contract between the frontend and backend agents. Field names are exact. Timestamps in REST responses are ISO 8601 UTC strings; numbers are unrounded.

**Errors** — every error uses FastAPI's shape `{"detail": "Human-readable message"}`:

- `400` — business rule failure (invalid ticker, no price, insufficient cash/shares, bad quantity)
- `404` — not found (e.g. deleting a ticker that isn't on the watchlist)
- `422` — request body fails schema validation (FastAPI default)

**`GET /api/stream/prices`** — every ~500ms, one event:

```
data: {"AAPL": {"ticker": "AAPL", "price": 190.12, "previous_price": 190.05, "session_open": 189.50, "change_pct": 0.327, "direction": "up", "timestamp": 1764316800.5}, "MSFT": {...}}
```

- `direction` is `"up"`, `"down"` or `"flat"` (price vs previous_price). It reflects the ticker's last update, not necessarily this event (see Shared Price Cache in Section 6).
- `timestamp` changes only when the ticker's price was updated. The frontend appends a point to the main chart and sparkline only when `timestamp` advances.
- The payload contains every **priced** ticker, which can include held tickers that are not on the watchlist. It is not the list of watchlist rows.
- `change_pct` = `(price - session_open) / session_open × 100`
- `timestamp` is Unix epoch seconds (float). For Lightweight Charts, the frontend floors it to whole seconds; `series.update()` with an equal time replaces the last point, so two ticks per second is fine.

**`GET /api/portfolio`** → `200`

```json
{
  "cash_balance": 8095.0,
  "positions_value": 1912.4,
  "total_value": 10007.4,
  "unrealized_pnl": 7.4,
  "positions": [
    {
      "ticker": "AAPL",
      "quantity": 10.0,
      "avg_cost": 190.5,
      "current_price": 191.24,
      "market_value": 1912.4,
      "unrealized_pnl": 7.4,
      "unrealized_pnl_pct": 0.388
    }
  ]
}
```

`current_price` is always a number. If a position has no cached price (which the startup order in Section 6 should prevent), it falls back to `avg_cost`, giving a P&L of 0.

**`POST /api/portfolio/trade`** — body `{"ticker": "AAPL", "quantity": 10, "side": "buy"}` → `200`

```json
{
  "trade": { "id": "uuid", "ticker": "AAPL", "side": "buy", "quantity": 10.0, "price": 190.5, "executed_at": "2026-11-28T14:00:00Z" },
  "portfolio": { "...": "same shape as GET /api/portfolio" }
}
```

**`GET /api/portfolio/history`** → `200`, oldest first, all snapshots:

```json
[{ "total_value": 10000.0, "recorded_at": "2026-11-28T14:00:00Z" }]
```

**`GET /api/watchlist`** → `200`, in `added_at` order. `price`, `session_open` and `change_pct` may be `null` if the ticker hasn't been priced yet.

```json
[{ "ticker": "AAPL", "price": 190.12, "session_open": 189.5, "change_pct": 0.327, "added_at": "2026-11-28T14:00:00Z" }]
```

**`POST /api/watchlist`** — body `{"ticker": "pypl"}` → `200` with the entry (same shape as a `GET /api/watchlist` item). Idempotent: adding a ticker already on the watchlist returns `200` with the existing entry.

**`DELETE /api/watchlist/{ticker}`** → `204`; `404` if not on the watchlist.

**`POST /api/chat`** — body `{"message": "Buy 5 NVDA"}` → `200`

```json
{
  "id": "uuid",
  "role": "assistant",
  "content": "Placing a buy for 5 NVDA, selling 3 TSLA, and adding PYPL to your watchlist.",
  "actions": [
    { "type": "trade", "ticker": "NVDA", "side": "buy", "quantity": 5, "status": "executed", "price": 875.2 },
    { "type": "trade", "ticker": "TSLA", "side": "sell", "quantity": 3, "status": "failed", "error": "Insufficient shares: hold 0" },
    { "type": "watchlist", "ticker": "PYPL", "action": "add", "status": "executed" }
  ],
  "created_at": "2026-11-28T14:00:00Z"
}
```

- `actions` is always an array (possibly empty). `price` is present only on executed trades; `error` only on failures.

**`GET /api/chat/history`** → `200`, the last 100 messages, oldest first, each with the same shape as the `/api/chat` response (`actions` is `null` for user messages).

**`GET /api/health`** → `200 {"status": "ok"}`

---

## 9. LLM Integration

When writing code to make calls to LLMs, use cerebras-inference skill to use LiteLLM via OpenRouter to the `openrouter/openai/gpt-oss-120b` model with Cerebras as the inference provider. Structured Outputs should be used to interpret the results.

There is an OPENROUTER_API_KEY in the .env file in the project root.

### How It Works

When the user sends a chat message, the backend:

1. Loads the user's current portfolio context (cash, positions with P&L, watchlist with live prices, total portfolio value)
2. Loads the **last 20 messages** from the `chat_messages` table as conversation history
3. Constructs a prompt with a system message, portfolio context, conversation history, and the user's new message
4. Calls the LLM via LiteLLM → OpenRouter, requesting structured output, using the cerebras-inference skill — **one LLM call per user message**. Use the async `litellm.acompletion` (with `timeout=30`) from the `async def` route. The skill's example uses the synchronous `litellm.completion`, which would block the event loop for up to 30 s and stall every SSE stream and the snapshot task.
5. Parses the complete structured JSON response
6. Auto-executes the actions: **watchlist changes first, then trades, in the order given**. Each action succeeds or fails independently; a failure does not stop the remaining actions.
7. Stores the user message, and the assistant message with the action results, in `chat_messages`
8. Returns the assistant message to the frontend in the Section 8 shape (no token-by-token streaming — Cerebras inference is fast enough that a loading indicator is sufficient)

### Structured Output Schema

The LLM is instructed to respond with JSON matching this schema:

```json
{
  "message": "Your conversational response to the user",
  "trades": [{ "ticker": "AAPL", "side": "buy", "quantity": 10 }],
  "watchlist_changes": [{ "ticker": "PYPL", "action": "add" }]
}
```

- `message`: The conversational text shown to the user
- `trades`: Array of trades to auto-execute (may be empty). Each trade goes through the same Trade Rules as manual trades (Section 7). `side` is an enum: `"buy"` or `"sell"`.
- `watchlist_changes`: Array of watchlist modifications (may be empty). `action` is an enum: `"add"` or `"remove"`.

All three fields are **required** in the JSON schema, with `additionalProperties: false` on every object. Strict structured-output modes reject schemas with optional properties. The parser still treats a missing array as empty, to stay tolerant.

**Watchlist action semantics** mirror the REST endpoints. `add` on a ticker already watched is `executed` (idempotent). `remove` on a ticker that isn't on the watchlist is `failed`, with error `"XYZ is not on the watchlist"`.

Because watchlist changes run first, the LLM can add a new ticker and trade it in the same response.

### Auto-Execution

Trades specified by the LLM execute automatically — no confirmation dialog. This is a deliberate design choice:

- It's a simulated environment with fake money, so the stakes are zero
- It creates an impressive, fluid demo experience
- It demonstrates agentic AI capabilities — the core theme of the course

If an action fails validation (e.g., insufficient cash), there is **no second LLM call**. The failure is recorded in that action's result (`status: "failed"`, `error`), and the frontend shows it inline as an error confirmation under the assistant's message. The results are stored in `chat_messages.actions`. When the history is built for the LLM, a compact summary is appended to each assistant message's content, for example `[actions: buy 5 NVDA executed @875.20; sell 3 TSLA failed: Insufficient shares]`. This way the LLM sees past results and failures on the next turn.

### System Prompt Guidance

The LLM should be prompted as "FinAlly, an AI trading assistant" with instructions to:

- Analyze portfolio composition, risk concentration, and P&L
- Suggest trades with reasoning
- Execute trades when the user asks or agrees
- Phrase trades and watchlist changes as intent ("Placing a buy for 5 NVDA"), never as completed results with prices. The message is written before the actions run, so the LLM cannot know whether they succeed or what the fill price is. The inline action results are the source of truth.
- Manage the watchlist proactively
- Be concise and data-driven in responses
- Always respond with valid structured JSON

### Failure Handling

If `OPENROUTER_API_KEY` is missing or invalid, the LLM call errors or times out, or the response can't be parsed, `/api/chat` still returns `200` with an assistant message such as `"AI assistant unavailable — check OPENROUTER_API_KEY."` and an empty `actions` array. It never returns a 500 for LLM problems, and the rest of the app is unaffected.

- The LLM call has a **30 s timeout** (`timeout=30` on `litellm.acompletion`).
- The user message and the fallback reply are both stored in `chat_messages`, so the UI history matches what the user saw. Every fallback reply starts with the fixed prefix `"AI assistant unavailable"` (one shared constant in the backend), and its `actions` is an empty array like any other assistant message. Do not put a marker inside `actions`, which holds only action results. When building the history sent to the LLM, assistant messages with that prefix are **left out**. The user message before them stays in, so the LLM may see two consecutive user turns; that is fine.

### LLM Mock Mode

When `LLM_MOCK=true`, the backend returns deterministic mock responses instead of calling OpenRouter. This enables:

- Fast, free, reproducible E2E tests
- Development without an API key
- CI/CD pipelines

The mock matches the **whole** user message against anchored, case-insensitive regexes, and builds the same structured output the real LLM would, which then goes through normal execution. Because the patterns are anchored, "please don't buy 5 AAPL" matches nothing and trades nothing.

| Pattern (full message, case-insensitive)                    | Mock structured output                                                        |
| ----------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `^\s*buy\s+(\d+(?:\.\d+)?)\s+([A-Za-z.]+)\s*$`              | `message: "Mock: buying <qty> <TICKER>"`, one buy trade                        |
| `^\s*sell\s+(\d+(?:\.\d+)?)\s+([A-Za-z.]+)\s*$`             | `message: "Mock: selling <qty> <TICKER>"`, one sell trade                      |
| `^\s*(?:add\|watch)\s+([A-Za-z.]+)\s*$`                     | `message: "Mock: adding <TICKER> to watchlist"`, one watchlist add             |
| `^\s*remove\s+([A-Za-z.]+)\s*$`                             | `message: "Mock: removing <TICKER> from watchlist"`, one watchlist remove      |
| anything else                                               | `message: "Mock response: I'm FinAlly, your AI trading assistant."`, no actions |

- Quantities may be fractional (`buy 0.5 AAPL`).
- `<TICKER>` in the reply is the normalised (trimmed, uppercased) symbol, and `<qty>` is the quantity as typed.
- The captured ticker is passed on as-is. Invalid symbols are rejected by the normal Trade Rules / watchlist validation, as a `failed` action.

---

## 10. Frontend Design

### Layout

The frontend is a single-page application with a dense, terminal-inspired layout. The specific component architecture and layout system is up to the Frontend Engineer, but the UI should include these elements:

- **Watchlist panel** — grid/table of watched tickers. The rows come from `/api/watchlist`; SSE only supplies their prices. Do not render a row for every SSE key, because the stream also carries held tickers that are not watched. Each row shows: ticker symbol, current price (flashing green/red on change), daily change % (`change_pct` from SSE), and a sparkline mini-chart (accumulated from SSE since page load)
- **Main chart area** — larger chart for the currently selected ticker, with at minimum price over time. Clicking a ticker in the watchlist selects it here.
- **Portfolio heatmap** — treemap visualization where each rectangle is a position, sized by portfolio weight, colored by P&L (green = profit, red = loss)
- **P&L chart** — line chart showing total portfolio value over time, using data from `/api/portfolio/history`
- **Positions table** — tabular view of all positions: ticker, quantity, avg cost, current price, unrealized P&L, % change
- **Trade bar** — simple input area: ticker field, quantity field, buy button, sell button. Market orders, instant fill. API errors (`detail`) are shown inline next to the bar.
- **AI chat panel** — docked/collapsible sidebar. Message input, scrolling conversation history (loaded from `/api/chat/history` on page load), loading indicator while waiting for LLM response. Each action result is shown inline under the assistant message — executed as a confirmation, failed as an error with its `error` text.
- **Header** — portfolio total value (updating live), connection status indicator, cash balance

After any trade or watchlist change (manual or via chat), the frontend re-fetches `/api/portfolio` and `/api/watchlist`. Between fetches, position values and the header total are recalculated live from SSE prices.

`/api/portfolio/history` is fetched on page load, after each trade, and every 30 s, to match the snapshot cadence.

**Buffers are capped.** Each sparkline keeps the last 200 points, and the main chart keeps the last 5,000 points per ticker. A tab left open overnight would otherwise build up hundreds of thousands of points.

### Technical Notes

- Use `EventSource` for SSE connection to `/api/stream/prices`
- **Charting** (decided — do not substitute Recharts or other libraries):
  - **Main ticker chart and P&L chart**: TradingView Lightweight Charts (`lightweight-charts`, v5). Canvas-based and built for financial time series. Append live SSE ticks with `series.update()` rather than resetting the whole data set.
  - **Sparklines**: inline SVG `<polyline>` in a small React component. No chart library, so there is no per-row chart instance.
  - **Portfolio heatmap**: `d3-hierarchy` (`treemap()` with `treemapSquarify`) computes the rectangle layout. Render each position as an absolutely positioned `<div>` styled with Tailwind, colored green for profit and red for loss with intensity scaled by P&L %.
  - Lightweight Charts requires strictly ascending times in `setData()`, and throws on duplicates. Before calling `setData()` (P&L history, or the main chart when re-seeded from its buffer), floor times to whole seconds and **de-duplicate, keeping the last value per second**. A post-trade snapshot and the 30 s snapshot can land in the same second.
  - Lightweight Charts touches the browser window, so it must run client-side only: a `'use client'` component, with the chart created in `useEffect` and removed on unmount. This keeps the static export build working.
  - Lightweight Charts is Apache 2.0 and requires attribution to TradingView. Keep the default `attributionLogo` enabled.
- Price flash effect: when a ticker's price **differs from the last value the frontend received**, briefly apply a CSS class with a background color transition, then remove it. The color depends on whether the price rose or fell. Do not trigger the flash on every SSE event or from the `direction` field alone, because Massive mode re-sends unchanged cached prices.
- All API calls use relative same-origin paths (`/api/*`) — no CORS configuration, no hard-coded host
- Tailwind CSS for styling with a custom dark theme

---

## 11. Docker & Deployment

### Multi-Stage Dockerfile

```
Stage 1: Node 22 slim (node:22-slim — Node 20 reached end of life in April 2026)
  - Copy frontend/
  - npm install && npm run build (produces static export)

Stage 2: Python 3.12 slim
  - Install uv
  - Copy backend/
  - uv sync (install Python dependencies from lockfile)
  - Copy frontend build output into a static/ directory
  - ENV DB_PATH=/app/db/finally.db
  - Expose port 8000
  - CMD: uvicorn serving FastAPI app with `--host 0.0.0.0 --port 8000`
    (inside the container it must listen on all interfaces; the 127.0.0.1
    restriction comes from the `docker run -p` mapping, not from uvicorn)
```

FastAPI serves the static frontend files and all API routes on port 8000. All `/api/*` routers are registered first; the static directory is mounted last at `/` with `StaticFiles(directory="static", html=True)`, so API routes always take precedence and `/` serves `index.html`.

### Docker Volume

The SQLite database persists via a **named** Docker volume (not a bind mount):

```bash
docker run -v finally-data:/app/db -p 127.0.0.1:8000:8000 --env-file .env finally
```

The backend writes `finally.db` to `DB_PATH=/app/db/finally.db` inside the `finally-data` volume. The project's `db/` folder is used only by local development (Section 4). A named volume avoids Windows path-quoting and permission problems.

The port is bound to `127.0.0.1` only, on the host side of `-p`; uvicorn inside the container still listens on `0.0.0.0`. There is no auth, so binding to all interfaces would let anyone on the same network trade and spend the user's OpenRouter credits through `/api/chat`.

### Start/Stop Scripts

**`scripts/start_mac.sh`** (macOS/Linux):

- Creates `.env` from `.env.example` if `.env` is missing, and warns that `OPENROUTER_API_KEY` must be filled in for chat
- Builds the Docker image if not already built (or if `--build` flag passed)
- Runs the container with the named volume, the `127.0.0.1:8000:8000` port mapping, and the project-root `.env` file
- Prints the URL to access the app
- Optionally opens the browser

**`scripts/stop_mac.sh`** (macOS/Linux):

- Stops and removes the running container
- Does NOT remove the volume (data persists)

**`scripts/start_windows.ps1`** / **`scripts/stop_windows.ps1`**: PowerShell equivalents for Windows.

All scripts should be idempotent — safe to run multiple times.

### Local Development (without Docker)

- **Backend**: `cd backend && uv run uvicorn <app module> --reload --port 8000`. It reads the project-root `.env` via python-dotenv and writes to `db/finally.db`.
- **Frontend**: `cd frontend && npm run dev` (port 3000). `next.config` sets `output: 'export'` only for production builds, and in development only adds a rewrite of `/api/:path*` → `http://localhost:8000/api/:path*`. The frontend code still uses relative `/api` paths, so no CORS is needed in either mode.

### Optional Cloud Deployment

The container is designed to deploy to AWS App Runner, Render, or any container platform. A Terraform configuration for App Runner may be provided in a `deploy/` directory as a stretch goal, but is not part of the core build.

---

## 12. Testing Strategy

### Unit Tests (within `frontend/` and `backend/`)

**Backend (pytest)**:

- Market data: simulator generates valid prices, GBM math is correct, unknown tickers get deterministic seed prices, Massive API response parsing works, both implementations conform to the abstract interface
- Portfolio: trade execution logic, P&L calculations, edge cases (selling more than owned, buying with insufficient cash, selling at a loss, selling a full position deletes the row, quantity rounding, trading an unpriced ticker)
- LLM: structured output parsing handles all valid schemas, graceful handling of malformed responses, trade validation within chat flow, action ordering and independent failure, mock-mode patterns
- API routes: correct status codes, response shapes match the Section 8 contract, error handling

**Frontend (React Testing Library or similar)**:

- Component rendering with mock data
- Price flash animation triggers correctly on price changes
- Watchlist CRUD operations
- Portfolio display calculations
- Chat message rendering, loading state, and inline executed/failed action results

### E2E Tests (in `test/`)

**Infrastructure**: A separate `docker-compose.test.yml` in `test/` that spins up the app container plus a Playwright container. This keeps browser dependencies out of the production image.

**Environment**: Tests run with `LLM_MOCK=true` by default for speed and determinism, using the mock patterns in Section 9.

**Isolation**: there is no reset endpoint, so each test run must start from a fresh database:

- In `docker-compose.test.yml`, the app container has **no persistent volume**. `/app/db` is a `tmpfs` (or an anonymous volume removed with `down -v`), so every run starts with a newly seeded DB.
- The Playwright suite runs **serially** (`workers: 1`), because the scenarios share one portfolio.
- Only the "fresh start" scenario asserts absolute values ($10k cash, the default watchlist). Later scenarios assert changes relative to the state they find, for example "cash decreased by about qty × price" or "the position quantity increased by qty".

**Key Scenarios**:

- Fresh start: default watchlist appears, $10k balance shown, prices are streaming
- Add and remove a ticker from the watchlist
- Buy shares: cash decreases, position appears, portfolio updates
- Sell shares: cash increases, position updates or disappears
- Portfolio visualization: heatmap renders with correct colors, P&L chart has data points
- AI chat (mocked): send `buy 1 AAPL`, receive a response, trade execution appears inline. Then send a sell for a ticker that is **on the watchlist but not held** (e.g. `sell 1 NFLX`, after checking no NFLX position exists); the failure appears inline with `Insufficient shares: hold 0`.
- SSE resilience: break the stream from the browser side, using `page.context().setOffline(true)` or `page.route('**/api/stream/prices', r => r.abort())`. Assert that the status dot leaves green (yellow or red). Then restore the network (`setOffline(false)` / `page.unroute`) and assert that the dot returns to green and prices update again. Do not try to restart the app container from Playwright.

---

## 13. Build Order & Definition of Done

### Build Order

Section 8 is the contract, so frontend and backend work can run in parallel once it is agreed.

1. **Backend foundation** — uv project, FastAPI app, `DB_PATH` + lazy DB init and seed, `/api/health`
2. **Market data** — abstract interface, simulator, price cache, `/api/stream/prices`
3. **Portfolio & watchlist APIs** — Trade Rules (Section 7), snapshot background task, all portfolio and watchlist endpoints
4. **Frontend** — built against the Section 8 contract; can start in parallel with steps 1–3 using mocked responses
5. **LLM chat** — mock mode first, then the real LiteLLM/OpenRouter call; `/api/chat` and `/api/chat/history`
6. **Docker & scripts** — Dockerfile, start/stop scripts, `.env.example`
7. **E2E tests** — `test/docker-compose.test.yml` and the Playwright scenarios
8. **Stretch** — Massive API client; cloud deployment

### Definition of Done

- On a clean machine, `scripts/start_mac.sh` (or `start_windows.ps1`) produces a working app at `http://localhost:8000` with streaming prices and a working manual trade. With the `.env` copied unchanged from `.env.example`, chat answers with its degraded fallback reply and nothing breaks. After setting `LLM_MOCK=true` in `.env` (or filling in `OPENROUTER_API_KEY`) and restarting, a chat trade works.
- Restarting the container keeps the portfolio, watchlist and chat history
- All backend and frontend unit tests pass
- All E2E scenarios pass with `LLM_MOCK=true`
