# FinAlly — AI Trading Workstation

FinAlly (Finance Ally) will be a trading terminal for a simulated portfolio. It is designed to stream live market data, let you trade with $10,000 of virtual cash, and include an AI assistant that can analyze your positions and place trades for you. So far, only the market data component is built.

It is the capstone project for an agentic AI coding course and is built entirely by coding agents.

## Status

The project is in progress. The full app cannot be run yet.

| Component | State |
|---|---|
| Market data (simulator, Massive client, price cache, SSE stream) | Complete |
| Portfolio, watchlist and chat APIs, SQLite database | Planned |
| Next.js frontend | Planned |
| Docker image and start/stop scripts | Planned |
| Playwright end-to-end tests | Planned |

## Try the market data demo

You need [uv](https://docs.astral.sh/uv/) and Python 3.12 or later. No API keys are required.

```bash
cd backend
uv sync --extra dev
uv run market_data_demo.py
```

The demo shows simulated prices for 10 tickers updating in your terminal. It runs for 60 seconds, or until you press Ctrl+C.

## Run the tests

From `backend/`:

```bash
uv run --extra dev pytest
uv run --extra dev ruff check .
```

## Planned features

- Watchlist with streaming prices, green/red flashes and sparklines
- Market orders with instant fills and no fees
- Portfolio heatmap, P&L chart and positions table
- AI chat that answers questions, executes trades and manages the watchlist

## Architecture

The finished app will run as a single Docker container on port 8000.

- **Frontend:** Next.js and TypeScript, exported as static files and served by FastAPI
- **Backend:** FastAPI, managed with uv
- **Database:** SQLite, created and seeded on first use
- **Live prices:** Server-Sent Events from `/api/stream/prices`
- **AI:** OpenAI API through LiteLLM, with structured outputs
- **Market data:** built-in simulator by default, or the Massive (Polygon.io) API

## Configuration

These settings are for the full app. Copy `.env.example` to `.env` in the project root and fill in your values. `.env` must not be committed.

| Variable | Required | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | For AI chat | OpenAI API key |
| `MASSIVE_API_KEY` | No | Uses real market data instead of the simulator |
| `LLM_MOCK` | No | Set to `true` for fixed mock chat responses in testing |

## Repository layout

```
finally/
├── backend/     # FastAPI project: market data code, tests and demo
├── planning/    # Specification and agent documentation
└── .env.example # Configuration template
```

## Documentation

- [Project specification](planning/PLAN.md)
- [Market data summary](planning/MARKET_DATA_SUMMARY.md)
- [Backend developer guide](backend/CLAUDE.md)

## License

[MIT](LICENSE)
