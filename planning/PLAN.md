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
- **See change since page load** — each watchlist ticker shows its % change from the first price received after the page loaded (this is not a daily change)
- **Click a ticker** to see a larger detailed chart in the main chart area
- **Buy and sell shares** — market orders only, instant fill at current price, no fees, no confirmation dialog
- **Monitor their portfolio** — a heatmap (treemap) showing positions sized by weight and colored by P&L, plus a P&L chart tracking total portfolio value over time
- **View a positions table** — ticker, quantity, average cost, current price, unrealized P&L, % change against average cost
- **Chat with the AI assistant** — ask about their portfolio, get analysis, and have the AI execute trades and manage the watchlist through natural language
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
│  └── /*              Static file serving         │
│                      (Next.js export)            │
│                                                 │
│  SQLite database (volume-mounted)               │
│  Background task: market data polling/sim        │
└─────────────────────────────────────────────────┘
```

- **Frontend**: Next.js with TypeScript, built as a static export (`output: 'export'`), served by FastAPI as static files
- **Backend**: FastAPI (Python), managed as a `uv` project
- **Database**: SQLite, single file at `db/finally.db` relative to the backend's working directory (configurable with `DB_PATH`), volume-mounted in Docker
- **Real-time data**: Server-Sent Events (SSE) — simpler than WebSockets, one-way server→client push, works everywhere
- **AI integration**: LiteLLM → OpenRouter (Cerebras for fast inference), with structured outputs for trade execution
- **Market data**: Environment-variable driven — simulator by default, real data via Massive API if key provided

### Why These Choices

| Decision | Rationale |
|---|---|
| SSE over WebSockets | One-way push is all we need; simpler, no bidirectional complexity, universal browser support |
| Static Next.js export | Single origin, no CORS issues, one port, one container, simple deployment |
| SQLite over Postgres | No auth = no multi-user = no need for a database server; self-contained, zero config |
| Single Docker container | Students run one command; no docker-compose for production, no service orchestration |
| uv for Python | Fast, modern Python project management; reproducible lockfile; what students should learn |
| Market orders only | Eliminates order book, limit order logic, partial fills — dramatically simpler portfolio math |

---

## 4. Directory Structure

```
finally/
├── frontend/                 # Next.js TypeScript project (static export)
├── backend/                  # FastAPI uv project (Python)
│   └── app/db/               # Schema definitions and seed logic
├── planning/                 # Project-wide documentation for agents
│   ├── PLAN.md               # This document
│   └── ...                   # Additional agent reference docs
├── scripts/
│   ├── start_mac.sh          # Launch Docker container (macOS/Linux)
│   ├── stop_mac.sh           # Stop Docker container (macOS/Linux)
│   ├── start_windows.ps1     # Launch Docker container (Windows PowerShell)
│   └── stop_windows.ps1      # Stop Docker container (Windows PowerShell)
├── test/                     # Playwright E2E tests + docker-compose.test.yml
├── Dockerfile                # Multi-stage build (Node → Python)
├── docker-compose.yml        # Optional convenience wrapper
├── .env                      # Environment variables (gitignored, .env.example committed)
└── .gitignore
```

### Key Boundaries

- **`frontend/`** is a self-contained Next.js project. It knows nothing about Python. It talks to the backend via `/api/*` endpoints and `/api/stream/*` SSE endpoints. Internal structure is up to the Frontend Engineer agent.
- **`backend/`** is a self-contained uv project with its own `pyproject.toml`. It owns all server logic including database initialization, schema, seed data, API routes, SSE streaming, market data, and LLM integration. Internal structure is up to the Backend/Market Data agents.
- **`backend/app/db/`** contains schema SQL definitions and seed logic. The backend initializes the database at startup — creating tables and seeding default data if the SQLite file doesn't exist or is empty.
- **Runtime data** is not part of the source tree. The SQLite file is created at `DB_PATH` (default `db/finally.db`, relative to the backend's working directory; the parent directory is created if missing). In Docker this is `/app/db/finally.db`, on the named volume `finally-data`. There is no top-level `db/` directory.
- **`planning/`** contains project-wide documentation, including this plan. All agents reference files here as the shared contract.
- **`test/`** contains Playwright E2E tests and supporting infrastructure (e.g., `docker-compose.test.yml`). Unit tests live within `frontend/` and `backend/` respectively, following each framework's conventions.
- **`scripts/`** contains start/stop scripts that wrap Docker commands.

### Repository Setup (to do)

- `.gitignore`: ignore the SQLite file (`*.db`); anchor or remove the `lib/` rule, which would otherwise ignore `frontend/src/lib/`.
- Add `.env.example` with the variables in §5 (the README already refers to it).
- Update `README.md`: remove the top-level `db/` directory and publish the port on `127.0.0.1`.

---

## 5. Environment Variables

```bash
# Required for chat: OpenRouter API key (the rest of the app works without it)
OPENROUTER_API_KEY=your-openrouter-api-key-here

# Optional: Massive (Polygon.io) API key for real market data (needs a paid plan, see §6)
# If not set, the built-in market simulator is used (recommended for most users)
MASSIVE_API_KEY=

# Optional: Set to "true" for deterministic mock LLM responses (testing)
LLM_MOCK=false

# Optional: SQLite file location
DB_PATH=db/finally.db
```

### Behavior

- If `MASSIVE_API_KEY` is set and non-empty → backend uses Massive REST API for market data
- If `MASSIVE_API_KEY` is absent or empty → backend uses the built-in market simulator
- If `LLM_MOCK=true` → backend returns deterministic mock LLM responses (for E2E tests)
- If `OPENROUTER_API_KEY` is missing and `LLM_MOCK` is not `true` → `/api/chat` returns `503 llm_not_configured`; everything else works
- The backend reads `.env` from the project root (mounted into the container or read via docker `--env-file`)

---

## 6. Market Data

### Two Implementations, One Interface

Both the simulator and the Massive client implement the same abstract interface. The backend selects which to use based on the environment variable. All downstream code (SSE streaming, price cache, frontend) is agnostic to the source.

### Simulator (Default)

- Generates prices using geometric Brownian motion (GBM) with configurable drift and volatility per ticker
- Updates at ~500ms intervals
- Correlated moves across tickers (e.g., tech stocks move together)
- Occasional random "events" — sudden 2-5% moves on a ticker for drama
- Starts from realistic seed prices (e.g., AAPL ~$190, GOOGL ~$175, etc.); unknown tickers get a random price
- At startup, a ticker with an open position starts from the position's `avg_cost` instead, so a restart does not cause a large artificial P&L jump. Unrealized P&L therefore restarts at zero, and the P&L chart may show a step
- Runs as an in-process background task — no external dependencies

### Massive API (Optional)

- REST API polling (not WebSocket) — simpler
- Polls all tracked tickers in one snapshot call on a configurable interval (default 15 seconds; paid tiers can go as low as 2)
- **Needs a paid plan.** Massive's [full market snapshot docs](https://massive.com/docs/rest/stocks/snapshots/full-market-snapshot) list the free Stocks Basic plan as not included. Starter and Developer data is 15-minute delayed
- The last trade is only returned by plans that include trades, so the price is the first available of: last trade, latest minute close, day close, previous day close
- If the API rejects the key or plan, log a clear error. Prices stay empty and the UI shows "—"
- Parses REST response into the same format as the simulator

### Tracked Tickers

The set of priced tickers is **watchlist ∪ open positions**. The backend applies it at startup and after every watchlist change or trade:

- A ticker removed from the watchlist stays priced while a position in it is open, so it can still be valued and sold
- A ticker is dropped from the data source only when it is neither watched nor held

### Shared Price Cache

- A single background task (simulator or Massive poller) writes to an in-memory price cache
- The cache holds the latest price, previous price, and timestamp for each ticker
- SSE streams read from this cache and push updates to connected clients
- This architecture supports future multi-user scenarios without changes to the data layer

### SSE Streaming

- Endpoint: `GET /api/stream/prices`
- Long-lived SSE connection; client uses native `EventSource` API
- The server checks the cache every ~500ms and sends an event only when it has changed (about every 15s with Massive), so silence does not mean the connection is lost
- Each event holds **all** tracked tickers, keyed by symbol:

```
data: {"AAPL": {"ticker": "AAPL", "price": 191.25, "previous_price": 191.20, "timestamp": 1768487400.0, "change": 0.05, "change_percent": 0.0262, "direction": "up"}, "GOOGL": {...}}
```

- `timestamp` is Unix seconds; `change` and `change_percent` compare with the previous update only, not with the previous day
- The stream can include held tickers that are not on the watchlist; the watchlist panel ignores them
- Client handles reconnection automatically (EventSource has built-in retry)

### Changes Needed to the Existing Market Data Code

The market data component is complete apart from these items introduced by this plan:

1. The simulator accepts starting prices at startup (used for `avg_cost`)
2. The Massive client falls back to other price fields when there is no last trade, and reports plan or key errors clearly

---

## 7. Database

### SQLite Initialization at Startup

The backend checks for the SQLite database at startup, before the market data source and background tasks start. If the file doesn't exist or tables are missing, it creates the schema and seeds default data. This means:

- No separate migration step
- No manual database setup
- Fresh Docker volumes start with a clean, seeded database automatically

### Schema

All tables include a `user_id` column defaulting to `"default"` (in `users_profile`, the `id` column is the user id). This is hardcoded for now (single-user) but enables future multi-user support without schema migration.

**users_profile** — User state (cash balance)
- `id` TEXT PRIMARY KEY (default: `"default"`)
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

**portfolio_snapshots** — Portfolio value over time (for P&L chart). Recorded every 30 seconds by a background task, and immediately after each trade execution. No snapshot is recorded while any held ticker has no price.
- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `total_value` REAL
- `recorded_at` TEXT (ISO timestamp)

**chat_messages** — Conversation history with LLM
- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `role` TEXT (`"user"` or `"assistant"`)
- `content` TEXT
- `actions` TEXT (JSON — trades executed, watchlist changes made; null for user messages)
- `created_at` TEXT (ISO timestamp)

### Trade Rules

- Market orders fill at the cached price; with no cached price the trade is rejected
- `quantity` is rounded to 4 decimals and must then be greater than 0
- Trade value and cash are rounded to 2 decimals
- A buy needs `cash_balance >= quantity × price`; a sell needs `quantity <=` shares held (with a small float tolerance)
- A buy sets `avg_cost` to the weighted average; a sell leaves it unchanged
- A position whose quantity reaches zero (within tolerance) is deleted
- Cash, position and trade log are written in one transaction

### Default Seed Data

- One user profile: `id="default"`, `cash_balance=10000.0`
- Ten watchlist entries: AAPL, GOOGL, MSFT, AMZN, TSLA, NVDA, META, JPM, V, NFLX

---

## 8. API Endpoints

### Market Data
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/stream/prices` | SSE stream of live price updates |

### Portfolio
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/portfolio` | Current positions, cash balance, total value, unrealized P&L |
| POST | `/api/portfolio/trade` | Execute a trade: `{ticker, quantity, side}` |
| GET | `/api/portfolio/history` | Portfolio value snapshots over time (for P&L chart) |

### Watchlist
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/watchlist` | Current watchlist tickers with latest prices |
| POST | `/api/watchlist` | Add a ticker: `{ticker}` |
| DELETE | `/api/watchlist/{ticker}` | Remove a ticker |

### Chat
| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/chat` | Send a message, receive complete JSON response (message + executed actions) |
| GET | `/api/chat/history` | Recent messages, to restore the chat panel after a reload |

### System
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Health check (for Docker/deployment) |

### Conventions

- JSON in and out. REST timestamps are ISO 8601 UTC strings
- Tickers are trimmed and uppercased, then must match `^[A-Z]{1,5}$` (no dotted symbols such as BRK.B)
- Every error uses one shape, including request body validation (override FastAPI's default `422` response):

```json
{"error": {"code": "insufficient_cash", "message": "Need $1,912.50, have $500.00"}}
```

| Status | Codes |
|--------|-------|
| 400 | `invalid_request`, `invalid_ticker`, `invalid_quantity` |
| 404 | `not_in_watchlist` |
| 409 | `insufficient_cash`, `insufficient_shares`, `no_price` |
| 502 | `llm_error` (timeout, provider failure or malformed response) |
| 503 | `llm_not_configured` |

### Examples

**`GET /api/portfolio`** — `current_price` is `null` if no price is cached yet; that position then counts at `avg_cost` in the totals.

```json
{
  "cash_balance": 8100.00,
  "total_value": 10012.50,
  "unrealized_pnl": 12.50,
  "positions": [
    {"ticker": "AAPL", "quantity": 10, "avg_cost": 190.00, "current_price": 191.25,
     "market_value": 1912.50, "unrealized_pnl": 12.50, "unrealized_pnl_percent": 0.66}
  ]
}
```

**`POST /api/portfolio/trade`** — `side` is `"buy"` or `"sell"`. `position` is `null` after selling out.

```json
// request
{"ticker": "AAPL", "side": "buy", "quantity": 10}

// response 200
{
  "trade": {"id": "uuid", "ticker": "AAPL", "side": "buy", "quantity": 10, "price": 190.00,
            "executed_at": "2026-01-15T14:30:00Z"},
  "cash_balance": 8100.00,
  "position": {"ticker": "AAPL", "quantity": 10, "avg_cost": 190.00}
}
```

**`GET /api/portfolio/history`** — the last 24 hours, oldest first, downsampled to at most 500 points.

```json
{"snapshots": [{"total_value": 10012.50, "recorded_at": "2026-01-15T14:30:00Z"}]}
```

**`GET /api/watchlist`** — `price` is `null` until a price arrives.

```json
{"watchlist": [{"ticker": "AAPL", "price": 191.25, "added_at": "2026-01-15T14:00:00Z"}]}
```

**`POST /api/watchlist`** — adding a ticker that is already there changes nothing and returns `200` with the existing entry.

```json
// request
{"ticker": "PYPL"}

// response 200
{"ticker": "PYPL", "price": 62.10, "added_at": "2026-01-15T14:31:00Z"}
```

**`DELETE /api/watchlist/{ticker}`** — `404 not_in_watchlist` if absent.

```json
{"ticker": "PYPL"}
```

**`POST /api/chat`** — returns the assistant message with the result of each action. A failed action still returns `200`.

```json
// request
{"message": "Add PYPL and buy 1000 AAPL"}

// response 200
{
  "id": "uuid",
  "role": "assistant",
  "content": "Adding PYPL and placing the AAPL order.",
  "actions": {
    "watchlist_changes": [{"ticker": "PYPL", "action": "add", "status": "ok", "error": null}],
    "trades": [
      {"ticker": "AAPL", "side": "buy", "quantity": 1000, "status": "failed", "price": null,
       "error": {"code": "insufficient_cash", "message": "Need $191,250.00, have $10,000.00"}}
    ]
  },
  "created_at": "2026-01-15T14:32:00Z"
}
```

A successful trade has `"status": "ok"`, the fill `price` and `"error": null`.

**`GET /api/chat/history`** — the last 50 messages, oldest first, in the same shape as above (`actions` is `null` for user messages).

```json
{"messages": [{"id": "uuid", "role": "user", "content": "Add PYPL", "actions": null,
               "created_at": "2026-01-15T14:31:00Z"}]}
```

**`GET /api/health`**

```json
{"status": "ok"}
```

---

## 9. LLM Integration

When writing code to make calls to LLMs, use cerebras-inference skill to use LiteLLM via OpenRouter to the `openrouter/openai/gpt-oss-120b` model with Cerebras as the inference provider. Structured Outputs should be used to interpret the results.

There is an OPENROUTER_API_KEY in the .env file in the project root.

### How It Works

When the user sends a chat message, the backend:

1. Loads the user's current portfolio context (cash, positions with P&L, watchlist with live prices, total portfolio value)
2. Loads the last 20 messages from the `chat_messages` table, including the results of their actions
3. Constructs a prompt with a system message, portfolio context, conversation history, and the user's new message
4. Calls the LLM via LiteLLM → OpenRouter, requesting structured output, using the cerebras-inference skill
5. Parses the complete structured JSON response
6. Auto-executes the watchlist changes, then the trades (so a newly added ticker can be traded in the same turn)
7. Stores the user message, the assistant message and each action's result in `chat_messages`
8. Returns the assistant message and action results to the frontend (shape in §8). There is no token-by-token streaming: Cerebras inference is fast enough that a loading indicator is sufficient

### Structured Output Schema

The LLM is instructed to respond with JSON matching this schema:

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
- `trades` (required, may be empty): Array of trades to auto-execute. Each trade goes through the same validation as manual trades (sufficient cash for buys, sufficient shares for sells)
- `watchlist_changes` (required, may be empty): Array of watchlist modifications; `action` is `"add"` or `"remove"`

Both arrays are required because strict structured-output modes often reject optional fields.

### Auto-Execution

Trades specified by the LLM execute automatically — no confirmation dialog. This is a deliberate design choice:
- It's a simulated environment with fake money, so the stakes are zero
- It creates an impressive, fluid demo experience
- It demonstrates agentic AI capabilities — the core theme of the course

The LLM writes its message before its actions run, so it cannot report their outcome in the same turn. If an action fails validation (e.g., insufficient cash, or no price yet), the backend records the error in that action's result, the UI shows it, and the LLM sees it in the history on the next turn. One failed action does not stop the others. With Massive, a newly added ticker has no price until the next poll, so a trade in it may fail with `no_price`.

### Failures

- LLM call exceeds 30 seconds, the provider errors, or the response does not match the schema → `502 llm_error`
- No API key → `503 llm_not_configured`
- In both cases no actions run and nothing is stored; the UI shows the error and keeps the user's text so it can be resent

### System Prompt Guidance

The LLM should be prompted as "FinAlly, an AI trading assistant" with instructions to:
- Analyze portfolio composition, risk concentration, and P&L
- Suggest trades with reasoning
- Execute trades when the user asks or agrees
- Add a ticker to the watchlist before trading it if it has no price
- Manage the watchlist proactively
- Be concise and data-driven in responses
- Always respond with valid structured JSON

### LLM Mock Mode

When `LLM_MOCK=true`, the backend returns deterministic mock responses instead of calling OpenRouter. The mock matches the user message case-insensitively, and its output goes through the same execution path as a real response:

| Message contains | Mock response |
|---|---|
| `buy <qty> <TICKER>` or `sell <qty> <TICKER>` | That trade, message `"Mock: placing your order."` |
| `add <TICKER>` or `remove <TICKER>` | That watchlist change, message `"Mock: updating your watchlist."` |
| anything else | No actions, message `"Mock: I am FinAlly, your trading assistant."` |

This enables:
- Fast, free, reproducible E2E tests
- Development without an API key
- CI/CD pipelines

---

## 10. Frontend Design

### Layout

The frontend is a single-page application with a dense, terminal-inspired layout. The specific component architecture and layout system is up to the Frontend Engineer, but the UI should include these elements:

- **Watchlist panel** — grid/table of watched tickers with: ticker symbol, current price (flashing green/red on change), % change since page load, and a sparkline mini-chart (accumulated from SSE since page load)
- **Main chart area** — larger chart for the currently selected ticker, with at minimum price over time. Clicking a ticker in the watchlist selects it here. Like the sparklines, it shows data received since page load.
- **Portfolio heatmap** — treemap visualization where each rectangle is a position, sized by portfolio weight, colored by P&L (green = profit, red = loss)
- **P&L chart** — line chart showing total portfolio value over time, using data from `portfolio_snapshots`
- **Positions table** — tabular view of all positions: ticker, quantity, avg cost, current price, unrealized P&L, % change against average cost
- **Trade bar** — simple input area: ticker field, quantity field, buy button, sell button. Market orders, instant fill. API errors are shown next to it (e.g., add a ticker to the watchlist before trading it).
- **AI chat panel** — docked/collapsible sidebar. Message input, scrolling conversation history, loading indicator while waiting for LLM response. History is loaded from `/api/chat/history` on page load. Trade executions and watchlist changes shown inline as confirmations, and failures with their error message.
- **Header** — portfolio total value (updating live), connection status indicator, cash balance

### Technical Notes

- Use `EventSource` for SSE connection to `/api/stream/prices`
- Charting libraries: **Lightweight Charts** (canvas) for the main chart and the P&L chart; **Recharts** (SVG) for the treemap and sparklines
- Lightweight Charts needs unique, ascending times, so keep one point per second
- Connection dot, from `EventSource.readyState`: green = `OPEN`, yellow = `CONNECTING`, red = `CLOSED`. `EventSource` does not retry once `CLOSED`, so create a new one after a few seconds
- Price flash effect: on receiving a new price, briefly apply a CSS class with background color transition, then remove it
- All API calls go to the same origin (`/api/*`) — no CORS configuration needed
- Tailwind CSS for styling with a custom dark theme

---

## 11. Docker & Deployment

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

FastAPI serves the static frontend files and all API routes on port 8000.

### Docker Volume

The SQLite database persists via a named Docker volume:

```bash
docker run -v finally-data:/app/db -p 127.0.0.1:8000:8000 --env-file .env finally
```

The named volume `finally-data` is mounted at `/app/db`, and the backend writes `finally.db` there. Application code lives outside this path (`/app/app/db/` holds the schema), so an existing volume never hides new code.

The port is published on `127.0.0.1` only: there is no login, so anyone who can reach it could use the chat and spend the OpenRouter key. The start scripts and `docker-compose.yml` do the same. Inside the container, uvicorn listens on `0.0.0.0`.

### Start/Stop Scripts

**`scripts/start_mac.sh`** (macOS/Linux):
- Builds the Docker image if not already built (or if `--build` flag passed)
- Runs the container with the volume mount, port mapping, and `.env` file
- Prints the URL to access the app
- Optionally opens the browser

**`scripts/stop_mac.sh`** (macOS/Linux):
- Stops and removes the running container
- Does NOT remove the volume (data persists)

**`scripts/start_windows.ps1`** / **`scripts/stop_windows.ps1`**: PowerShell equivalents for Windows.

All scripts should be idempotent — safe to run multiple times.

### Optional Cloud Deployment

The container is designed to deploy to AWS App Runner, Render, or any container platform. A public deployment needs access control in front of it, because the app has none. A Terraform configuration for App Runner may be provided in a `deploy/` directory as a stretch goal, but is not part of the core build.

---

## 12. Testing Strategy

### Unit Tests (within `frontend/` and `backend/`)

**Backend (pytest)**:
- Market data: simulator generates valid prices, GBM math is correct, Massive API response parsing works, both implementations conform to the abstract interface
- Portfolio: trade execution logic, P&L calculations, edge cases (selling more than owned, buying with insufficient cash, selling at a loss)
- LLM: structured output parsing handles all valid schemas, graceful handling of malformed responses, trade validation within chat flow
- API routes: correct status codes, response shapes, error handling

**Frontend (React Testing Library or similar)**:
- Component rendering with mock data
- Price flash animation triggers correctly on price changes
- Watchlist CRUD operations
- Portfolio display calculations
- Chat message rendering and loading state

### E2E Tests (in `test/`)

**Infrastructure**: A separate `docker-compose.test.yml` in `test/` that spins up the app container plus a Playwright container. This keeps browser dependencies out of the production image.

**Environment**: Tests run with `LLM_MOCK=true` by default for speed and determinism.

Simulated prices are random, so tests assert on behaviour, not exact prices, values or colors.

**Key Scenarios**:
- Fresh start: default watchlist appears, $10k balance shown, prices are streaming
- Add and remove a ticker from the watchlist
- Buy shares: cash decreases, position appears, portfolio updates
- Sell shares: cash increases, position updates or disappears
- Portfolio visualization: heatmap renders a rectangle per position, P&L chart has data points
- AI chat (mocked): send a message, receive a response, trade execution appears inline
- SSE resilience: disconnect and verify reconnection
