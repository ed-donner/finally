# Plan 3: AI chat

See `planning/PLAN.md` sections 9 and 13.3. Depends on Plans 1 and 2.

- [ ] `/api/chat` with structured outputs, using the cerebras skill without blocking the event loop
- [ ] Auto-execute watchlist changes and trades, returning a status for each
- [ ] Deterministic `LLM_MOCK` mode
- [ ] Friendly handling of timeouts, malformed responses and a missing API key
- [ ] Chat panel with loading state and inline action results
- [ ] Unit tests

**Done when** the assistant can trade on request, and the app still works without an API key.
