# FinAlly — AI Trading Workstation

An AI-powered trading workstation with a Bloomberg-terminal look. It streams live (simulated) market prices, lets you trade a $10,000 virtual portfolio, and has an LLM chat assistant that can analyse your positions and place trades for you.

Capstone project for an agentic AI coding course, built entirely by coding agents.

> **Status:** planning. The specification is complete; implementation has not started yet.

## Features

- Live price streaming over SSE, with green/red price flashes and sparklines
- Market orders with instant fills, no fees, fractional shares
- Portfolio heatmap, P&L chart and positions table
- AI chat (LiteLLM → OpenRouter → Cerebras) that executes trades and manages the watchlist
- Built-in market simulator by default; optional real data via the Massive (Polygon.io) API

## Tech Stack

| Layer    | Choice                                                             |
| -------- | ------------------------------------------------------------------ |
| Frontend | Next.js + TypeScript (static export), Tailwind, Lightweight Charts |
| Backend  | FastAPI (Python, managed with `uv`)                                |
| Database | SQLite                                                             |
| Delivery | One Docker container, one port (8000)                              |

## Quick Start

```bash
cp .env.example .env          # add OPENROUTER_API_KEY for chat (optional)
./scripts/start_mac.sh        # Windows: .\scripts\start_windows.ps1
```

Then open http://localhost:8000. Stop with `scripts/stop_mac.sh` (or `stop_windows.ps1`); your data stays in the `finally-data` Docker volume.

Set `LLM_MOCK=true` in `.env` for deterministic chat responses without an API key.

## Project Layout

```
frontend/   Next.js app
backend/    FastAPI app (uv project)
planning/   Specification and agent docs
scripts/    Start/stop scripts
test/       Playwright E2E tests
db/         Local-dev SQLite file (gitignored)
```

## Documentation

- [`planning/PLAN.md`](planning/PLAN.md): the full specification and API contract
- [`planning/REVIEW.md`](planning/REVIEW.md): latest review of the plan
- [`planning/PROMPTS.md`](planning/PROMPTS.md): the prompts used to build the project
