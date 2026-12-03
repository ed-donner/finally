# PLAN.md Review — 2026-11-29

Scope: `planning/PLAN.md` (working tree, uncommitted), plus the pending changes to `README.md`, `planning/PROMPTS.md` (new), `.claude/agents/` (change-reviewer.md deleted, `.bak` copy, new reviewer.md), and relevant repo config (`.gitignore`, `.claude/settings.json`, cerebras skill).

Overall, the rewrite is a big step up. The Section 8 contract is precise, the trade rules are concrete, and the failure modes (startup order, LLM fallback, chart de-duplication, buffer caps) are well thought through. The issues below are mostly the remaining gaps that could send an implementing agent the wrong way.

## High priority

1. **The Definition of Done cannot be met as written (PLAN.md:658 vs :139, :150, :152).** It says a clean-machine run of `start_mac.sh` gives "a working mocked chat trade". But the start script copies `.env.example` (which has `LLM_MOCK=false` and no key), so chat runs in degraded fallback mode and no trade happens. Pick one of these:
   - change the DoD to "a working chat trade, mocked (`LLM_MOCK=true`) or real with a key"; or
   - have the start scripts accept a `--mock` flag.

2. **A synchronous LiteLLM call would freeze SSE (PLAN.md:422, :475; cerebras skill).** The skill's snippet uses the synchronous `litellm.completion`. If an agent calls it inside an `async def` route, the event loop blocks for up to 30 s, which stalls every SSE stream and the snapshot task. The plan should say to use `litellm.acompletion` (or a sync `def` route / `run_in_threadpool`) and pass `timeout=30`.

3. **The container must listen on 0.0.0.0 (PLAN.md:551, :566).** The plan stresses binding to `127.0.0.1`, so an agent could easily write `uvicorn --host 127.0.0.1` in the Dockerfile CMD. The published port would then be unreachable. State it explicitly: "CMD: `uvicorn ... --host 0.0.0.0 --port 8000`. The 127.0.0.1 restriction comes from the `docker run -p` mapping, not from uvicorn."

4. **The fallback-reply marker is left as an either/or that leaks into the contract (PLAN.md:476 vs :276, :399, :403).** "A flag inside `actions`, or a fixed content prefix" leaves agents to choose. A flag inside `actions` would also break the contract that `actions` is an array of action results, which the frontend renders. Recommendation: use a fixed content prefix/constant, or add a separate `is_fallback` DB column that isn't exposed in the API. Also say whether the *user* message paired with a fallback is still sent to the LLM. Keeping it produces two consecutive user turns, which is fine, but say so.

## Medium priority

5. **The LLM's message is written before execution, so it can claim false success (PLAN.md:391, :422–426).** The example content "Done — bought 5 NVDA at $875.20" is impossible: the message is generated in the same call, before the trade runs and before the price is known. Have the system prompt tell the LLM to phrase trades as intent ("Placing an order for 5 NVDA"), and treat the inline action results as the source of truth. Update the example to match.

6. **`previous_price` / `direction` for tickers that don't move in a tick are undefined (PLAN.md:183, :201, :332).** Only about a third of tickers move each tick. For the rest, it's unclear whether `previous_price` stays at its old value (so `direction` keeps saying "up"/"down" forever) or becomes equal to `price` ("flat"). It's also unclear whether `timestamp` advances. Specify one behaviour. Suggestion: unmoved tickers keep their previous `previous_price` and `timestamp`. This also matters for the main chart, which should only call `series.update()` when `timestamp` changes.

7. **The SSE payload contains tickers that aren't on the watchlist (PLAN.md:167, :504).** Held but unwatched tickers stay in the stream. Say that the watchlist panel lists rows from `/api/watchlist` and only *reads* prices from SSE. Otherwise a frontend agent will render every SSE key as a watchlist row.

8. **Mock-mode matching is under-specified (PLAN.md:487–495).** State that patterns are anchored full-message regexes (e.g. `^\s*buy\s+(\d+(\.\d+)?)\s+([A-Za-z.]+)\s*$`, case-insensitive), that fractional quantities are allowed, and that `<TICKER>` in the reply is the normalised uppercase symbol. Without anchoring, "please don't buy 5 AAPL" triggers a trade.

9. **The order of validation checks determines the error text (PLAN.md:288–292, :394, :634).** A sell of a ticker that is neither held nor watched fails with "No price available", not "Insufficient shares". The E2E scenario "sell for a ticker not held" should either use a watched ticker or assert only `status: failed`. Define the check order (normalise → regex → price → quantity → cash/shares) and the exact error strings (`Insufficient cash: need $X, have $Y`, `Insufficient shares: hold N`) so tests can assert on them.

10. **The SSE resilience E2E test has no mechanism (PLAN.md:637).** A Playwright container can't easily restart the app container. Suggest: use `page.context().setOffline(true/false)` or `page.route('/api/stream/prices', r => r.abort())`, then assert that the status dot goes yellow/red and back to green.

## Low priority / nits

11. **`.gitignore` doesn't match the plan (PLAN.md:105).** It has no entry for `db/finally.db` (or `db/*.db`), and none for `frontend/node_modules`, `.next/` or `out/`. `db/.gitkeep` doesn't exist yet either. Fine for the planning stage, but add these to Build Order step 1 so the first agent doesn't commit a database file.
12. **"A browser opens" (PLAN.md:15) vs "Optionally opens the browser" (PLAN.md:576).** A plain `docker run` can't open a browser. Reword line 15.
13. **Massive startup and rate-limit interaction (PLAN.md:171, :167, :193).** The startup seed, plus one fetch per add (an LLM can add several tickers in one turn), counts against the free tier's 5 calls/min. Also, the plan doesn't say what happens if the startup fetch fails. Low priority because Massive is a stretch goal.
14. **`GET /api/watchlist` nullable prices (PLAN.md:375).** Given the add-before-return and startup-seed guarantees, `null` should never happen in simulator mode. Say so, so the frontend treats `null` as a rare edge case rather than a normal loading state.
15. **SQLite + `BEGIN IMMEDIATE` (PLAN.md:293).** Python's `sqlite3` manages transactions implicitly. Note that the connection needs `isolation_level=None` (or `autocommit=True` on 3.12) to issue `BEGIN IMMEDIATE` manually.
16. **Strict schema via Pydantic (PLAN.md:444).** The skill passes a Pydantic model as `response_format`. To get `additionalProperties: false` on every object, the models need `model_config = ConfigDict(extra="forbid")`. Worth one line.
17. **`docker-compose.test.yml` env (PLAN.md:621).** Set `LLM_MOCK=true` inline under `environment:` rather than via `env_file: ../.env`. `.env` may not exist in CI.
18. **Scripts' working directory (PLAN.md:152).** "Run from the project root": the scripts should `cd` to their own parent directory first, so they work when invoked from anywhere.

## Pending non-PLAN changes

- **README.md**: good. The links resolve and nothing conflicts with PLAN.md.
- **planning/PROMPTS.md**:
  - Items 6–8 refer to an existing `planning/REVIEW.md` being "replaced" and its "high- and medium-priority fixes" applied, but no REVIEW.md exists in the working tree or git history. Either commit the review that was used, or note that it was discarded.
  - The header says the prompts were used "to build FinAlly", but so far they are planning prompts only. That's fine, but keep it as an append-only log.
- **.claude/agents**:
  - `change-reviewer.md` was deleted but left as an untracked `change-reviewer.md.bak`. Remove the `.bak` file or gitignore it, so it isn't committed by accident.
  - New `reviewer.md` has a typo in its description ("compehensive").
  - Its instruction to "write feedback to planning/REVIEW.md" doesn't say whether to append or replace.
- **.claude/settings.json (committed earlier)**: a `Stop` hook runs an agent review after *every* turn and appends to `planning/REVIEW.md`. Combined with the reviewer agent and PROMPTS item 6 ("replace the review file"), this will:
  - keep growing REVIEW.md with duplicate reviews;
  - add cost and latency to every turn.

  Consider removing the hook now that a dedicated reviewer agent exists.
