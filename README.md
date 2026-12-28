# FinAlly — AI Trading Workstation

A Bloomberg-style trading terminal with an AI copilot: live streaming prices, a simulated $10,000 portfolio, and a chat assistant that can analyze positions and place trades. Built by coding agents as the capstone of an agentic AI coding course.

> **Status:** in progress. Only the market data component (`backend/app/market/`) is built so far. The API, database, frontend, AI chat and Docker setup are specified in [planning/PLAN.md](planning/PLAN.md).

## Quick Start

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+.

Run the market simulator as a live terminal dashboard:

```bash
cd backend
uv sync
uv run market_data_demo.py
```

Run the tests and linter:

```bash
cd backend
uv sync --extra dev
uv run pytest
uv run ruff check .
```

## Planned Architecture

A single Docker container serving everything on port 8000:

| Layer | Technology |
|---|---|
| Frontend | Next.js, TypeScript, Tailwind (static export) |
| Backend | FastAPI, managed with `uv` |
| Live prices | Server-Sent Events, from a built-in simulator or the Massive (Polygon.io) API |
| Database | SQLite |
| AI chat | LiteLLM → OpenRouter (Cerebras) |

## Configuration

Set these in a `.env` file in the project root (gitignored). None are needed for the demo above.

| Variable | Purpose |
|---|---|
| `OPENROUTER_API_KEY` | Enables AI chat (planned) |
| `MASSIVE_API_KEY` | Uses real market data; leave unset for the simulator |
| `LLM_MOCK` | `true` returns fixed AI responses for testing (planned) |

## Project Layout

- `backend/` — Python backend ([details](backend/README.md))
- `planning/` — project spec and [market data summary](planning/MARKET_DATA_SUMMARY.md)
- `independent-reviewer/` — Claude Code plugin that runs a Codex review when a session stops

## License

[MIT](LICENSE)
