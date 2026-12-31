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
| Single Docker container | Students run one command; no docker-compose for production, no service orchestration |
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
├── scripts/
│   ├── start_mac.sh          # Launch Docker container (macOS/Linux)
│   ├── stop_mac.sh           # Stop Docker container (macOS/Linux)
│   ├── start_windows.ps1     # Launch Docker container (Windows PowerShell)
│   └── stop_windows.ps1      # Stop Docker container (Windows PowerShell)
├── test/                     # Playwright E2E tests + docker-compose.test.yml
├── db/                       # Volume mount target (SQLite file lives here at runtime)
│   └── .gitkeep              # Directory exists in repo; finally.db is gitignored
├── Dockerfile                # Multi-stage build (Node → Python)
├── docker-compose.yml        # Optional convenience wrapper
├── .env                      # Environment variables (gitignored, .env.example committed)
└── .gitignore
```

### Key Boundaries

- **`frontend/`** is a self-contained Next.js project. It knows nothing about Python. It talks to the backend via `/api/*` endpoints and `/api/stream/*` SSE endpoints. Internal structure is up to the Frontend Engineer agent.
- **`backend/`** is a self-contained uv project with its own `pyproject.toml`. It owns all server logic including database initialization, schema, seed data, API routes, SSE streaming, market data, and LLM integration. Internal structure is up to the Backend/Market Data agents.
- **`backend/db/`** contains schema SQL definitions and seed logic. The backend lazily initializes the database on first request — creating tables and seeding default data if the SQLite file doesn't exist or is empty.
- **`db/`** at the top level is the runtime volume mount point. The SQLite file (`db/finally.db`) is created here by the backend and persists across container restarts via Docker volume.
- **`planning/`** contains project-wide documentation, including this plan. All agents reference files here as the shared contract.
- **`test/`** contains Playwright E2E tests and supporting infrastructure (e.g., `docker-compose.test.yml`). Unit tests live within `frontend/` and `backend/` respectively, following each framework's conventions.
- **`scripts/`** contains start/stop scripts that wrap Docker commands.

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
- Starts from realistic seed prices (e.g., AAPL ~$190, GOOGL ~$175, etc.)
- Runs as an in-process background task — no external dependencies

### Massive API (Optional)

- REST API polling (not WebSocket) — simpler, works on all tiers
- Polls for the union of all watched tickers on a configurable interval
- Free tier (5 calls/min): poll every 15 seconds
- Paid tiers: poll every 2-15 seconds depending on tier
- Parses REST response into the same format as the simulator

### Shared Price Cache

- A single background task (simulator or Massive poller) writes to an in-memory price cache
- The cache holds the latest price, previous price, and timestamp for each ticker
- SSE streams read from this cache and push updates to connected clients
- This architecture supports future multi-user scenarios without changes to the data layer

### SSE Streaming

- Endpoint: `GET /api/stream/prices`
- Long-lived SSE connection; client uses native `EventSource` API
- Server pushes price updates for all tickers known to the system at a regular cadence (~500ms) — in the single-user model this is equivalent to the user's watchlist
- Each SSE event contains ticker, price, previous price, timestamp, and change direction
- Client handles reconnection automatically (EventSource has built-in retry)

---

## 7. Database

### SQLite with Lazy Initialization

The backend checks for the SQLite database on startup (or first request). If the file doesn't exist or tables are missing, it creates the schema and seeds default data. This means:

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

**portfolio_snapshots** — Portfolio value over time (for P&L chart). Recorded every 30 seconds by a background task, and immediately after each trade execution.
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

### System
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Health check (for Docker/deployment) |

---

## 9. LLM Integration

When writing code to make calls to LLMs, use cerebras-inference skill to use LiteLLM via OpenRouter to the `openrouter/openai/gpt-oss-120b` model with Cerebras as the inference provider. Structured Outputs should be used to interpret the results.

There is an OPENROUTER_API_KEY in the .env file in the project root.

### How It Works

When the user sends a chat message, the backend:

1. Loads the user's current portfolio context (cash, positions with P&L, watchlist with live prices, total portfolio value)
2. Loads recent conversation history from the `chat_messages` table
3. Constructs a prompt with a system message, portfolio context, conversation history, and the user's new message
4. Calls the LLM via LiteLLM → OpenRouter, requesting structured output, using the cerebras-inference skill
5. Parses the complete structured JSON response
6. Auto-executes any trades or watchlist changes specified in the response
7. Stores the message and executed actions in `chat_messages`
8. Returns the complete JSON response to the frontend (no token-by-token streaming — Cerebras inference is fast enough that a loading indicator is sufficient)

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

If a trade fails validation (e.g., insufficient cash), the error is included in the chat response so the LLM can inform the user.

### System Prompt Guidance

The LLM should be prompted as "FinAlly, an AI trading assistant" with instructions to:
- Analyze portfolio composition, risk concentration, and P&L
- Suggest trades with reasoning
- Execute trades when the user asks or agrees
- Manage the watchlist proactively
- Be concise and data-driven in responses
- Always respond with valid structured JSON

### LLM Mock Mode

When `LLM_MOCK=true`, the backend returns deterministic mock responses instead of calling OpenRouter. This enables:
- Fast, free, reproducible E2E tests
- Development without an API key
- CI/CD pipelines

---

## 10. Frontend Design

### Layout

The frontend is a single-page application with a dense, terminal-inspired layout. The specific component architecture and layout system is up to the Frontend Engineer, but the UI should include these elements:

- **Watchlist panel** — grid/table of watched tickers with: ticker symbol, current price (flashing green/red on change), daily change %, and a sparkline mini-chart (accumulated from SSE since page load)
- **Main chart area** — larger chart for the currently selected ticker, with at minimum price over time. Clicking a ticker in the watchlist selects it here.
- **Portfolio heatmap** — treemap visualization where each rectangle is a position, sized by portfolio weight, colored by P&L (green = profit, red = loss)
- **P&L chart** — line chart showing total portfolio value over time, using data from `portfolio_snapshots`
- **Positions table** — tabular view of all positions: ticker, quantity, avg cost, current price, unrealized P&L, % change
- **Trade bar** — simple input area: ticker field, quantity field, buy button, sell button. Market orders, instant fill.
- **AI chat panel** — docked/collapsible sidebar. Message input, scrolling conversation history, loading indicator while waiting for LLM response. Trade executions and watchlist changes shown inline as confirmations.
- **Header** — portfolio total value (updating live), connection status indicator, cash balance

### Technical Notes

- Use `EventSource` for SSE connection to `/api/stream/prices`
- Canvas-based charting library preferred (Lightweight Charts or Recharts) for performance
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
docker run -v finally-data:/app/db -p 8000:8000 --env-file .env finally
```

The `db/` directory in the project root maps to `/app/db` in the container. The backend writes `finally.db` to this path.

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

### E2E Tests (in `test/`)

**Infrastructure**: A separate `docker-compose.test.yml` in `test/` that spins up the app container plus a Playwright container. This keeps browser dependencies out of the production image.

**Environment**: Tests run with `LLM_MOCK=true` by default for speed and determinism.

**Key Scenarios**:
- Fresh start: default watchlist appears, $10k balance shown, prices are streaming
- Add and remove a ticker from the watchlist
- Buy shares: cash decreases, position appears, portfolio updates
- Sell shares: cash increases, position updates or disappears
- Portfolio visualization: heatmap renders with correct colors, P&L chart has data points
- AI chat (mocked): send a message, receive a response, trade execution appears inline
- SSE resilience: disconnect and verify reconnection

---

## 13. Review: Questions, Clarifications and Simplifications

*Reviewed 2026-12-29 against the plan and the completed market data code in `backend/app/market/`. Nothing in sections 1-12 has been changed. Each item includes a proposed default, so work can proceed unless someone objects.*

### 13.1 Resolve before building

These would cause bugs, or lead agents to build incompatible pieces.

1. **The volume mount hides `backend/db/`.** If the Dockerfile copies `backend/` to `/app`, the schema code lands in `/app/db`, which is also the volume mount point (sections 4 and 11). The volume would mask that code or serve a stale copy of it after a rebuild. The wheel config also packages only `app`, so `backend/db/` is not included.
   *Proposal:* put schema and seed code in `backend/app/db/`, and reserve `/app/db` for the SQLite file.

2. **Removing a watched ticker that is still held breaks its valuation.** `remove_ticker()` also deletes the price from the cache, so the position can no longer be valued or sold. Section 6 says to track "all watched tickers", which has the same gap.
   *Proposal:* track the union of watchlist and open positions. Stop tracking a ticker only when it is in neither, and load the same union at startup.

3. **"Daily change %" has no data source.** `change_percent` in the SSE payload compares against the previous tick (~500ms), not the previous close. The UI would show near-zero values that flicker.
   *Proposal:* define it as change since a per-ticker session reference price: the first price seen since server start, or the previous close with Massive. Add `reference_price` to the payload, and label it "session change" in simulator mode.

4. **Simulator prices reset on restart, but positions persist.** Prices return to the seeds (e.g. AAPL $190) each time the server starts, so P&L and the portfolio chart jump.
   *Question:* is that acceptable? *Proposal:* accept and document it. The alternative is to persist the last prices and resume from them.

5. **The LLM cannot report a failed trade as described.** Section 9 makes one LLM call and then executes trades, so `message` is written before the outcome is known. It may say "Bought 10 AAPL" when the trade was rejected.
   *Proposal:* keep the single call. Return a per-action status and error, show it inline in the UI, and include it in the history sent on the next turn.

6. **API response shapes are not specified.** Section 8 lists only paths, and frontend and backend will be built by separate agents. See 13.2 for a proposed contract.

7. **`.gitignore` problems.** The Python template's `lib/` rule ignores `frontend/lib/` and `frontend/src/lib/`, a common location for Next.js code, so those files would silently go uncommitted. Conversely, `db/finally.db`, `node_modules/`, `.next/` and `out/` have no ignore rules today.
   *Proposal:* change `lib/` to `/backend/lib/`, and add the missing rules.

### 13.2 Proposed API contract

Errors use FastAPI's default shape, `{"detail": "..."}`: 400 for a business rule failure, 404 for not found, 422 for a malformed body.

| Endpoint | Response |
|---|---|
| `GET /api/portfolio` | `{cash_balance, total_value, unrealized_pnl, positions: [{ticker, quantity, avg_cost, current_price, market_value, unrealized_pnl, pnl_percent}]}` |
| `POST /api/portfolio/trade` | `{trade: {ticker, side, quantity, price, executed_at}, portfolio}` where `portfolio` is as above |
| `GET /api/portfolio/history` | `[{recorded_at, total_value}]`, oldest first |
| `GET /api/watchlist` | `[{ticker, price, reference_price}]`, with `price` null until the first quote |
| `POST` / `DELETE /api/watchlist` | The updated watchlist |
| `POST /api/chat` (`{message}`) | `{message, trades: [{ticker, side, quantity, price, status, error}], watchlist_changes: [{ticker, action, status, error}]}` |
| `GET /api/chat/history` (**new**) | `[{role, content, actions, created_at}]` |

- **Chat history endpoint:** messages are stored, but nothing lets the UI reload them, so a page refresh appears to lose the conversation. *Question:* add the endpoint, or intentionally start with an empty panel?
- **SSE wording:** section 6 says each event contains one ticker. The existing code sends one event holding *all* tickers as a map: `{"AAPL": {...}, "GOOGL": {...}}`. The plan should match the code.
- **Timestamps:** SSE uses Unix seconds and the database uses ISO strings. Specify UTC for the ISO values so charts align.

### 13.3 Questions and clarifications

**Trading**

1. Can a user trade a ticker that is not on the watchlist? *Proposal:* a buy adds it to the watchlist first.
2. What happens when no price is cached yet? With Massive, a new ticker can wait up to 15 seconds. *Proposal:* reject with "Price not yet available"; never fill at a guess.
3. What are the quantity rules? *Proposal:* greater than 0, up to 4 decimal places, no short selling. Delete the position when the remainder is effectively zero, to avoid floating-point residue.
4. How does average cost behave? *Proposal:* weighted average on buys, unchanged on sells.
5. Is realized P&L shown? *Proposal:* no. It is reflected in total value and recoverable from `trades`.
6. Each trade should update cash, position and trade log in a single transaction, so that concurrent manual and AI trades cannot overspend.

**Watchlist**

7. What is a valid ticker? The simulator accepts any string and invents a $50-$300 price, so a typo looks like a real stock. It also does not normalize case, while the Massive client does. *Proposal:* uppercase, trim, and match `^[A-Z][A-Z.]{0,9}$` at the API layer.
8. Should the watchlist have a size limit? *Proposal:* 50, in line with the simulator's stated `n < 50` assumption.

**Chat**

9. How much history is sent to the LLM? *Proposal:* the last 20 messages.
10. In what order do actions run? *Proposal:* watchlist changes first, then trades in listed order. One failure does not block the rest.
11. What happens on a timeout, a malformed response or a missing API key? *Proposal:* 30-second timeout, then a friendly assistant message with no actions. The rest of the app must work without a key.
12. The `cerebras-inference` skill's examples use LiteLLM's synchronous `completion()`. Called directly in an async route, it would freeze price streaming for every client. *Proposal:* use `acompletion()` or `asyncio.to_thread()`.
13. What does mock mode return? The E2E tests need fixed rules. *Proposal:* "buy N X" and "sell N X" produce that trade, "add X" and "remove X" produce that watchlist change, and anything else gets a fixed text reply.

**Database and startup**

14. "Lazy initialization on first request" conflicts with background tasks that need the watchlist at startup. *Proposal:* initialize in the FastAPI lifespan handler.
15. Snapshots every 30 seconds add 2,880 rows a day, and the history endpoint has no limit. *Proposal:* return the most recent 24 hours. Also record one at startup so the chart is not empty.

**Frontend**

16. What does the main chart show at first? There is no price history endpoint, so it starts blank and resets on refresh. *Proposal:* accept this, share one buffer with the sparklines (capped at about 1,000 points per ticker), and select the first ticker by default.
17. Section 10 calls Recharts canvas-based, but it renders SVG. Lightweight Charts is canvas-based but has no treemap. *Proposal:* Lightweight Charts for line charts and a small separate treemap.
18. Live total value should be computed in the browser from SSE prices plus positions and cash. Refetch `/api/portfolio` only after a trade or chat action.
19. Define the connection dot: green for `OPEN`, yellow for `CONNECTING`, red for `CLOSED`. Native `EventSource` stays in `CONNECTING` while retrying, so red will rarely appear.

**Deployment**

20. Section 11 says the project's `db/` directory maps to `/app/db`, but the command uses a named volume, `finally-data`. *Proposal:* keep the named volume and drop the top-level `db/` directory, unless students should be able to open the file directly.
21. `.env.example` is described as committed but does not exist. `docker run --env-file .env` also fails if `.env` is missing, so the start scripts should create it from the example.
22. Node 20 reached end of life in April 2026. *Proposal:* use a current LTS release, and `npm ci` in place of `npm install` for reproducible builds.
23. The app has no authentication, so a public deployment lets anyone spend the OpenRouter key. *Proposal:* bind to `127.0.0.1:8000` locally, and put a warning beside the cloud deployment section.

### 13.4 Opportunities to simplify

In rough order of value:

1. **Drop `docker-compose.yml`.** It duplicates the start scripts, giving two launch configurations to keep in sync.
2. **Run Playwright from the host or CI against the normal container.** This removes `docker-compose.test.yml`, and browser dependencies still stay out of the production image.
3. **Use natural primary keys.** `(user_id, ticker)` can be the key for `watchlist` and `positions`, and an autoincrement integer suits the log tables. The UUIDs are never referenced.
4. **Reconsider `user_id`.** It appears in every table for a multi-user feature that is not planned. Dropping it simplifies every query. If it stays, keep it out of the API.
5. **Always run `docker build` in the start scripts.** Layer caching makes repeat builds fast, removes the `--build` flag, and avoids running a stale image.
6. **Make the Terraform/App Runner idea explicitly out of scope**, so that no agent spends time on it. SQLite also needs persistent storage, which not every container platform provides.
7. **Build in vertical slices:** (a) database, portfolio and watchlist APIs; (b) UI with streaming and trading; (c) chat; (d) Docker and E2E. Each slice can be demonstrated on its own.

### 13.5 Decisions needed from the project owner

Everything else can follow the proposed defaults. These change the product or its scope:

- [ ] Are price resets on restart acceptable? (13.1, item 4)
- [ ] Should chat history survive a page refresh? (13.2)
- [ ] Keep or drop `user_id`? (13.4, item 4)
- [ ] Named volume, or a visible `db/` directory? (13.3, item 20)
