# FinAlly: AI Trading Workstation

FinAlly (Finance Ally) is a Bloomberg-style trading terminal with an AI copilot. It is designed to stream live prices, let you trade a simulated $10,000 portfolio, and include a chat assistant that can analyze positions and execute trades for you.

It is the capstone project for an agentic AI coding course, built entirely by coding agents.

## Status

| Component | State |
|---|---|
| Market data (simulator, Massive client, price cache, SSE stream) | Complete |
| Database, portfolio and watchlist APIs | Planned |
| Frontend | Planned |
| AI chat | Planned |
| Docker packaging and E2E tests | Planned |

The full app can't be run yet, but you can try the market data demo below.

## Quick Start

Requires [uv](https://docs.astral.sh/uv/). Use Python 3.12 as shown: some locked dependencies have no prebuilt wheels for the newest Python versions.

```bash
cd backend
uv sync --python 3.12 --extra dev
uv run market_data_demo.py        # Live terminal dashboard with simulated prices
uv run --extra dev pytest         # Run the tests
```

## Architecture

The finished app will run as a single Docker container on port 8000:

- **Frontend:** Next.js and TypeScript, exported as static files
- **Backend:** FastAPI, managed with uv
- **Database:** SQLite
- **Live prices:** Server-Sent Events
- **AI:** LiteLLM via OpenRouter, with Cerebras inference

## Configuration

Set these in a `.env` file in the project root. The demo needs none of them.

| Variable | Purpose |
|---|---|
| `OPENROUTER_API_KEY` | Will be required for AI chat |
| `MASSIVE_API_KEY` | Optional. Uses real market data instead of the simulator |
| `LLM_MOCK` | Optional. `true` will return fixed AI responses for testing |

## Project Layout

```
backend/     FastAPI project: market data code and tests
planning/    Project specification and agent documentation
```

See [planning/PLAN.md](planning/PLAN.md) for the full specification and [backend/CLAUDE.md](backend/CLAUDE.md) for the market data API.

## License

See [LICENSE](LICENSE).
