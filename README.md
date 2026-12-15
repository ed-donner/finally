# FinAlly — AI Trading Workstation

A trading terminal with live market data, a simulated portfolio and an AI assistant that can analyze positions and execute trades. Built by coding agents as the capstone of an agentic AI coding course.

## Status

Only the market data component (`backend/app/market/`) is built. The API app, database, chat, frontend and Docker setup are still to come. See [planning/PLAN.md](planning/PLAN.md) for the full specification.

## Try the Market Data Demo

Requires [uv](https://docs.astral.sh/uv/).

```bash
cd backend
uv sync --extra dev
uv run market_data_demo.py   # live terminal dashboard
uv run --extra dev pytest    # tests
```

## Planned Stack

- **Frontend:** Next.js (static export), TypeScript, Tailwind CSS
- **Backend:** FastAPI (Python/uv), SQLite, SSE streaming
- **AI:** LiteLLM → OpenRouter (Cerebras)
- **Market data:** built-in simulator, or the Massive API
- **Deployment:** one Docker container, published on `127.0.0.1:8000` only (the app has no login)

## Environment Variables

| Variable | Purpose |
|---|---|
| `OPENROUTER_API_KEY` | Needed for AI chat (planned) |
| `MASSIVE_API_KEY` | Real market data (paid plan); omit to use the simulator |
| `LLM_MOCK` | `true` for mock chat responses (planned) |
| `DB_PATH` | SQLite file location (planned) |

## Review Plugin (optional)

`independent-reviewer` runs a Codex review of all changes since the last commit each time Claude stops, and writes it to `planning/Rview.md`. It needs the `codex` CLI. In Claude Code:

```
/plugin marketplace add ./
/plugin install independent-reviewer@my-tools
```

**Warning:** the hook runs Codex with its sandbox off (`--sandbox danger-full-access`), so it has full access to your machine.

## License

See [LICENSE](LICENSE).
