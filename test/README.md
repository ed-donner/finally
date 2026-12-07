# FinAlly E2E tests (Playwright)

Run from the host against the app container (LLM mock mode is required for the chat specs):

```bash
LLM_MOCK=true docker compose up -d --build   # from the repo root
cd test
npm install
npx playwright install chromium              # first time only
npx playwright test                          # all specs
npx playwright test tests/api                # API contract specs only
```

Set `BASE_URL` to target something other than `http://localhost:8000`.

- `tests/api/` — REST/SSE contract checks (PLAN §6, §8) using Playwright's `request` fixture.
- `tests/ui/` — browser scenarios from PLAN §12. Selectors (`data-testid`) are centralized in `tests/support/ui.ts`.

Tests run serially (one shared SQLite user) and don't assume a fresh database: they read current
cash/positions first and assert deltas, and re-add any default ticker they remove.
