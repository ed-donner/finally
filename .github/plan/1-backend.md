# Plan 1: Database, portfolio and watchlist APIs

See `planning/PLAN.md` sections 7, 8 and 13.

- [ ] FastAPI app with lifespan startup and `/api/health`
- [ ] Schema and seed data
- [ ] Watchlist endpoints with ticker validation
- [ ] Portfolio, trade and history endpoints; each trade is one transaction
- [ ] Track prices for the union of watchlist and open positions
- [ ] Session reference price in the SSE payload
- [ ] Portfolio snapshots every 30 seconds and after each trade
- [ ] Unit tests

**Done when** trades and watchlist changes work through the API and survive a restart.
