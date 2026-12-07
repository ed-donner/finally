# FinAlly Agent Team — Ownership & Interface Contract

PLAN.md is the product spec. This file says **who owns what** and the **internal Python interfaces**
between backend modules, so teammates can work in parallel without editing each other's files.
If you need a change in a file you don't own, message its owner (SendMessage) — don't edit it.
If an interface below must change, the owner updates this file and messages affected teammates.

All work happens in one shared working tree on branch `agent-teams`. **Do not `git commit`, `git stash`,
`git checkout` or `git reset`** — the team lead commits. Never print or copy the contents of `.env`.

## Team

| Name | Role | Owns |
|---|---|---|
| `db-engineer` | Database Engineer | `backend/app/db/**`, `backend/tests/db/**` |
| `backend-engineer` | Backend API Engineer | `backend/app/main.py`, `backend/app/api/**` (except `chat.py`), `backend/app/services/**`, `backend/app/market/**`, `backend/tests/api/**`, `backend/tests/services/**`, `backend/tests/market/**`, `backend/pyproject.toml` + `uv.lock` (others ask to add deps) |
| `llm-engineer` | LLM Engineer | `backend/app/llm/**`, `backend/app/api/chat.py`, `backend/tests/llm/**` |
| `frontend-engineer` | Frontend Engineer | `frontend/**` |
| `devops-engineer` | DevOps Engineer | `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `.env.example`, `db/.gitkeep`, root `.gitignore`, root `README.md` run instructions |
| `integration-tester` | Integration Tester | `test/**` (Playwright project) |

## Backend layout & interfaces

The Python package is `app` (hatch builds only `app/`), so DB code lives in `backend/app/db/`
(PLAN §4's `backend/db/`), with schema SQL as `backend/app/db/schema.sql`.

### `app.db` (db-engineer)
Synchronous `sqlite3`, one connection per call (or a small helper), `user_id` hardcoded to `"default"`.
ISO-8601 UTC timestamps with `Z` suffix. UUID4 string ids.

```python
init_db(db_path: str | None = None) -> None   # create schema + seed if missing; called once in lifespan
get_db_path() -> str                          # DB_PATH env, else <repo>/db/finally.db (../db from backend/)

get_cash_balance() -> float
set_cash_balance(value: float) -> None

get_watchlist() -> list[str]                  # tickers, in added order
add_watchlist_ticker(ticker: str) -> None     # idempotent
remove_watchlist_ticker(ticker: str) -> None  # idempotent

get_positions() -> list[dict]                 # {"ticker","quantity","avg_cost","updated_at"}
get_position(ticker: str) -> dict | None
upsert_position(ticker: str, quantity: float, avg_cost: float) -> None
delete_position(ticker: str) -> None

insert_trade(ticker, side, quantity, price) -> dict   # returns {"ticker","side","quantity","price","executed_at"}
apply_trade(ticker, side, quantity, price, new_cash, new_quantity, new_avg_cost) -> dict
    # ONE transaction: insert trade, set cash, upsert/delete position (delete if new_quantity==0). Returns trade dict.

insert_snapshot(total_value: float) -> None
get_snapshots(limit: int = 500) -> list[dict] # oldest first: {"total_value","recorded_at"}

insert_chat_message(role: str, content: str, actions: dict | None) -> dict
get_chat_messages(limit: int) -> list[dict]   # oldest first: {"role","content","actions"(parsed),"created_at"}
```
Tests must use a temp DB path (fixture), never the real `db/finally.db`.

### `app.market` (backend-engineer — already built, see planning/MARKET_DATA_SUMMARY.md)
Changes still required by PLAN §6: add `session_open` / `session_change_percent` to `PriceUpdate`;
expand `seed_prices.py` to ~50–100 real tickers; ticker validation (`is_supported_ticker` / Massive check);
SSE `retry: 1000` first, one event with map of all tracked tickers, `: keepalive` after 15s idle.

### `app.services` (backend-engineer) — shared by REST routes and the LLM chat flow
```python
class TradeError(Exception): detail: str          # business-rule failure -> HTTP 400 {"detail": ...}
class WatchlistError(Exception): detail: str      # e.g. "Unknown ticker: APPL"

# app/services/portfolio.py
execute_trade(ticker: str, side: str, quantity: float) -> dict    # returns trade dict per PLAN §8; raises TradeError
get_portfolio() -> dict                                          # exact GET /api/portfolio shape
get_total_value() -> float

# app/services/watchlist.py
async add_to_watchlist(ticker: str) -> str        # normalizes, validates, adds to DB + market source; raises WatchlistError
async remove_from_watchlist(ticker: str) -> None  # stops tracking only if not held
get_watchlist_with_prices() -> list[dict]
```
Services reach the shared `PriceCache` / `MarketDataSource` through a module-level registry set in the
lifespan (e.g. `app/services/state.py`), so callers don't pass them around.
Background task in lifespan: record a portfolio snapshot every 30s.

### `app.llm` (llm-engineer)
```python
async handle_chat(message: str) -> dict   # {"message": str, "actions": {"trades": [...], "watchlist_changes": [...]}}
```
Builds context, calls LiteLLM (cerebras skill: `openrouter/openai/gpt-oss-120b`, provider Cerebras,
Pydantic structured output), honors `LLM_MOCK=true`, executes actions via `app.services`, stores both messages.
`app/api/chat.py` exposes `POST /api/chat` and `GET /api/chat/history` as an `APIRouter` that
backend-engineer includes in `main.py`.

### `app.main` (backend-engineer)
FastAPI app; lifespan: `init_db()`, create cache + market source, start with watchlist ∪ positions,
start snapshot task. Routers under `/api`. Serves the static frontend from `backend/static/`
(if present) with SPA fallback to `index.html`. Run locally: `cd backend && uv run uvicorn app.main:app --port 8000`.

## Frontend ↔ backend
Only the HTTP/SSE contract in PLAN §6 and §8. Frontend builds a static export to `frontend/out/`;
the Dockerfile copies it to `backend/static/`. For local dev, Next.js can proxy `/api` to `localhost:8000`.

## Testing
- Unit tests: each owner writes them for their area (`cd backend && uv run --extra dev pytest`; frontend: its own runner).
- E2E: integration-tester, `LLM_MOCK=true docker compose up -d --build` then `cd test && npx playwright test`.
  If Docker isn't usable, run the backend locally with `LLM_MOCK=true` and the built frontend in `backend/static/`.
  Failures are reported to the owning teammate via SendMessage with repro steps.
