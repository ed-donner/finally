# FinAlly — AI Trading Workstation

## Project Specification

## 1. Vision

FinAlly (Finance Ally) is a visually stunning AI-powered trading workstation that streams live market data, lets users trade a simulated portfolio, and integrates an LLM chat assistant that can analyze positions and execute trades on the user's behalf. It looks and feels like a modern Bloomberg terminal with an AI copilot.

This is the capstone project for an agentic AI coding course. It is built entirely by Coding Agents demonstrating how orchestrated AI agents can produce a production-quality full-stack application. Agents interact through files in `planning/`.

## 2. User Experience

### First Launch

The user runs `docker compose up -d` and opens `http://localhost:8000`. No login, no signup. They immediately see:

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
| Single Docker container | Students run one command (`docker compose up -d`); one service, no multi-service orchestration |
| uv for Python | Fast, modern Python project management; reproducible lockfile; what students should learn |
| Market orders only | Eliminates order book, limit order logic, partial fills — dramatically simpler portfolio math |

---

## 4. Directory Structure

```
finally/
├── frontend/                 # Next.js TypeScript project (static export)
├── backend/                  # FastAPI uv project (Python)
│   └── db/                   # Schema definitions, seed data, migration logic
├── planning/                 # Project-wide documentation for agents
│   ├── PLAN.md               # This document
│   └── ...                   # Additional agent reference docs
├── test/                     # Playwright E2E tests (run from the host)
├── db/                       # Volume mount target (SQLite file lives here at runtime)
│   └── .gitkeep              # Directory exists in repo; finally.db is gitignored
├── Dockerfile                # Multi-stage build (Node → Python)
├── docker-compose.yml        # The one way to start/stop the app
├── .env                      # Environment variables (gitignored, .env.example committed)
└── .gitignore
```

### Key Boundaries

- **`frontend/`** is a self-contained Next.js project. It knows nothing about Python. It talks to the backend via `/api/*` endpoints and `/api/stream/*` SSE endpoints. Internal structure is up to the Frontend Engineer agent.
- **`backend/`** is a self-contained uv project with its own `pyproject.toml`. It owns all server logic including database initialization, schema, seed data, API routes, SSE streaming, market data, and LLM integration. Internal structure is up to the Backend/Market Data agents.
- **`backend/db/`** contains schema SQL definitions and seed logic. The backend initializes the database on startup (see §7) — creating tables and seeding default data if the SQLite file doesn't exist or is empty.
- **`db/`** at the top level is the runtime mount point. The SQLite file (`db/finally.db`) is created here by the backend and persists across container restarts because `docker-compose.yml` bind-mounts `./db` into the container.
- **`planning/`** contains project-wide documentation, including this plan. All agents reference files here as the shared contract.
- **`test/`** contains Playwright E2E tests, run from the host against the app container. Unit tests live within `frontend/` and `backend/` respectively, following each framework's conventions.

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

# Optional: SQLite file location. Default: /app/db/finally.db in Docker;
# ../db/finally.db (the repo-root db/ folder) when run from backend/
DB_PATH=
```

### Behavior

- If `MASSIVE_API_KEY` is set and non-empty → backend uses Massive REST API for market data
- If `MASSIVE_API_KEY` is absent or empty → backend uses the built-in market simulator
- If `LLM_MOCK=true` → backend returns deterministic mock LLM responses (for E2E tests)
- The backend reads `.env` from the project root (loaded into the container via `env_file` in `docker-compose.yml`)

---

## 6. Market Data

### Two Implementations, One Interface

Both the simulator and the Massive client implement the same abstract interface. The backend selects which to use based on the environment variable. All downstream code (SSE streaming, price cache, frontend) is agnostic to the source.

### Simulator (Default)

- Generates prices using geometric Brownian motion (GBM) with configurable drift and volatility per ticker
- Updates at ~500ms intervals
- Correlated moves across tickers (e.g., tech stocks move together)
- Occasional random "events" — sudden 2-5% moves on a ticker for drama
- Starts from realistic seed prices (e.g., AAPL ~$190, GOOGL ~$175, etc.)
- Runs as an in-process background task — no external dependencies

### Massive API (Optional)

- REST API polling (not WebSocket) — simpler, works on all tiers
- Polls for all tracked tickers on a configurable interval
- Free tier (5 calls/min): poll every 15 seconds
- Paid tiers: poll every 2-15 seconds depending on tier
- Parses REST response into the same format as the simulator

### Supported Tickers (real tickers only)

Only real tickers can be added to the watchlist or traded, by the user or by the AI.

- **Simulator mode:** `seed_prices.py` holds a fixed list of ~50–100 well-known US tickers (the 10 defaults plus other large caps and popular names), each with a realistic seed price, volatility/drift and correlation group. Any ticker not on this list is rejected with a 400 error such as `{"detail": "Unknown ticker: APPL"}`.
- **Massive mode:** a ticker is valid if Massive returns snapshot data for it; otherwise the add is rejected with a 400 error. *Known limitation:* checking this means an extra API call on every add, which competes with polling for the free tier's 5 calls/min. Acceptable for now since Massive is optional; revisit if it causes rate-limit errors.
- Tickers are normalized to uppercase before validation.

### Tracked Tickers

The set of tickers that get prices is the **union of the watchlist and open positions**. Removing a ticker from the watchlist hides it there, but it keeps being priced while a position in it exists; it stops being tracked once it is neither watched nor held.

### Shared Price Cache

- A single background task (simulator or Massive poller) writes to an in-memory price cache
- The cache holds, per ticker: the latest price, previous price, timestamp and a **session open** price
- **Session open** is the baseline for the "daily change %" shown in the UI: in simulator mode, the first price seen after the backend starts (the seed price); in Massive mode, the previous day's close from the snapshot when available, otherwise the first price seen
- SSE streams read from this cache and push updates to connected clients
- This architecture supports future multi-user scenarios without changes to the data layer

### SSE Streaming

- Endpoint: `GET /api/stream/prices`
- Long-lived SSE connection; client uses native `EventSource` API
- The server checks the cache every ~500ms and, when anything changed, sends **one event containing a map of every tracked ticker**:

```
data: {"AAPL": {"ticker": "AAPL", "price": 190.5, "previous_price": 190.42, "timestamp": 1764770000.123,
                "change": 0.08, "change_percent": 0.042, "direction": "up",
                "session_open": 190.0, "session_change_percent": 0.2632}, "GOOGL": {...}}
```

- Fields: `timestamp` is Unix seconds; `change` / `change_percent` / `direction` are tick-to-tick (vs. `previous_price`) and drive the price flash; `session_open` / `session_change_percent` drive the "daily change %" column. (`session_open` and `session_change_percent` are new and must be added to `PriceUpdate`.)
- When nothing has changed for 15 seconds (e.g. between Massive free-tier polls), the server sends an SSE comment line `: keepalive` so proxies don't drop the idle connection
- The first message is `retry: 1000`; the client handles reconnection automatically (EventSource has built-in retry)

---

## 7. Database

### SQLite with Initialization on Startup

The backend checks the SQLite database once on startup, in the FastAPI lifespan handler (where the market data task also starts, since it needs the watchlist from the DB). If the file at `DB_PATH` doesn't exist or tables are missing, it creates the schema and seeds default data. This means:

- No separate migration step
- No manual database setup
- Fresh Docker volumes start with a clean, seeded database automatically

### Schema

Every table except `users_profile` has a `user_id` column defaulting to `"default"`; in `users_profile` the user id is the `id` primary key. This keeps the door open for multi-user support without a schema migration. Multi-user is out of scope, so don't thread `user_id` parameters through the code: hardcode `"default"` in the data-access layer.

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
- `quantity` REAL (fractional shares supported; the row is deleted when a position is fully sold)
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

**portfolio_snapshots** — Portfolio value over time (for P&L chart). Recorded every 30 seconds by a background task (the only place snapshots are written), including when the portfolio is 100% cash, so the P&L chart always has data. Rows are kept indefinitely; the history endpoint caps what it returns.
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
| GET | `/api/chat/history` | Recent conversation history, to restore the chat panel on page load |

### System
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Health check (for Docker/deployment) |

### Trade Rules

Apply to manual trades and AI trades alike:

- `quantity` must be > 0; it is rounded to 4 decimal places
- The ticker must have a live price in the cache (i.e. it is tracked: on the watchlist or held). Trading an untracked ticker is rejected — it is not auto-added to the watchlist
- Buys need enough cash; sells need enough shares
- Selling the entire position (remaining quantity within 1e-6 of zero) deletes the position row

### Response Shapes

This is the contract between the frontend and backend. All bodies are JSON; timestamps are ISO 8601 strings except in the SSE stream (Unix seconds, see §6).

**Errors** use FastAPI's default shape, `{"detail": "Insufficient cash"}`: status 400 for business-rule failures (unknown ticker, no live price, insufficient cash or shares, invalid quantity) and 422 for malformed request bodies.

**`GET /api/portfolio`**
```json
{
  "cash_balance": 8095.0,
  "total_value": 10120.5,
  "unrealized_pnl": 25.5,
  "positions": [
    {"ticker": "AAPL", "quantity": 10, "avg_cost": 190.5, "current_price": 193.05,
     "market_value": 1930.5, "unrealized_pnl": 25.5, "unrealized_pnl_percent": 1.3386}
  ]
}
```

**`POST /api/portfolio/trade`** — body `{"ticker": "AAPL", "side": "buy", "quantity": 10}`
```json
{
  "trade": {"ticker": "AAPL", "side": "buy", "quantity": 10, "price": 190.5, "executed_at": "2026-12-03T14:00:00Z"},
  "portfolio": { "...same shape as GET /api/portfolio..." }
}
```

**`GET /api/portfolio/history`** — the most recent 500 snapshots, oldest first
```json
{"snapshots": [{"total_value": 10000.0, "recorded_at": "2026-12-03T14:00:00Z"}]}
```

**`GET /api/watchlist`** — `price` and `session_change_percent` are `null` until the first price arrives
```json
{"tickers": [{"ticker": "AAPL", "price": 190.5, "session_change_percent": 0.2632}]}
```

**`POST /api/watchlist`** — body `{"ticker": "PYPL"}`; returns `{"ticker": "PYPL"}`. Adding a ticker that is already watched is a no-op that also succeeds.

**`DELETE /api/watchlist/{ticker}`** — returns 204; removing a ticker that isn't watched also returns 204.

**`POST /api/chat`** — body `{"message": "Buy 5 NVDA"}`. Returns 200 whenever a reply is produced (including the friendly error reply when the LLM response can't be parsed); failed trades or watchlist changes never change the status code and are reported only inside `actions`. Only a malformed request body returns an error (422).
```json
{
  "message": "Done — bought 5 NVDA at $801.20.",
  "actions": {
    "trades": [
      {"ticker": "NVDA", "side": "buy", "quantity": 5, "status": "executed", "price": 801.2},
      {"ticker": "TSLA", "side": "buy", "quantity": 100, "status": "failed", "error": "Insufficient cash"}
    ],
    "watchlist_changes": [
      {"ticker": "PYPL", "action": "add", "status": "executed"}
    ]
  }
}
```

**`GET /api/chat/history`** — the most recent 50 messages, oldest first. `actions` is `null` for user messages and has the same shape as in `POST /api/chat` for assistant messages
```json
{"messages": [
  {"role": "user", "content": "Buy 5 NVDA", "actions": null, "created_at": "2026-12-03T14:00:00Z"},
  {"role": "assistant", "content": "Done — bought 5 NVDA at $801.20.", "actions": {"trades": [...], "watchlist_changes": []}, "created_at": "2026-12-03T14:00:01Z"}
]}
```

**`GET /api/health`** — `{"status": "ok"}`

---

## 9. LLM Integration

When writing code to make calls to LLMs, use cerebras-inference skill to use LiteLLM via OpenRouter to the `openrouter/openai/gpt-oss-120b` model with Cerebras as the inference provider. Structured Outputs should be used to interpret the results.

There is an OPENROUTER_API_KEY in the .env file in the project root.

### How It Works

When the user sends a chat message, the backend:

1. Loads the user's current portfolio context (cash, positions with P&L, watchlist with live prices, total portfolio value)
2. Loads the last 20 messages of conversation history from the `chat_messages` table
3. Constructs a prompt with a system message, portfolio context, conversation history, and the user's new message
4. Calls the LLM via LiteLLM → OpenRouter, requesting structured output, using the cerebras-inference skill
5. Parses the complete structured JSON response
6. Auto-executes any trades or watchlist changes specified in the response
7. Stores the message and the action results in `chat_messages`
8. Returns the complete JSON response to the frontend (no token-by-token streaming — Cerebras inference is fast enough that a loading indicator is sufficient)

There is exactly one LLM call per user message.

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
- `trades` (optional): Array of trades to auto-execute. Each trade goes through the same validation as manual trades (see Trade Rules in §8)
- `watchlist_changes` (optional): Array of watchlist modifications

The JSON Schema passed to the model is strict: `side` is an enum `"buy" | "sell"`, `action` is an enum `"add" | "remove"`, and `quantity` is a number > 0. If the response can't be parsed or doesn't match the schema, nothing is executed and the user gets a friendly error message (e.g. "Sorry, I couldn't process that — please try again").

### Auto-Execution

Trades specified by the LLM execute automatically — no confirmation dialog. This is a deliberate design choice:
- It's a simulated environment with fake money, so the stakes are zero
- It creates an impressive, fluid demo experience
- It demonstrates agentic AI capabilities — the core theme of the course

Actions execute one at a time, in order: trades first, then watchlist changes. Each succeeds or fails on its own — there is no all-or-nothing transaction. Because the LLM writes its message before anything executes, it never sees failures. Instead, each action's result (`status: "executed"` or `"failed"` with an `error`) goes into the response's `actions` (see §8), and the frontend shows failures inline next to the message.

### System Prompt Guidance

The LLM should be prompted as "FinAlly, an AI trading assistant" with instructions to:
- Analyze portfolio composition, risk concentration, and P&L
- Suggest trades with reasoning
- Execute trades when the user asks or agrees
- Manage the watchlist proactively
- Only use supported tickers (the list from §6 is included in the prompt in simulator mode), and only trade tickers that are tracked
- Be concise and data-driven in responses
- Always respond with valid structured JSON

### LLM Mock Mode

When `LLM_MOCK=true`, the backend returns deterministic mock responses instead of calling OpenRouter. This enables:
- Fast, free, reproducible E2E tests
- Development without an API key
- CI/CD pipelines

Mock responses (matched case-insensitively on the user's message):
- Contains "buy" → message "Buying 1 share of AAPL.", trades `[{"ticker": "AAPL", "side": "buy", "quantity": 1}]`
- Contains "sell" → message "Selling 1 share of AAPL.", trades `[{"ticker": "AAPL", "side": "sell", "quantity": 1}]`
- Anything else → message "This is a mock response from FinAlly.", no actions

Mock responses go through the same execution path as real ones.

---

## 10. Frontend Design

### Layout

The frontend is a single-page application with a dense, terminal-inspired layout. The specific component architecture and layout system is up to the Frontend Engineer, but the UI should include these elements:

- **Watchlist panel** — grid/table of watched tickers with: ticker symbol, current price (flashing green/red on change), daily change % (`session_change_percent`, see §6), and a sparkline mini-chart (accumulated from SSE since page load). A newly added ticker shows "—" for price and change until its first price arrives.
- **Main chart area** — larger chart for the currently selected ticker, with at minimum price over time. Clicking a ticker in the watchlist selects it here.
- **Portfolio heatmap** — treemap visualization where each rectangle is a position, sized by portfolio weight, colored by unrealized P&L %: clamped to ±5%, interpolated red (−5%) → gray (0%) → green (+5%)
- **P&L chart** — line chart showing total portfolio value over time, using data from `portfolio_snapshots`
- **Positions table** — tabular view of all positions: ticker, quantity, avg cost, current price, unrealized P&L, % change
- **Trade bar** — simple input area: ticker field, quantity field, buy button, sell button. Market orders, instant fill.
- **AI chat panel** — docked/collapsible sidebar. Message input, scrolling conversation history (restored from `GET /api/chat/history` on page load), loading indicator while waiting for LLM response. Trade executions and watchlist changes shown inline as confirmations.
- **Header** — portfolio total value (updating live), connection status indicator, cash balance

### Technical Notes

- Use `EventSource` for SSE connection to `/api/stream/prices`
- Charting: TradingView Lightweight Charts (canvas) for the main price chart and the P&L chart; Recharts `Treemap` for the portfolio heatmap. Sparklines can be a simple inline SVG.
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

### Start/Stop with Docker Compose

`docker-compose.yml` is the single way to run the app; there are no separate start/stop scripts. It defines one service that:

- Builds the image from the root `Dockerfile`
- Maps port `8000:8000`
- Loads `.env` from the project root via `env_file`
- Passes `LLM_MOCK` through from the shell (`LLM_MOCK: ${LLM_MOCK:-false}`), so tests can run `LLM_MOCK=true docker compose up -d`
- Mounts `./db` to `/app/db`, where the backend writes `finally.db`, so data persists across restarts

```bash
docker compose up -d --build   # start (builds if needed; safe to re-run)
docker compose down            # stop (the db/ folder and its data are kept)
```

### Optional Cloud Deployment

The container is designed to deploy to AWS App Runner, Render, or any container platform. A Terraform configuration for App Runner may be provided in a `deploy/` directory as a stretch goal, but is not part of the core build.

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
- Connection status indicator: state transitions between connected, reconnecting and disconnected as `EventSource` events fire

### E2E Tests (in `test/`)

**Infrastructure**: `test/` is a small Playwright project run from the host against the app container started with `docker compose`. There is no separate test compose file or Playwright container, and browser dependencies stay out of the production image.

**Environment**: Tests run with `LLM_MOCK=true` for speed and determinism:

```bash
LLM_MOCK=true docker compose up -d --build
cd test && npx playwright test
```

**Key Scenarios**:
- Fresh start: default watchlist appears, $10k balance shown, prices are streaming
- Add and remove a ticker from the watchlist
- Buy shares: cash decreases, position appears, portfolio updates
- Sell shares: cash increases, position updates or disappears
- Portfolio visualization: heatmap renders with colors matching the P&L scale in §10, P&L chart has data points
- AI chat (mocked): send a message, receive a response, trade execution appears inline

SSE reconnection is not E2E-tested: it relies on the browser's built-in `EventSource` retry, and the connection status indicator is covered by a frontend unit test.
