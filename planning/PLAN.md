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
- **Buy and sell shares** — market orders only, instant fill at current price, no fees, no confirmation dialog
- **Monitor their portfolio** — a heatmap (treemap) showing positions sized by weight and colored by P&L, plus a P&L chart tracking total portfolio value over time
- **View a positions table** — ticker, quantity, average cost, current price, unrealized P&L, % change
- **Chat with the AI assistant** — ask about their portfolio, get analysis, and have the AI execute trades and manage the watchlist through natural language
- **Manage the watchlist** — add/remove tickers manually or via the AI chat

### Visual Design

- **Dark theme**: backgrounds around `#0d1117` or `#1a1a2e`, muted gray borders, no pure black
- **Price flash animations**: brief green/red background highlight on price change, fading over ~500ms via CSS transitions
- **Connection status indicator**: a small colored dot (green = connected, yellow = reconnecting, red = disconnected) visible in the header
- **Professional, data-dense layout**: inspired by Bloomberg/trading terminals — every pixel earns its place
- **Desktop-first**: optimized for wide screens; tablet layout is deferred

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
│  Background task: market data simulator         │
└─────────────────────────────────────────────────┘
```

- **Frontend**: Next.js with TypeScript, built as a static export (`output: 'export'`), served by FastAPI as static files
- **Backend**: FastAPI (Python), managed as a `uv` project
- **Database**: SQLite, single file at the path given by `DB_PATH`, on a named Docker volume for persistence
- **Real-time data**: Server-Sent Events (SSE) — simpler than WebSockets, one-way server→client push, works everywhere
- **AI integration**: LiteLLM → OpenRouter (Cerebras for fast inference), with structured outputs for trade execution
- **Market data**: built-in simulator only; no real market data

### Why These Choices

| Decision | Rationale |
|---|---|
| SSE over WebSockets | One-way push is all we need; simpler, no bidirectional complexity, universal browser support |
| Static Next.js export | Single origin, no CORS issues, one port, one container, simple deployment |
| SQLite over Postgres | No auth = no multi-user = no need for a database server; self-contained, zero config |
| Single Docker container | Students run one command; no docker-compose except for E2E tests |
| uv for Python | Fast, modern Python project management; reproducible lockfile; what students should learn |
| Market orders only | Eliminates order book, limit order logic, partial fills — dramatically simpler portfolio math |

---

## 4. Directory Structure

```
finally/
├── frontend/                 # Next.js TypeScript project (static export)
├── backend/                  # FastAPI uv project (Python)
│   └── app/
│       ├── market/           # Market data (complete)
│       └── db/               # Schema definitions and seed data
├── planning/                 # Project-wide documentation for agents
│   ├── PLAN.md               # This document
│   └── ...                   # Additional agent reference docs
├── scripts/
│   ├── start_mac.sh          # Launch Docker container (macOS/Linux)
│   └── stop_mac.sh           # Stop Docker container (macOS/Linux)
├── test/                     # Playwright E2E tests + docker-compose.test.yml
├── Dockerfile                # Multi-stage build (Node → Python)
├── .env                      # Environment variables (gitignored, .env.example committed)
└── .gitignore
```

### Key Boundaries

- **`frontend/`** is a self-contained Next.js project. It knows nothing about Python. It talks to the backend via `/api/*` endpoints and `/api/stream/*` SSE endpoints. Internal structure is up to the Frontend Engineer agent.
- **`backend/`** is a self-contained uv project with its own `pyproject.toml`. It owns all server logic including database initialization, schema, seed data, API routes, SSE streaming, market data, and LLM integration. Internal structure is up to the Backend/Market Data agents.
- **`backend/app/db/`** contains schema SQL definitions and seed logic. It must not be `backend/db/`, which could be hidden by the volume mounted at `/app/db` in the container.
- **`planning/`** contains project-wide documentation, including this plan. All agents reference files here as the shared contract.
- **`test/`** contains Playwright E2E tests and supporting infrastructure (e.g., `docker-compose.test.yml`). Unit tests live within `frontend/` and `backend/` respectively, following each framework's conventions.
- **`scripts/`** contains start/stop scripts that wrap Docker commands.

---

## 5. Environment Variables

```bash
# Required: OpenRouter API key for LLM chat functionality
OPENROUTER_API_KEY=your-openrouter-api-key-here

# Optional: Set to "true" for deterministic mock LLM responses (testing)
LLM_MOCK=false
```

### Behavior

- Do not set `MASSIVE_API_KEY`: real market data is out of scope and that client does not currently work (see section 6)
- `DB_PATH` is the SQLite file location. It defaults to `finally.db` in the backend's working directory, and the Dockerfile sets it to `/app/db/finally.db`. Keep it out of `.env`, which would override the Docker value and write data outside the volume
- If `LLM_MOCK=true` → backend returns deterministic mock LLM responses (for E2E tests)
- The backend reads `.env` from the project root (mounted into the container or read via docker `--env-file`)

---

## 6. Market Data

The simulator is complete (see `MARKET_DATA_SUMMARY.md`). The only source used is the simulator.

**Out of scope:** `backend/app/market/` also contains a client for the Massive API. It is unused and does not currently produce prices. Do not build on it.

### Simulator

- Generates prices using geometric Brownian motion (GBM) with configurable drift and volatility per ticker
- Updates at ~500ms intervals
- Correlated moves across tickers (e.g., tech stocks move together)
- Occasional random "events" — sudden 2-5% moves on a ticker for drama
- Starts from realistic seed prices (e.g., AAPL ~$190, GOOGL ~$175, etc.); other tickers start at a random price between $50 and $300
- Runs as an in-process background task — no external dependencies

**Restarts:** prices return to their starting values when the backend restarts, but positions are saved, so P&L can jump. This is accepted for a demo; do not persist prices.

### Tracked Tickers

- The simulator tracks the **watchlist plus all open positions**, both at startup and while running
- Removing a held ticker from the watchlist hides it there, but its price keeps updating so it can still be valued and sold
- Call `remove_ticker()` only when a ticker is neither watched nor held. Check this after a watchlist removal and after a sell that closes a position

### Shared Price Cache

- The simulator writes to an in-memory price cache, which is the single source of prices for SSE, valuation and trades
- The cache holds the latest price, previous price, and timestamp for each ticker
- The cache and background tasks live in the process, so uvicorn must run a single worker

### Daily Change

`change_percent` in the existing code is the change since the previous tick, not a daily change. **To build:** add `reference_price` (the ticker's first price since the backend started tracking it) and `day_change_percent` (change from `reference_price`) to `PriceUpdate` and its `to_dict()`. The UI shows `day_change_percent` as "daily change %".

### SSE Streaming

- Endpoint: `GET /api/stream/prices`
- Long-lived SSE connection; client uses native `EventSource` API
- Server pushes updates at a regular cadence (~500ms)
- Each event contains **all tracked tickers**, keyed by symbol (example in section 8)
- The stream can include held tickers that are not watched, so the watchlist panel takes its members from `/api/watchlist`
- Client handles reconnection automatically (EventSource has built-in retry)

---

## 7. Database

### SQLite, Initialized at Startup

The backend checks for the SQLite database on startup, before the simulator starts. If the file doesn't exist or tables are missing, it creates the schema and seeds default data. This means:

- No separate migration step
- No manual database setup
- Fresh Docker volumes start with a clean, seeded database automatically

### Schema

All tables include a `user_id` column defaulting to `"default"`. This is hardcoded for now (single-user) but enables future multi-user support without schema migration.

**users_profile** — User state (cash balance)
- `id` TEXT PRIMARY KEY (default: `"default"`)
- `cash_balance` REAL (default: `10000.0`)
- `created_at` TEXT (ISO timestamp)

**watchlist** — Tickers the user is watching
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `added_at` TEXT (ISO timestamp)
- PRIMARY KEY `(user_id, ticker)`

**positions** — Current holdings (one row per ticker per user)
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `quantity` REAL (fractional shares supported)
- `avg_cost` REAL
- `updated_at` TEXT (ISO timestamp)
- PRIMARY KEY `(user_id, ticker)`

**trades** — Trade history (append-only log)
- `id` INTEGER PRIMARY KEY AUTOINCREMENT
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `side` TEXT (`"buy"` or `"sell"`)
- `quantity` REAL (fractional shares supported)
- `price` REAL
- `executed_at` TEXT (ISO timestamp)

**portfolio_snapshots** — Portfolio value over time (for P&L chart). Recorded at startup, every 30 seconds by a background task, and immediately after each trade execution.
- `id` INTEGER PRIMARY KEY AUTOINCREMENT
- `user_id` TEXT (default: `"default"`)
- `total_value` REAL
- `recorded_at` TEXT (ISO timestamp)

**chat_messages** — Conversation history with LLM
- `id` INTEGER PRIMARY KEY AUTOINCREMENT
- `user_id` TEXT (default: `"default"`)
- `role` TEXT (`"user"` or `"assistant"`)
- `content` TEXT
- `actions` TEXT (JSON — the `actions` array from section 8, including failures; null for user messages)
- `created_at` TEXT (ISO timestamp)

### Default Seed Data

- One user profile: `id="default"`, `cash_balance=10000.0`
- Ten watchlist entries: AAPL, GOOGL, MSFT, AMZN, TSLA, NVDA, META, JPM, V, NFLX

---

## 8. API Endpoints

This section is the contract between frontend and backend.

| Method | Path | Success | Description |
|--------|------|---------|-------------|
| GET | `/api/stream/prices` | 200 | SSE stream of live price updates |
| GET | `/api/portfolio` | 200 | Cash, positions, total value, unrealized P&L |
| POST | `/api/portfolio/trade` | 200 | Execute a trade |
| GET | `/api/portfolio/history` | 200 | Value snapshots from the last 24 hours, oldest first |
| GET | `/api/watchlist` | 200 | Watched tickers with latest prices |
| POST | `/api/watchlist` | 200 | Add a ticker; no change if already watched |
| DELETE | `/api/watchlist/{ticker}` | 204 | Remove a ticker; no change if not watched |
| GET | `/api/chat` | 200 | Last 50 messages, oldest first (restores the chat after a reload) |
| POST | `/api/chat` | 200 | Send a message, receive the reply and action results |
| GET | `/api/health` | 200 | Health check: `{"status": "ok"}` |

### Conventions

- **Errors:** `{"detail": "Human-readable message"}` with `400` for business-rule failures (e.g., insufficient cash). Malformed input returns FastAPI's standard `422`
- **Timestamps:** ISO 8601 UTC strings in REST responses; Unix seconds in SSE events
- **Percentages:** `1.5` means 1.5%
- **Tickers:** the API trims and uppercases them, then requires 1-5 letters with an optional class suffix (e.g., `BRK.B`); otherwise `400`

### Trade Rules

- `quantity` must be greater than 0; fractional shares are allowed
- The ticker must be tracked (watched or held); otherwise `400`
- Buys update `avg_cost` as a weighted average; sells leave it unchanged
- Delete a position when its remaining quantity is below `1e-6`
- Update cash, position and trade log in one database transaction
- Realized P&L is not shown

### Payloads

`GET /api/stream/prices` — one event:
```json
{"AAPL": {"ticker": "AAPL", "price": 191.0, "previous_price": 190.95, "timestamp": 1767225600.5,
          "change": 0.05, "change_percent": 0.0262, "direction": "up",
          "reference_price": 190.0, "day_change_percent": 0.5263}}
```

`GET /api/portfolio`:
```json
{"cash_balance": 8100.0, "total_value": 10010.0, "unrealized_pnl": 10.0,
 "positions": [{"ticker": "AAPL", "quantity": 10, "avg_cost": 190.0, "current_price": 191.0,
                "market_value": 1910.0, "unrealized_pnl": 10.0, "unrealized_pnl_percent": 0.5263}]}
```

`POST /api/portfolio/trade` — request, then response:
```json
{"ticker": "AAPL", "side": "buy", "quantity": 10}
```
```json
{"ticker": "AAPL", "side": "buy", "quantity": 10, "price": 190.0, "executed_at": "2026-01-01T00:00:00Z"}
```

`GET /api/portfolio/history`:
```json
[{"recorded_at": "2026-01-01T00:00:00Z", "total_value": 10000.0}]
```

`GET /api/watchlist` returns an array of these; `POST /api/watchlist` takes `{"ticker": "AAPL"}` and returns one:
```json
{"ticker": "AAPL", "price": 191.0, "day_change_percent": 0.5263}
```

`POST /api/chat` — request, then response:
```json
{"message": "Add PYPL and buy 500 AAPL"}
```
```json
{"message": "Adding PYPL and placing the order.",
 "actions": [
   {"type": "watchlist", "ticker": "PYPL", "action": "add", "status": "ok", "error": null},
   {"type": "trade", "ticker": "AAPL", "side": "buy", "quantity": 500, "price": null,
    "status": "failed", "error": "Insufficient cash"}
 ]}
```

`GET /api/chat` (`actions` is null for user messages):
```json
[{"role": "user", "content": "Hello", "actions": null, "created_at": "2026-01-01T00:00:00Z"}]
```

---

## 9. LLM Integration

When writing code to make calls to LLMs, use cerebras-inference skill to use LiteLLM via OpenRouter to the `openrouter/openai/gpt-oss-120b` model with Cerebras as the inference provider. Structured Outputs should be used to interpret the results.

There is an OPENROUTER_API_KEY in the .env file in the project root.

### How It Works

When the user sends a chat message, the backend:

1. Loads the user's current portfolio context (cash, positions with P&L, watchlist with live prices, total portfolio value)
2. Loads the last 20 messages from the `chat_messages` table, including action results
3. Constructs a prompt with a system message, portfolio context, conversation history, and the user's new message
4. Calls the LLM via LiteLLM → OpenRouter, requesting structured output, using the cerebras-inference skill
5. Parses the complete structured JSON response
6. Auto-executes the watchlist changes first, then the trades, so "add PYPL and buy 5" works
7. Stores the message and all action results in `chat_messages`
8. Returns the complete JSON response to the frontend (no token-by-token streaming — Cerebras inference is fast enough that a loading indicator is sufficient)

Use LiteLLM's async `acompletion()` with a 30-second timeout, so price streaming does not freeze during a call. If the call fails or returns invalid JSON, return `502` with a `detail` message, which the chat panel shows as an error.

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
- `trades` (optional): Array of trades to auto-execute. Each trade goes through the same validation as manual trades (sufficient cash for buys, sufficient shares for sells)
- `watchlist_changes` (optional): Array of watchlist modifications

### Auto-Execution

Trades specified by the LLM execute automatically — no confirmation dialog. This is a deliberate design choice:
- It's a simulated environment with fake money, so the stakes are zero
- It creates an impressive, fluid demo experience
- It demonstrates agentic AI capabilities — the core theme of the course

**Failed actions:** the LLM writes its message before the trades run, so the message cannot report a failure. There is no second LLM call. Each action returns a `status` and `error`, and the chat panel shows failures clearly under the message. The results are in the history sent with the next message, so the LLM knows about them from then on.

### System Prompt Guidance

The LLM should be prompted as "FinAlly, an AI trading assistant" with instructions to:
- Analyze portfolio composition, risk concentration, and P&L
- Suggest trades with reasoning
- Execute trades only when the user explicitly asks or agrees
- Manage the watchlist proactively
- Describe trades as being placed, not as completed
- Be concise and data-driven in responses
- Always respond with valid structured JSON

### LLM Mock Mode

When `LLM_MOCK=true`, the backend returns deterministic mock responses instead of calling OpenRouter:

- Message contains "buy" (any case) → message `Mock: buying 1 AAPL.` with one trade: buy 1 AAPL
- Anything else → message `Mock response.` with no actions

Mock actions run through the normal execution path. This enables:
- Fast, free, reproducible E2E tests
- Development without an API key
- CI/CD pipelines

---

## 10. Frontend Design

### Layout

The frontend is a single-page application with a dense, terminal-inspired layout. The specific component architecture and layout system is up to the Frontend Engineer, but the UI should include these elements:

- **Watchlist panel** — grid/table of watched tickers with: ticker symbol, current price (flashing green/red on change), daily change % (`day_change_percent`), and a sparkline mini-chart (accumulated from SSE since page load)
- **Main chart area** — larger chart for the currently selected ticker, showing price since page load (there is no price history endpoint; it shares one in-memory buffer with the sparklines). Clicking a ticker in the watchlist selects it here.
- **Portfolio heatmap** — treemap visualization where each rectangle is a position, sized by portfolio weight, colored by P&L (green = profit, red = loss)
- **P&L chart** — line chart showing total portfolio value over time, using data from `portfolio_snapshots`
- **Positions table** — tabular view of all positions: ticker, quantity, avg cost, current price, unrealized P&L, % change
- **Trade bar** — simple input area: ticker field, quantity field, buy button, sell button. Market orders, instant fill.
- **AI chat panel** — docked/collapsible sidebar. Message input, scrolling conversation history, loading indicator while waiting for LLM response. Trade executions and watchlist changes shown inline as confirmations, and failed actions as clear errors under the message. Loads past messages from `GET /api/chat`.
- **Header** — portfolio total value (updating live), connection status indicator, cash balance

### Technical Notes

- Use `EventSource` for SSE connection to `/api/stream/prices`
- Recharts for the main chart, P&L chart and treemap; small hand-written SVGs for sparklines
- Recompute total value and P&L from SSE prices in the browser; refetch `/api/portfolio` after each manual trade and each chat reply with actions
- Price flash effect: on receiving a new price, briefly apply a CSS class with background color transition, then remove it
- All API calls go to the same origin (`/api/*`) — no CORS configuration needed. For local development, `next.config` proxies `/api/*` to `http://localhost:8000` in dev only, with `compress: false` so SSE is not buffered; `output: 'export'` applies to production builds only
- Tailwind CSS for styling with a custom dark theme

---

## 11. Docker & Deployment

### Multi-Stage Dockerfile

```
Stage 1: Node 24 slim
  - Copy frontend/
  - npm ci && npm run build (produces static export)

Stage 2: Python 3.12 slim
  - Install uv
  - Copy backend/
  - uv sync (install Python dependencies from lockfile)
  - Copy frontend build output into a static/ directory
  - Set DB_PATH=/app/db/finally.db
  - Expose port 8000
  - CMD: uvicorn serving FastAPI app (single worker)
```

FastAPI serves the static frontend files and all API routes on port 8000.

### Docker Volume

The SQLite database persists via a named Docker volume:

```bash
docker run -v finally-data:/app/db -p 127.0.0.1:8000:8000 --env-file .env finally
```

The named volume `finally-data` is mounted at `/app/db`, where the backend writes `finally.db`. The port is bound to `127.0.0.1` because the app has no login; otherwise anyone on the network could use it and spend OpenRouter credit.

### Start/Stop Scripts

**`scripts/start_mac.sh`** (macOS/Linux):
- Builds the Docker image if not already built (or if `--build` flag passed)
- Runs the container with the volume mount, port mapping, and `.env` file
- Prints the URL to access the app
- Optionally opens the browser

**`scripts/stop_mac.sh`** (macOS/Linux):
- Stops and removes the running container
- Does NOT remove the volume (data persists)

All scripts should be idempotent — safe to run multiple times.

### Deferred

Not part of the core build: Windows scripts, tablet layout, and cloud deployment (which would need authentication first).

---

## 12. Testing Strategy

### Unit Tests (within `frontend/` and `backend/`)

**Backend (pytest)**:
- Market data: existing tests stay green; add tests for `reference_price` and `day_change_percent`
- Tracked tickers: a held ticker keeps its price after being unwatched, and is dropped once sold
- Portfolio: trade execution logic, P&L calculations, edge cases (selling more than owned, buying with insufficient cash, selling at a loss)
- LLM: structured output parsing handles all valid schemas, malformed responses return `502`, watchlist changes run before trades, failed trades are returned with an error
- API routes: correct status codes, response shapes, error handling

**Frontend (React Testing Library or similar)**:
- Component rendering with mock data
- Price flash animation triggers correctly on price changes
- Watchlist CRUD operations
- Portfolio display calculations
- Chat message rendering, loading state and failed actions

### E2E Tests (in `test/`)

**Infrastructure**: A separate `docker-compose.test.yml` in `test/` that spins up the app container plus a Playwright container. This keeps browser dependencies out of the production image.

**Environment**: Tests run with `LLM_MOCK=true` by default for speed and determinism.

Each run starts with a fresh database. The simulator is random, so assert on relationships (cash went down), not exact prices.

**Key Scenarios**:
- Fresh start: default watchlist appears, $10k balance shown, prices are streaming
- Add and remove a ticker from the watchlist
- Buy then sell: cash falls and a position appears, then cash rises and the position disappears
- AI chat (mocked): send a message, receive a response, trade execution appears inline

Add later: heatmap and P&L chart rendering, SSE reconnection.
