# Plan 4: Docker and E2E tests

See `planning/PLAN.md` sections 11, 12 and 13.3. Depends on Plans 1 to 3.

- [ ] Multi-stage Dockerfile
- [ ] Start and stop scripts for macOS/Linux and Windows
- [ ] Playwright tests for the key scenarios, with `LLM_MOCK=true`
- [ ] Add the E2E tests to `.github/workflows/ci.yml`

**Done when** one command starts the app, data survives a restart, and the E2E tests pass.
