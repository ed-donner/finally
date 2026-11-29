# FinAlly Agent Team — Ownership & Internal Contracts

`planning/PLAN.md` is the product spec and the external API contract (§8 is authoritative for
JSON shapes). This file pins down **who owns what** and the **internal Python interfaces** between
team members so everyone can build in parallel without waiting on each other.

All work happens in one shared working tree: `/Users/ucio/Desktop/Projekty/finally/finally-fix`
(branch `agent-teams`). Edit only files you own. If you need a change in someone else's area, send
them a message (SendMessage) — don't edit it yourself. Don't commit; the lead commits.

## Team

| Name | Role | Owns |
|---|---|---|
| `db-engineer` | Database Engineer | `backend/app/db/**`, `backend/tests/db/**` |
| `backend-engineer` | Backend API Engineer | `backend/app/main.py`, `backend/app/config.py`, `backend/app/services/**`, `backend/app/api/**` (except `chat.py`), `backend/app/market/**` (session_open change), `backend/pyproject.toml` + `uv.lock`, `backend/tests/{api,services,market}/**` |
| `llm-engineer` | LLM Engineer | `backend/app/llm/**`, `backend/app/api/chat.py`, `backend/tests/llm/**` |
| `frontend-engineer` | Frontend Engineer | `frontend/**` |
| `devops-engineer` | DevOps Engineer | `Dockerfile`, `.dockerignore`, `scripts/**`, `.env.example`, root `.gitignore`, `db/.gitkeep`, `README.md` run section |
| `integration-tester` | Integration Tester | `test/**` (Playwright + `docker-compose.test.yml`) |

Dependencies: `backend-engineer` is the only one who edits `pyproject.toml`; others message them
with the dependency they need (e.g. `litellm`, `python-dotenv`). Run `uv` commands from `backend/`.

## Backend package layout

```
backend/app/
├── main.py            # FastAPI app, lifespan (PLAN §3), router mounting, static files   [backend]
├── config.py          # env: DB_PATH, LLM_MOCK, OPENROUTER_API_KEY; load_dotenv(root/.env) [backend]
├── market/            # existing; add session_open                                       [backend]
├── db/                # sqlite schema, seed, repository functions                         [db]
├── services/          # trade execution, portfolio valuation, watchlist, tracked tickers  [backend]
├── api/               # routers: portfolio.py, watchlist.py, health.py; chat.py           [backend / llm]
└── llm/               # prompt, structured output schema, LiteLLM call, mock mode         [llm]
```

## Contract 1 — `app.db` (owner: db-engineer)

Plain `sqlite3`, synchronous. One `Database` object created in lifespan and shared.
Timestamps are ISO 8601 UTC with milliseconds and `Z` (e.g. `2026-11-27T14:03:12.511Z`);
provide `app.db.now_iso()`. User id defaults to `"default"` everywhere.

```python
class Database:
    def __init__(self, path: str): ...      # creates parent dir; check_same_thread=False; row_factory=sqlite3.Row; WAL
    def init(self) -> None: ...             # CREATE TABLE IF NOT EXISTS + seed if users_profile empty
                                            # (cash 10000, 10 default tickers, one snapshot of 10000.0)
    def close(self) -> None: ...
    def transaction(self) -> ContextManager[sqlite3.Connection]: ...  # BEGIN ... COMMIT / ROLLBACK on error

    # Every method below takes an optional `conn` so callers can compose them inside transaction().
    # profile
    def get_cash(self, user_id="default", conn=None) -> float
    def set_cash(self, amount: float, user_id="default", conn=None) -> None
    # watchlist (ordered by added_at)
    def get_watchlist(self, user_id="default", conn=None) -> list[dict]   # [{"ticker", "added_at"}]
    def add_watchlist(self, ticker: str, user_id="default", conn=None) -> bool   # False if already present
    def remove_watchlist(self, ticker: str, user_id="default", conn=None) -> bool  # False if absent
    def watchlist_count(self, user_id="default", conn=None) -> int
    # positions
    def get_positions(self, user_id="default", conn=None) -> list[dict]   # [{"ticker","quantity","avg_cost","updated_at"}]
    def get_position(self, ticker: str, user_id="default", conn=None) -> dict | None
    def upsert_position(self, ticker: str, quantity: float, avg_cost: float, user_id="default", conn=None) -> None
    def delete_position(self, ticker: str, user_id="default", conn=None) -> None
    # trades
    def insert_trade(self, ticker: str, side: str, quantity: float, price: float, user_id="default", conn=None) -> dict
        # returns {"id","ticker","side","quantity","price","executed_at"}
    # snapshots
    def insert_snapshot(self, total_value: float, user_id="default", conn=None) -> None
    def get_snapshots(self, limit=500, user_id="default", conn=None) -> list[dict]  # oldest first: [{"total_value","recorded_at"}]
    # chat
    def insert_chat_message(self, role: str, content: str, actions: list | None, user_id="default", conn=None) -> dict
    def get_chat_messages(self, limit: int, user_id="default", conn=None) -> list[dict]
        # last `limit`, oldest first; "actions" already JSON-decoded (None for user msgs)
```

Implementation notes (db-engineer): autocommit connection + explicit `BEGIN IMMEDIATE`; the RLock is held
for the whole `transaction()` block, so other threads block until commit. A nested `transaction()` on the
same thread joins the outer one (no savepoint). Methods called without `conn` inside a transaction on the
same thread also join it. `get_positions` is ordered by ticker. `get_cash` returns 0.0 for an unknown user.
`insert_chat_message` returns `{"id","role","content","actions","created_at"}` (same shape as history rows).
`app.db` also exports `DEFAULT_TICKERS`, `DEFAULT_CASH`, `DEFAULT_USER_ID`.

## Contract 2 — `app.services` (owner: backend-engineer)

```python
class TradeError(Exception): ...        # message is the human-readable `detail` (HTTP 400)
class NotFoundError(Exception): ...     # HTTP 404

class AppState:                         # built in lifespan, stored on app.state.services
    db: Database
    cache: PriceCache
    source: MarketDataSource
    lock: asyncio.Lock                  # serializes all trades + watchlist mutations

async def execute_trade(state, ticker: str, side: str, quantity: float) -> dict   # returns trade dict (§8); raises TradeError
async def add_to_watchlist(state, ticker: str) -> dict        # returns §8 watchlist entry; raises TradeError (invalid/full)
async def remove_from_watchlist(state, ticker: str) -> None   # raises NotFoundError
def get_portfolio(state) -> dict                              # §8 GET /api/portfolio shape
def get_watchlist(state) -> list[dict]                        # §8 entries
def get_history(state) -> list[dict]
```

The route layer maps `TradeError` → 400 and `NotFoundError` → 404 with `{"detail": str(e)}`.
FastAPI dependency: `get_state(request) -> AppState` in `app/api/deps.py`.

## Contract 3 — `app.llm` + chat route (owner: llm-engineer)

- `app/api/chat.py` exports `router` (APIRouter) with `POST /api/chat` and `GET /api/chat/history`;
  backend-engineer includes it in `main.py`. Use `get_state` from `app/api/deps.py`.
- Chat executes actions **only** via `app.services` (`add_to_watchlist`, `remove_from_watchlist`,
  `execute_trade`), catching `TradeError`/`NotFoundError` per action → `status: "failed"`, `error: str(e)`.
- Mock mode (PLAN §9) and "not configured" message (PLAN §5) must be exact strings.
- Config comes from `app.config` (`LLM_MOCK`, `OPENROUTER_API_KEY`); read at call time so tests can monkeypatch env.

## Contract 4 — Static frontend serving (backend ↔ devops ↔ frontend)

- Frontend: `next.config` `output: 'export'`, `trailingSlash: false`, `images.unoptimized: true`; build output `frontend/out/`.
- Docker copies `frontend/out/` → `/app/static/` (devops). Backend's `STATIC_DIR` env var defaults to
  `<backend>/static`; if the dir exists, mount it at `/` with `StaticFiles(html=True)` **after** all `/api` routes.
- In Docker the working dir is `/app` containing the backend project (`/app/app/main.py`), CMD
  `uv run --no-dev uvicorn app.main:app --host 0.0.0.0 --port 8000` (devops can refine).
- Local dev for the frontend: `next dev` with a rewrite/proxy of `/api/*` → `http://localhost:8000` is fine
  (dev only — rewrites don't apply to static export).

## Contract 5 — E2E hooks (frontend ↔ integration-tester)

Frontend adds stable `data-testid` attributes; the integration tester relies on these:

`connection-status` (with `data-status="connected|reconnecting|disconnected"`), `header-total-value`,
`header-cash`, `watchlist`, `watchlist-row-{TICKER}`, `watchlist-price-{TICKER}`, `watchlist-remove-{TICKER}`,
`watchlist-add-input`, `watchlist-add-button`, `main-chart`, `trade-ticker`, `trade-quantity`,
`trade-buy`, `trade-sell`, `trade-error`, `positions-table`, `position-row-{TICKER}`, `heatmap`,
`heatmap-cell-{TICKER}`, `pnl-chart`, `chat-panel`, `chat-input`, `chat-send`, `chat-message`
(with `data-role`), `chat-action` (with `data-status="executed|failed"`), `chat-loading`.

## Communication

- Use SendMessage to the named teammate for questions, contract changes, and bug reports.
  Integration-tester reports bugs to the owning teammate with: failing test, observed vs expected, repro.
- If you change a contract here, edit this file AND message everyone affected.
- When your piece is done (code + passing unit tests + lint), message the lead (`main`) with a short summary.
