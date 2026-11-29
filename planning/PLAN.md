# FinAlly — AI Trading Workstation

## Project Specification

## 1. Vision

FinAlly (Finance Ally) is a visually stunning AI-powered trading workstation that streams live market data, lets users trade a simulated portfolio, and integrates an LLM chat assistant that can analyze positions and execute trades on the user's behalf. It looks and feels like a modern Bloomberg terminal with an AI copilot.

This is the capstone project for an agentic AI coding course. It is built entirely by Coding Agents demonstrating how orchestrated AI agents can produce a production-quality full-stack application. Agents interact through files in `planning/`.

## 2. User Experience

### First Launch

The user runs a single start script (which wraps `docker run`). A browser opens to `http://localhost:8000`. No login, no signup. They immediately see:

- A watchlist of 10 default tickers with live-updating prices in a grid
- $10,000 in virtual cash
- A dark, data-rich trading terminal aesthetic
- An AI chat panel ready to assist

### What the User Can Do

- **Watch prices stream** — prices flash green (uptick) or red (downtick) with subtle CSS animations that fade
- **View sparkline mini-charts** — price action beside each ticker in the watchlist, accumulated on the frontend from the SSE stream since page load (sparklines fill in progressively and reset on page refresh)
- **Click a ticker** to see a larger detailed chart in the main chart area (also accumulated client-side since page load)
- **Buy and sell shares** — market orders only, instant fill at current price, no fees, no confirmation dialog
- **Monitor their portfolio** — a heatmap (treemap) showing positions sized by weight and colored by P&L, plus a P&L chart tracking total portfolio value over time
- **View a positions table** — ticker, quantity, average cost, current price, unrealized P&L, % change
- **Chat with the AI assistant** — ask about their portfolio, get analysis, and have the AI execute trades and manage the watchlist through natural language
- **Manage the watchlist** — add/remove tickers manually or via the AI chat

**Out of scope:** realized P&L (it can be derived from `trades` later), limit orders, fees, multiple users, server-side price history.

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
│  SQLite database (named volume at /app/db)      │
│  Background tasks: market data source,          │
│                    portfolio snapshots (30s)    │
└─────────────────────────────────────────────────┘
```

- **Frontend**: Next.js with TypeScript, built as a static export (`output: 'export'`), served by FastAPI as static files
- **Backend**: FastAPI (Python), managed as a `uv` project
- **Database**: SQLite, single file at the path given by `DB_PATH`, persisted in a Docker named volume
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

### Startup Sequence (FastAPI lifespan)

All initialization happens once, in the FastAPI lifespan startup hook — never lazily on first request (avoids init races):

1. Open the SQLite database at `DB_PATH`; create tables and seed default data if missing (including an initial portfolio snapshot)
2. Compute the **tracked ticker set** = watchlist ∪ tickers with open positions
3. Create the `PriceCache` and market data source; `await source.start(tracked_tickers)`
4. Start the 30-second portfolio snapshot background task
5. On shutdown: cancel the snapshot task, `await source.stop()`

---

## 4. Directory Structure

```
finally/
├── frontend/                 # Next.js TypeScript project (static export)
├── backend/                  # FastAPI uv project (Python)
│   └── app/
│       ├── market/           # Market data subsystem (complete)
│       └── db/               # Schema SQL, seed data, init logic
├── planning/                 # Project-wide documentation for agents
│   ├── PLAN.md               # This document
│   └── ...                   # Additional agent reference docs
├── scripts/
│   ├── start_mac.sh          # Launch Docker container (macOS/Linux)
│   ├── stop_mac.sh           # Stop Docker container (macOS/Linux)
│   ├── start_windows.ps1     # Launch Docker container (Windows PowerShell)
│   └── stop_windows.ps1      # Stop Docker container (Windows PowerShell)
├── test/                     # Playwright E2E tests + docker-compose.test.yml
├── db/                       # Local-dev database location (finally.db gitignored)
│   └── .gitkeep
├── Dockerfile                # Multi-stage build (Node → Python)
├── .env                      # Environment variables (gitignored, .env.example committed)
└── .gitignore
```

There is no root `docker-compose.yml`; the start/stop scripts are the one way to run the app. Compose is used only in `test/`.

### Key Boundaries

- **`frontend/`** is a self-contained Next.js project. It knows nothing about Python. It talks to the backend via `/api/*` endpoints and `/api/stream/*` SSE endpoints, using the contracts in §8. Internal structure is up to the Frontend Engineer agent.
- **`backend/`** is a self-contained uv project with its own `pyproject.toml`. It owns all server logic including database initialization, schema, seed data, API routes, SSE streaming, market data, and LLM integration. Internal structure is up to the Backend/Market Data agents.
- **`backend/app/db/`** contains schema SQL definitions, seed logic, and the init routine called from the lifespan hook.
- **`db/`** at the top level is where `uv run` writes `finally.db` during local development. In Docker the database lives in a named volume instead (§11).
- **`planning/`** contains project-wide documentation, including this plan. All agents reference files here as the shared contract.
- **`test/`** contains Playwright E2E tests and supporting infrastructure (e.g., `docker-compose.test.yml`). Unit tests live within `frontend/` and `backend/` respectively, following each framework's conventions.
- **`scripts/`** contains start/stop scripts that wrap Docker commands.

---

## 5. Environment Variables

```bash
# Required for real AI chat. Without it (and without LLM_MOCK=true) the app
# still runs; /api/chat replies "The AI assistant is not configured."
OPENROUTER_API_KEY=your-openrouter-api-key-here

# Optional: Massive (Polygon.io) API key for real market data
# If not set, the built-in market simulator is used (recommended for most users)
MASSIVE_API_KEY=

# Optional: Set to "true" for deterministic mock LLM responses (testing)
LLM_MOCK=false

# Optional: SQLite file location. Default: <project root>/db/finally.db
# The Docker image sets DB_PATH=/app/db/finally.db
DB_PATH=
```

### Behavior

- If `MASSIVE_API_KEY` is set and non-empty → backend uses Massive REST API for market data
- If `MASSIVE_API_KEY` is absent or empty → backend uses the built-in market simulator
- If `LLM_MOCK=true` → backend returns deterministic mock LLM responses (§9)
- If `OPENROUTER_API_KEY` is missing and `LLM_MOCK` is not `true` → `/api/chat` returns HTTP 200 with the message "The AI assistant is not configured. Set OPENROUTER_API_KEY to enable chat." and no actions. Nothing else in the app is affected.

### Loading

- **Docker**: variables come from `docker run --env-file .env`. `.env` is never copied into the image (add it to `.dockerignore`).
- **Local dev**: the backend calls `python-dotenv`'s `load_dotenv()` on the project-root `.env`; a missing file is harmless. Real environment variables take precedence.

---

## 6. Market Data

**Status: implemented** in `backend/app/market/` — see `planning/MARKET_DATA_SUMMARY.md`. One small addition is required (`session_open`, below).

### Two Implementations, One Interface

Both the simulator and the Massive client implement the same abstract interface. The backend selects which to use based on the environment variable. All downstream code (SSE streaming, price cache, frontend) is agnostic to the source.

### Simulator (Default)

- Generates prices using geometric Brownian motion (GBM) with configurable drift and volatility per ticker
- Updates at ~500ms intervals
- Correlated moves across tickers (e.g., tech stocks move together)
- Occasional random "events" — sudden 2-5% moves on a ticker for drama
- Starts from realistic seed prices (e.g., AAPL ~$190, GOOGL ~$175, etc.)
- Unknown tickers get a random seed price in $50–$300 with default volatility
- Runs as an in-process background task — no external dependencies

### Massive API (Optional)

- REST API polling (not WebSocket) — simpler, works on all tiers
- Polls for the union of all tracked tickers on a configurable interval
- Free tier (5 calls/min): poll every 15 seconds
- Paid tiers: poll every 2-15 seconds depending on tier
- Parses REST response into the same format as the simulator
- A symbol Massive returns no data for simply never gets a cache entry; the UI shows it with a "—" price

### Tracked Tickers

The set of tickers the source tracks is **watchlist ∪ open positions**. This keeps held positions priced even after they leave the watchlist.

- Adding a ticker to the watchlist → `source.add_ticker(t)` if not already tracked
- Removing a ticker from the watchlist → `source.remove_ticker(t)` **only if** there is no open position in it
- A sell that closes a position → `source.remove_ticker(t)` **only if** it is not on the watchlist
- Buys are only possible for tickers that already have a cached price (§8), so a buy never needs to start tracking

### Shared Price Cache

- A single background task (simulator or Massive poller) writes to an in-memory price cache
- The cache holds the latest price, previous price, timestamp, and **session-open price** for each ticker
- All price reads — SSE, trade fills, portfolio valuation, watchlist responses, chat context — go through `PriceCache`. No other price lookups anywhere.
- This architecture supports future multi-user scenarios without changes to the data layer

**Required change — `session_open`:** `PriceCache` records the first price it receives for a ticker as `session_open` (the seed price for the simulator, the first polled price for Massive), cleared when the ticker is removed from the cache. `PriceUpdate.to_dict()` includes it. "Daily change %" everywhere in the UI means `(price − session_open) / session_open × 100`. The existing `change` / `change_percent` fields remain tick-to-tick values.

### SSE Streaming

- Endpoint: `GET /api/stream/prices`
- Long-lived SSE connection; client uses native `EventSource` API
- Server sends a `retry: 1000` directive, then pushes an event whenever the cache version changes (checked every ~500ms)
- Each event contains **all tracked tickers** (watchlist ∪ positions). Newly added tickers appear automatically once they have a price. The frontend uses every price for portfolio valuation but shows only watchlist tickers in the watchlist panel.
- Client handles reconnection automatically (EventSource has built-in retry)

Event payload (one JSON object keyed by ticker):

```
data: {"AAPL": {"ticker": "AAPL", "price": 190.52, "previous_price": 190.41,
                "session_open": 190.00, "timestamp": 1764230400.123,
                "change": 0.11, "change_percent": 0.0578, "direction": "up"}, ...}
```

`direction` is `"up"`, `"down"`, or `"flat"`; `timestamp` is Unix seconds.

---

## 7. Database

### SQLite, Initialized at Startup

The database file lives at `DB_PATH`. During lifespan startup (§3) the backend creates any missing tables and, if the `users_profile` table is empty, seeds default data. This means:

- No separate migration step
- No manual database setup
- Fresh Docker volumes start with a clean, seeded database automatically

### Schema

All tables except `users_profile` include a `user_id` column defaulting to `"default"` (`users_profile.id` *is* the user id). This is hardcoded for now (single-user) but enables future multi-user support without schema migration.

Timestamps are ISO 8601 UTC strings (e.g. `2026-11-27T14:03:12.511Z`).

**users_profile** — User state (cash balance)
- `id` TEXT PRIMARY KEY (default: `"default"`)
- `cash_balance` REAL (default: `10000.0`)
- `created_at` TEXT

**watchlist** — Tickers the user is watching
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `added_at` TEXT
- PRIMARY KEY `(user_id, ticker)`

**positions** — Current holdings (one row per ticker per user)
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `quantity` REAL (fractional shares supported)
- `avg_cost` REAL
- `updated_at` TEXT
- PRIMARY KEY `(user_id, ticker)`

**trades** — Trade history (append-only log)
- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `ticker` TEXT
- `side` TEXT (`"buy"` or `"sell"`)
- `quantity` REAL
- `price` REAL
- `executed_at` TEXT

**portfolio_snapshots** — Portfolio value over time (for P&L chart). Recorded at seed time, every 30 seconds by a background task, and immediately after each trade.
- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `total_value` REAL
- `recorded_at` TEXT

**chat_messages** — Conversation history with LLM
- `id` TEXT PRIMARY KEY (UUID)
- `user_id` TEXT (default: `"default"`)
- `role` TEXT (`"user"` or `"assistant"`)
- `content` TEXT
- `actions` TEXT (JSON array of action results — see `/api/chat` in §8; null for user messages)
- `created_at` TEXT

Composite primary keys on `watchlist` and `positions` make upserts simple (`INSERT … ON CONFLICT(user_id, ticker) DO UPDATE`). UUIDs are used only for the append-only tables.

### Default Seed Data

- One user profile: `id="default"`, `cash_balance=10000.0`
- Ten watchlist entries: AAPL, GOOGL, MSFT, AMZN, TSLA, NVDA, META, JPM, V, NFLX
- One portfolio snapshot: `total_value=10000.0` (so the P&L chart is never empty)

### Trade Rules

These rules apply identically to manual trades and LLM trades (one shared function).

- **Ticker**: normalized to uppercase; must have a cached price, otherwise rejected with `"No price available for XYZ. Add it to the watchlist first."`
- **Quantity**: must be > 0; rounded to 4 decimal places; must be ≥ 0.0001 after rounding
- **Fill price**: the current cached price (already rounded to 2 dp)
- **Buy**: requires `cash ≥ quantity × price`. New `avg_cost = (old_qty × old_avg + qty × price) / new_qty`
- **Sell**: requires `held_quantity ≥ quantity` (with a 1e-6 tolerance). `avg_cost` is unchanged. If the remaining quantity is < 1e-6 the position row is deleted.
- **Money**: cash balance rounded to 2 dp after every trade; `avg_cost` stored rounded to 4 dp
- **Atomicity**: one in-process `asyncio.Lock` serializes all trades and watchlist mutations. Inside it, the cash check, cash update, position upsert/delete, trade insert, and portfolio snapshot happen in a single SQLite transaction. Tracked-ticker updates (§6) happen after commit.

---

## 8. API Endpoints

### Conventions

- All request/response bodies are JSON. Money values are numbers (not strings).
- **Errors**: business-rule failures return **HTTP 400** with `{"detail": "human-readable message"}`; missing resources return **404** with the same shape. FastAPI's own request-validation errors (422) are left as-is. The frontend displays `detail` directly.
- Where a current price is unknown (e.g. a Massive ticker that hasn't returned data), price fields are `null`.

### Market Data
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/stream/prices` | SSE stream of live price updates (payload in §6) |

### Portfolio
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/portfolio` | Current positions, cash balance, total value, unrealized P&L |
| POST | `/api/portfolio/trade` | Execute a trade |
| GET | `/api/portfolio/history` | Last 500 portfolio snapshots, oldest first |

`GET /api/portfolio` →
```json
{
  "cash_balance": 8095.00,
  "positions_value": 1912.40,
  "total_value": 10007.40,
  "unrealized_pnl": 7.40,
  "positions": [
    {
      "ticker": "AAPL",
      "quantity": 10.0,
      "avg_cost": 190.50,
      "current_price": 191.24,
      "market_value": 1912.40,
      "unrealized_pnl": 7.40,
      "unrealized_pnl_percent": 0.39,
      "weight": 0.1911
    }
  ]
}
```
`weight` = `market_value / total_value`. If a position's price is missing, `current_price` falls back to `avg_cost` for valuation.

`POST /api/portfolio/trade` — request `{"ticker": "AAPL", "quantity": 10, "side": "buy"}` → 200
```json
{
  "trade": {"id": "uuid", "ticker": "AAPL", "side": "buy", "quantity": 10.0,
            "price": 190.50, "executed_at": "2026-11-27T14:03:12.511Z"},
  "portfolio": { "...same shape as GET /api/portfolio..." }
}
```
Errors (400): unknown/unpriced ticker, invalid quantity, insufficient cash (`"Insufficient cash: need $1,905.00, have $1,200.00"`), insufficient shares.

`GET /api/portfolio/history` →
```json
{"snapshots": [{"total_value": 10000.00, "recorded_at": "2026-11-27T14:00:00.000Z"}, ...]}
```

### Watchlist
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/watchlist` | Current watchlist tickers with latest prices |
| POST | `/api/watchlist` | Add a ticker: `{ticker}` |
| DELETE | `/api/watchlist/{ticker}` | Remove a ticker |

`GET /api/watchlist` → (ordered by `added_at`)
```json
{"tickers": [{"ticker": "AAPL", "price": 190.52, "previous_price": 190.41,
              "session_open": 190.00, "direction": "up", "added_at": "..."}]}
```

`POST /api/watchlist` — request `{"ticker": "pypl"}`. The ticker is uppercased and must match `^[A-Z.]{1,6}$`. Maximum 20 watchlist entries. Adding a ticker already on the list is a no-op. Returns 200 with the single ticker entry (price fields may be `null` until the first price arrives). Errors (400): invalid symbol, watchlist full.

`DELETE /api/watchlist/{ticker}` → 204. 404 if not on the watchlist. If the ticker is still held, it stays tracked and priced (§6).

### Chat
| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/chat` | Send a message, receive complete JSON response (message + action results) |
| GET | `/api/chat/history` | Last 50 chat messages, oldest first (restores the panel after refresh) |

`POST /api/chat` — request `{"message": "Buy 5 NVDA"}` → 200
```json
{
  "message": "Buying 5 shares of NVDA for you.",
  "actions": [
    {"type": "watchlist", "ticker": "PYPL", "action": "add",
     "status": "executed", "error": null},
    {"type": "trade", "ticker": "NVDA", "side": "buy", "quantity": 5.0,
     "price": 875.20, "status": "executed", "error": null},
    {"type": "trade", "ticker": "TSLA", "side": "sell", "quantity": 100.0,
     "price": null, "status": "failed", "error": "Insufficient shares: hold 0, tried to sell 100"}
  ]
}
```
`status` is `"executed"` or `"failed"`. `actions` is `[]` when the LLM requested none. LLM or parsing failures still return 200 with an apologetic `message` and `actions: []` (and are logged), so the chat panel never shows a raw 500.

`GET /api/chat/history` →
```json
{"messages": [{"id": "uuid", "role": "assistant", "content": "...",
               "actions": [ ... ] , "created_at": "..."}]}
```

### System
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Health check → `{"status": "ok"}` |

---

## 9. LLM Integration

When writing code to make calls to LLMs, use cerebras-inference skill to use LiteLLM via OpenRouter to the `openrouter/openai/gpt-oss-120b` model with Cerebras as the inference provider. Structured Outputs should be used to interpret the results.

There is an OPENROUTER_API_KEY in the .env file in the project root.

### How It Works

When the user sends a chat message, the backend:

1. Loads the user's current portfolio context (cash, positions with P&L, watchlist with live prices and daily change, total portfolio value)
2. Loads the **last 20** messages from `chat_messages`. Each assistant message is passed with a compact summary of its stored `actions` appended (e.g. `[actions: buy 5 NVDA @875.20 executed; sell 100 TSLA failed: Insufficient shares]`), so the LLM learns the outcome of its previous actions
3. Constructs a prompt with a system message, portfolio context, conversation history, and the user's new message
4. Calls the LLM via LiteLLM → OpenRouter, requesting structured output, using the cerebras-inference skill
5. Parses the complete structured JSON response
6. Executes the requested actions (see Auto-Execution)
7. Stores the user message, and the assistant message with its action results in `actions`
8. Returns `{message, actions}` to the frontend (§8) — no token-by-token streaming; Cerebras inference is fast enough that a loading indicator is sufficient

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
- `trades` (optional): Array of trades to auto-execute (`side`: `"buy"` | `"sell"`)
- `watchlist_changes` (optional): Array of watchlist modifications (`action`: `"add"` | `"remove"`)

### Auto-Execution

Trades specified by the LLM execute automatically — no confirmation dialog. This is a deliberate design choice:
- It's a simulated environment with fake money, so the stakes are zero
- It creates an impressive, fluid demo experience
- It demonstrates agentic AI capabilities — the core theme of the course

Execution rules:
- **Order**: all watchlist changes first, then trades, each in the order given. So "add PYPL and buy 5" works in one turn (the new ticker is priced immediately by the simulator).
- **Independence**: each action runs on its own through the same code paths as the REST endpoints. A failure doesn't stop later actions; there is no rollback.
- **Reporting**: there is **no second LLM call**. The LLM's `message` is written before execution, so it can't describe failures. Instead each action's `status` and `error` are returned in `actions` and shown inline by the frontend. Because results are stored and fed back in history (step 2), the LLM sees them on the next turn.

### System Prompt Guidance

The LLM should be prompted as "FinAlly, an AI trading assistant" with instructions to:
- Analyze portfolio composition, risk concentration, and P&L
- Suggest trades with reasoning
- Execute trades when the user asks or agrees
- Add a ticker to the watchlist (via `watchlist_changes`) before trading anything not already tracked
- Manage the watchlist proactively
- Be concise and data-driven in responses
- Phrase trade confirmations as intent ("Placing an order to buy…"), since execution results are shown separately
- Always respond with valid structured JSON

### LLM Mock Mode

When `LLM_MOCK=true`, the backend never calls OpenRouter. It applies these keyword rules to the user message (case-insensitive) and executes the resulting actions normally:

| Pattern (regex, all matches collected) | Action |
|---|---|
| `\bbuy\s+(\d+(?:\.\d+)?)\s+([A-Za-z.]{1,6})\b` | trade: buy *qty* *TICKER* |
| `\bsell\s+(\d+(?:\.\d+)?)\s+([A-Za-z.]{1,6})\b` | trade: sell *qty* *TICKER* |
| `\badd\s+([A-Za-z.]{1,6})\b` | watchlist: add *TICKER* |
| `\bremove\s+([A-Za-z.]{1,6})\b` | watchlist: remove *TICKER* |

- If at least one action matched: `message` = `"Mock response: processing N action(s)."`
- Otherwise: `message` = `"Mock response: I'm FinAlly, your AI trading assistant."` with no actions

The usual ordering applies (watchlist changes, then trades). E2E tests rely on these exact strings.

This enables fast, free, reproducible E2E tests, development without an API key, and CI/CD pipelines.

---

## 10. Frontend Design

### Layout

The frontend is a single-page application with a dense, terminal-inspired layout. The specific component architecture and layout system is up to the Frontend Engineer, but the UI should include these elements:

- **Watchlist panel** — grid/table of watched tickers with: ticker symbol, current price (flashing green/red on change), daily change % (vs `session_open`, §6), a sparkline mini-chart (accumulated from SSE since page load), and a remove button. An input to add a ticker. Tickers without a price yet show "—".
- **Main chart area** — larger chart for the currently selected ticker, with at minimum price over time (accumulated client-side since page load; empty after refresh). Clicking a ticker in the watchlist selects it here.
- **Portfolio heatmap** — treemap visualization where each rectangle is a position, sized by portfolio weight, colored by unrealized P&L % (green = profit, red = loss, intensity scaled by magnitude)
- **P&L chart** — line chart of total portfolio value over time from `/api/portfolio/history`
- **Positions table** — tabular view of all positions: ticker, quantity, avg cost, current price, unrealized P&L, % change
- **Trade bar** — simple input area: ticker field, quantity field, buy button, sell button. Market orders, instant fill. Shows the error `detail` inline on failure.
- **AI chat panel** — docked/collapsible sidebar. Message input, scrolling conversation history (loaded from `/api/chat/history` on page load), loading indicator while waiting for LLM response. Each action result is shown inline as a confirmation (executed) or an error (failed).
- **Header** — portfolio total value (updating live), connection status indicator, cash balance

### Data Flow

- **Prices**: one `EventSource` on `/api/stream/prices`, held in a single client-side store. All live prices (watchlist and positions) come from here.
- **Portfolio**: fetched from `/api/portfolio` on load and after every trade or chat response. Between fetches, the header total and positions table are recomputed on every SSE tick as `cash + Σ quantity × live price`.
- **P&L chart**: fetched from `/api/portfolio/history` on load, after each trade/chat response, and every 30 seconds.
- **Watchlist**: fetched from `/api/watchlist` on load and after any add/remove (manual or via chat actions).
- **Connection status**: `EventSource.onopen` → green; `onerror` with `readyState === CONNECTING` → yellow; `readyState === CLOSED` → red.

### Charting

- **Main price chart and P&L chart**: TradingView Lightweight Charts (canvas)
- **Sparklines**: small inline SVG polylines — no library
- **Heatmap**: hand-rolled squarified treemap layout rendered as absolutely positioned divs — no library

### Technical Notes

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
  - ENV DB_PATH=/app/db/finally.db
  - Expose port 8000
  - CMD: uvicorn serving FastAPI app
```

FastAPI serves the static frontend files and all API routes on port 8000. A `.dockerignore` excludes `.env`, `db/`, `node_modules/`, `.venv/`, and build artifacts.

### Docker Volume

The SQLite database persists in a **named** Docker volume (not a bind mount — avoids host permission issues on macOS/Windows):

```bash
docker run -d --name finally -v finally-data:/app/db -p 8000:8000 --env-file .env finally
```

The top-level `db/` directory is used only for local development with `uv run`.

### Start/Stop Scripts

**`scripts/start_mac.sh`** (macOS/Linux):
- Builds the Docker image if it doesn't exist, or if `--build` is passed
- Removes any existing `finally` container, then runs a new one with the volume, port mapping, and `.env` file (warns and continues without `--env-file` if `.env` is missing)
- Prints the URL to access the app
- Opens the browser by default (`open` on macOS, `xdg-open` on Linux); `--no-open` skips this

**`scripts/stop_mac.sh`** (macOS/Linux):
- Stops and removes the `finally` container if it exists
- Does NOT remove the volume (data persists)

**`scripts/start_windows.ps1`** / **`scripts/stop_windows.ps1`**: PowerShell equivalents for Windows (`-Build`, `-NoOpen` switches; browser opened with `Start-Process`).

All scripts are idempotent — safe to run multiple times.

### Optional Cloud Deployment

The container is designed to deploy to AWS App Runner, Render, or any container platform. A Terraform configuration for App Runner may be provided in a `deploy/` directory as a stretch goal, but is not part of the core build.

---

## 12. Testing Strategy

### Unit Tests (within `frontend/` and `backend/`)

**Backend (pytest)**:
- Market data: complete (73 tests) — extend for `session_open`
- Portfolio: trade execution logic, avg-cost math, P&L calculations, rounding, edge cases (selling more than owned, buying with insufficient cash, selling at a loss, selling an entire position deletes the row, unpriced ticker rejected)
- Tracked tickers: removing a held ticker from the watchlist keeps it tracked; closing a position not on the watchlist stops tracking it
- LLM: structured output parsing handles all valid schemas, graceful handling of malformed responses, action ordering and independent failure, mock-mode keyword rules
- API routes: correct status codes, response shapes per §8, error format

**Frontend (React Testing Library or similar)** — pure logic and key rendering only:
- Portfolio math (live total value, P&L, weights)
- Price flash direction (up/down/flat → class)
- Connection status state transitions
- Rendering of watchlist, positions table, and chat messages (including failed actions) from mock data

CRUD and chat flows are covered by E2E rather than frontend unit tests.

### E2E Tests (in `test/`)

**Infrastructure**: A `docker-compose.test.yml` in `test/` that spins up the app container plus a Playwright container. This keeps browser dependencies out of the production image. The app container uses a throwaway volume so every run starts fresh.

**Environment**: Tests run with `LLM_MOCK=true`.

**Key Scenarios**:
- Fresh start: default watchlist appears, $10k balance shown, prices are streaming, connection dot is green
- Add and remove a ticker from the watchlist
- Buy shares: cash decreases, position appears, portfolio updates
- Sell shares: cash increases, position updates or disappears
- Portfolio visualization: heatmap renders with correct colors, P&L chart has data points
- AI chat (mocked): `"add PYPL and buy 5 PYPL"` → mock message appears, both actions shown as executed, position appears; `"sell 1000 AAPL"` → failed action shown inline

SSE disconnect/reconnect is not E2E-tested (fragile in Playwright); it is covered by the connection-status unit test.
