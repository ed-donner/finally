# FinAlly — AI Trading Workstation

An AI-powered trading workstation that streams live market data, lets you trade a simulated $10k portfolio, and includes an LLM chat assistant that can analyze positions and execute trades in natural language. Think Bloomberg terminal with an AI copilot.

Built entirely by coding agents as the capstone project for an agentic AI coding course.

> **Status:** the market data subsystem (`backend/app/market/`) is complete. The rest of the platform is in progress. See [`planning/PLAN.md`](planning/PLAN.md).

## Features

- Live prices over SSE with green/red flash animations and sparklines
- Simulated trading: market orders, instant fills, no fees
- Portfolio heatmap, P&L chart and positions table
- AI chat that analyzes holdings and auto-executes trades and watchlist changes
- Dark, data-dense terminal UI

## Stack

| Layer | Tech |
|---|---|
| Frontend | Next.js + TypeScript (static export), Tailwind, Lightweight Charts |
| Backend | FastAPI (Python, `uv`), SSE streaming |
| Database | SQLite, created and seeded on startup |
| AI | LiteLLM → OpenRouter (`gpt-oss-120b` on Cerebras), structured outputs |
| Market data | Built-in GBM simulator (default) or Massive/Polygon REST API |

Everything runs in one Docker container on port 8000.

## Quick Start

```bash
cp .env.example .env          # add OPENROUTER_API_KEY for AI chat
./scripts/start_mac.sh        # Windows: scripts\start_windows.ps1
# open http://localhost:8000
./scripts/stop_mac.sh         # data persists in the finally-data volume
```

Pass `--build` (`-Build` on Windows) to rebuild the image and `--no-open` (`-NoOpen`) to skip opening the browser.

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `OPENROUTER_API_KEY` | — | Enables AI chat. Without it, chat replies that it is not configured |
| `MASSIVE_API_KEY` | — | Real market data. Leave empty to use the simulator |
| `LLM_MOCK` | `false` | `true` gives deterministic mock chat responses (used by tests) |
| `DB_PATH` | `db/finally.db` | SQLite file location (`/app/db/finally.db` in Docker) |

## Development

```bash
cd backend
uv sync
uv run pytest                 # backend unit tests
uv run market_data_demo.py    # terminal demo of the price simulator
```

E2E tests (Playwright, run with `LLM_MOCK=true`) live in `test/`.

## Project Structure

```
finally/
├── frontend/    # Next.js app (static export)
├── backend/     # FastAPI uv project
├── planning/    # Spec and agent docs
├── scripts/     # Start/stop scripts
├── test/        # Playwright E2E tests
└── db/          # Local-dev SQLite location
```

## License

See [LICENSE](LICENSE).
