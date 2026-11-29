# FinAlly E2E Tests

Playwright end-to-end tests covering the PLAN.md §12 scenarios plus an API contract spec (§8, §9 mock mode).

```
test/
├── docker-compose.test.yml   # finally app (repo Dockerfile, LLM_MOCK=true, tmpfs DB) + Playwright runner
├── playwright.config.ts      # baseURL from BASE_URL (default http://localhost:8000)
└── e2e/
    ├── helpers.ts            # shared selectors (data-testid, TEAM.md Contract 5) and API helpers
    ├── 01-fresh-start.spec.ts
    ├── 02-watchlist.spec.ts
    ├── 03-trading.spec.ts
    ├── 04-portfolio-viz.spec.ts
    ├── 05-chat.spec.ts
    └── 06-api.spec.ts
```

## Run in Docker (recommended, fresh DB every run)

From the repo root:

```bash
docker compose -f test/docker-compose.test.yml up --build --abort-on-container-exit --exit-code-from playwright
docker compose -f test/docker-compose.test.yml down -v   # clean up
```

The HTML report is written to `test/playwright-report/` (open with `cd test && npx playwright show-report`).

## Run locally against a running app

Start the app with mock LLM, e.g. from `backend/` (with the frontend built into `backend/static`):

```bash
LLM_MOCK=true DB_PATH=/tmp/finally-e2e.db uv run uvicorn app.main:app --port 8000
```

or `docker run --rm -p 8000:8000 -e LLM_MOCK=true finally`. Then:

```bash
cd test
npm install
npx playwright install chromium
npx playwright test                       # BASE_URL defaults to http://localhost:8000
BASE_URL=http://localhost:9000 npx playwright test
npx playwright test e2e/06-api.spec.ts    # just the API contract
```

## Notes

- The app must run with `LLM_MOCK=true`; chat specs assert the exact mock strings from PLAN §9.
- Tests run serially in one worker against one shared database. They use relative assertions
  (cash goes down/up, quantity changes by N) so they tolerate leftover state; only the fresh-start
  spec checks absolute `$10,000` and it falls back to comparing with `/api/portfolio` if the DB isn't fresh.
- UI selectors rely on the `data-testid` hooks listed in `planning/TEAM.md` (Contract 5).
