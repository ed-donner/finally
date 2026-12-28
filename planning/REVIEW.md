# FinAlly — Project Plan Review

## Executive summary

The plan establishes a clear product vision and a sensible architecture for a single-user, simulated trading workstation. Its biggest weakness is that **it describes features in considerably more detail than the contracts between those features**.

Independent coding agents could each produce reasonable implementations that fail when integrated, particularly around trade execution, market data consumption, portfolio valuation, and AI actions.

The review below treats the market data component as already implemented. Findings concerning market data focus on integration requirements and discrepancies in the specification that downstream builders need resolved.

| Severity | Findings | Impact |
|---|---:|---|
| Critical | 6 | Potential data corruption, failed integration, or blocked development |
| High | 12 | Incorrect behavior or substantial integration rework |
| Medium | 12 | Inconsistent behavior, unreliable testing, or operational problems |
| Low | 5 | Maintainability issues and avoidable ambiguity |

---

# Critical

## C1. No authoritative API contracts

**Sections:** §4, §6, §8, §9, §10

The API section lists endpoints and brief descriptions, but provides almost no response schemas. Frontend and backend agents will have to independently invent compatible data structures.

For example, `/api/portfolio` leaves all of these unanswered:

- Are positions returned as an array or a ticker-keyed object?
- Are monetary values numbers or decimal strings?
- Are calculated fields supplied by the backend?
- What happens when a price is unavailable?
- How are validation errors represented?
- Are timestamps ISO strings or Unix timestamps?

The SSE event format and chat execution results have the same problem.

**Suggested fix:** Create `planning/API.md` before parallel development begins. Define every request, response, SSE payload, HTTP status code, error envelope, nullable field, timestamp format, and numeric convention. Include successful and unsuccessful examples.

Designate the backend's generated OpenAPI schema as the authoritative REST contract and check frontend types against it.

---

## C2. Trade execution lacks atomicity and concurrency requirements

**Sections:** §2, §7, §8, §9

A trade requires several related operations:

1. Read cash and holdings.
2. Obtain an execution price.
3. Validate the order.
4. Update cash.
5. Update positions.
6. Insert trade history.
7. Record a portfolio snapshot.

The plan never requires these operations to be atomic.

Two simultaneous requests could both validate against the same cash balance and overspend it. A failed database write could leave cash deducted without a corresponding position or trade record. Single-user operation does not eliminate concurrency from multiple tabs, rapid clicks, or AI requests.

**Suggested fix:** Require a shared backend trade execution service used by both manual and AI trades.

Specify that each trade must:

- Capture one immutable execution quote.
- Perform balance and holdings validation inside a serialized SQLite write transaction.
- Commit all related database changes together.
- Roll back entirely on failure.
- Return the committed execution result.

Add concurrent-order and transaction-rollback tests.

---

## C3. Removing a held ticker can break portfolio valuation

**Sections:** §2, §6, §7, §8, §10

The market data specification equates the set of known tickers with the watchlist. Users can independently hold positions and remove watchlist entries.

Consider this sequence:

1. Buy AAPL.
2. Remove AAPL from the watchlist.
3. Continue holding AAPL.

If subscriptions follow the watchlist exclusively, the portfolio may lose the current price of an owned position. This affects unrealized P&L, total value, snapshots, AI context, and subsequent sells.

The same issue arises when buying a ticker outside the watchlist.

**Suggested fix:** Define the required market data universe as:

```text
tracked_tickers = watchlist_tickers ∪ held_position_tickers
```

Keep watchlist membership independent of ownership. Only unsubscribe when a ticker is neither watched nor held.

Document how the existing market data component supports dynamic subscriptions and assign any necessary adapter work to the backend integration agent.

---

## C4. Financial arithmetic and accounting rules are underspecified

**Sections:** §2, §7, §8, §10, §12

The schema stores cash, prices, quantities, and average costs as SQLite `REAL` values. Fractional trading makes floating-point discrepancies especially likely.

The plan also omits precise accounting rules for:

- Weighted average acquisition cost.
- Partial sales.
- Full liquidation.
- Repurchasing previously sold positions.
- Quantity precision.
- Monetary rounding.
- Residual fractional holdings.
- Realized versus unrealized P&L.

Different agents could implement different calculations and still believe they satisfy the plan.

**Suggested fix:** Add an explicit accounting specification. Use fixed-point integers with documented scales or decimal arithmetic with an exact persistence representation.

Define at least these formulas:

```text
New average cost =
    (old quantity × old average cost + purchased quantity × fill price)
    / new quantity

Market value = quantity × current price

Unrealized P&L = quantity × (current price − average cost)

Portfolio equity = cash + sum(position market values)

Total P&L = portfolio equity − initial cash
```

Specify that partial sales preserve average cost, full liquidation removes the position, and realized gains or losses are reflected in cash.

Define rounding at execution and display boundaries, supported precision, and exact validation rules.

---

## C5. The required LLM dependency is an unverified build prerequisite

**Sections:** §3, §5, §9

The plan mandates both an `openai-inference` skill and the exact model identifier `openai/gpt-6-luna`.

It does not establish that:

- The assigned coding agent has access to that skill.
- The model identifier is available to the intended account.
- The selected LiteLLM version supports that identifier.
- The combination supports the required structured-output schema.

The document also assumes an API key already exists, despite positioning the application as a distributable course project.

These are unresolved prerequisites that could block the AI implementation. Their availability cannot be established from the supplied plan.

**Suggested fix:** Make verification of the skill, model, credentials, and structured-output compatibility an explicit prerequisite for the AI agent. Record the verified configuration in `planning/LLM.md`.

Make the model configurable through `LLM_MODEL`, retain the intended model as the default once verified, and document an approved fallback if unavailable. Keep mock-mode development independent of live credentials.

---

## C6. No integration contract for the already-built market data component

**Sections:** §3, §4, §6, §8, §12

Section 6 describes market data behavior conceptually, but downstream agents need the actual interface of the completed implementation.

Missing integration details include:

- Python import paths and factories.
- Constructor parameters.
- Startup and shutdown methods.
- Synchronous versus asynchronous methods.
- Quote and cache data structures.
- Subscription management.
- Timestamp types and units.
- Unknown-ticker behavior.
- Error propagation.
- Cache concurrency guarantees.

A backend agent could unnecessarily reproduce existing functionality or build an incompatible wrapper.

**Suggested fix:** Document the existing implementation in `planning/MARKET_DATA.md`, including a minimal working integration example. Explicitly instruct agents to consume the existing component and identify any discrepancies between its actual behavior and §6.

Treat changes to the existing market data interface as coordinated changes requiring downstream contract updates.

---

# High

## H1. AI execution results cannot be communicated as described

**Sections:** §9

The proposed flow makes one LLM call, parses its response, executes actions, and returns the result.

The plan then says that failed trade validation is included in the chat response so the LLM can inform the user. The LLM has already completed its response before execution takes place.

It could say “I bought 10 shares of AAPL” when the backend subsequently rejects the order.

**Suggested fix:** Separate proposed actions from execution results.

Have the LLM produce conversational text and proposed actions. The backend executes them and returns authoritative results that the frontend renders inline.

Require the model to avoid claiming execution success before execution. If a conversational explanation of the actual outcome is required, specify a second, action-disabled LLM call.

---

## H2. AI action ordering and partial failure semantics are undefined

**Sections:** §8, §9

The structured response contains separate arrays for trades and watchlist changes. It cannot express an arbitrary sequence across both categories.

For example:

> Sell my AAPL and use the proceeds to buy MSFT.

The buy depends on the sale succeeding. The plan does not specify whether failed actions stop execution, whether successful actions are rolled back, or how dependent operations are handled.

**Suggested fix:** Define an ordered, discriminated `actions` array and an explicit execution policy.

A simple initial policy would be sequential execution, one transaction per action, stopping on the first failure, with remaining actions marked `skipped`. Return and persist a result for every action.

---

## H3. AI action authorization is ambiguous

**Sections:** §2, §9

The system prompt encourages the assistant to suggest trades, execute requested or agreed trades, and proactively manage the watchlist. Every action emitted by the LLM is automatically executed.

This leaves unclear whether the following should cause mutations:

- “Would buying NVDA be a good idea?”
- “What would happen if I sold everything?”
- “Show me a possible rebalancing strategy.”
- “Yes,” following an ambiguous earlier exchange.

The structured schema has no distinction between a recommendation and an authorized action.

**Suggested fix:** Define explicit behavioral rules that preserve the intended confirmation-free experience:

- Analysis, hypothetical questions, and recommendations produce no trade actions.
- Explicit execution instructions may produce actions.
- Agreement must refer to a specific, identifiable proposal.
- Ambiguous requests require clarification.
- Define precisely whether unsolicited watchlist mutations are permitted.

Add mock and live-model evaluation cases covering these distinctions.

---

## H4. No protection against duplicate trade execution

**Sections:** §2, §8, §9, §10

A successful trade can be submitted twice through double-clicks, client retries, repeated chat submissions, or a network failure after the database commit.

A loading indicator alone cannot guarantee exactly-once effects.

**Suggested fix:** Require client-generated idempotency keys for trade and chat submissions. Persist processed request identifiers and their committed results.

Repeated requests with the same identifier and payload should return the original result. Reject reuse of an identifier with a different payload.

For chat, associate each executed action with its originating request and action index.

---

## H5. Missing, stale, and invalid quote behavior is undefined

**Sections:** §2, §6, §8, §9

“Instant fill at current price” assumes that an executable price always exists.

Potential failures include:

- A newly added ticker has no cached price.
- The market data provider is unavailable.
- The simulator is still starting.
- A quote is stale or delayed.
- A user enters an invalid ticker.
- The cache contains zero, negative, or non-finite values.

The plan provides no rules for trading or valuation during these conditions.

**Suggested fix:** Define source-aware quote availability and freshness rules. Reject trades without a valid executable price using a documented error code.

Define how unavailable prices appear in the watchlist, portfolio, AI context, and snapshots. Never silently value a held position at zero or use an undocumented fallback price.

---

## H6. Daily percentage change cannot be calculated from the specified data

**Sections:** §6, §10

The watchlist requires daily percentage change, but the cache provides only the latest and previous prices.

The previous tick is insufficient to calculate daily performance. A page-load baseline also does not represent daily change.

**Suggested fix:** Determine whether the existing market data component exposes a previous closing price or equivalent reference.

If available, define:

```text
Daily change % = (current price − previous close) / previous close × 100
```

Otherwise, change the requirement to session change, label it accurately, and specify when its baseline resets.

---

## H7. Live portfolio synchronization is unspecified

**Sections:** §6, §8, §10

The only SSE endpoint streams prices. It does not communicate changes to cash, holdings, average costs, watchlist membership, or chat actions.

The plan requires a live portfolio header, positions table, heatmap, and charts, but never establishes how they stay consistent.

**Suggested fix:** Define a frontend synchronization strategy:

- Fetch portfolio and watchlist state on initial load.
- Maintain a shared collection of latest quotes.
- Derive live valuations from the authoritative position quantities, costs, cash, and current quotes.
- Refresh affected backend state after every successful manual or AI action.
- Reconcile state after reconnecting.
- Specify cross-tab behavior or explicitly exclude it from the initial release.

Document which calculations are authoritative on the backend and which are frontend display calculations.

---

## H8. Database and background-task initialization conflict

**Sections:** §3, §4, §6, §7, §11

The plan alternates between initialization on startup and initialization on the first request.

Background services need database state before the first request to determine the initial watchlist, held positions, and snapshot values.

Concurrent first requests could also race during initialization.

**Suggested fix:** Use an explicit FastAPI application lifespan sequence:

1. Resolve the database path.
2. Initialize or migrate the schema.
3. Seed missing initial data transactionally.
4. Load watched and held tickers.
5. Start the existing market data component.
6. Start the snapshot scheduler.
7. Mark the application ready.

Specify orderly cancellation and cleanup on shutdown. Require one application worker for the initial architecture to avoid duplicate in-memory feeds and schedulers.

---

## H9. The database volume mapping is contradictory

**Sections:** §3, §4, §7, §11

The example uses a named Docker volume:

```bash
-v finally-data:/app/db
```

The subsequent text claims the repository's `db/` directory maps to `/app/db`.

These describe different storage configurations. Developers may inspect the repository directory, find it empty, and conclude persistence is broken.

There is also potential confusion between `backend/db/` for schema code and the runtime database directory.

**Suggested fix:** Select one default persistence strategy. For example:

- Docker runtime uses `finally-data:/app/db`.
- Native development uses `<repository>/db/finally.db`.
- Backend database code remains under `backend/db/`.
- `DATABASE_PATH` controls the runtime location explicitly.

Document bind mounts as an optional alternative if needed.

---

## H10. SSE delivery semantics are incomplete

**Sections:** §6, §8, §10, §12

The plan says that the server sends events approximately every 500 milliseconds, while the external provider may poll at intervals of 15 seconds.

It is unclear whether unchanged quotes are repeatedly transmitted, how initial state is delivered, and whether the frontend should append duplicate chart points or restart price flashes.

Other missing details include:

- Individual events versus batched updates.
- Event names and JSON shape.
- Heartbeats.
- Reconnection and resynchronization.
- Timestamp ordering.
- Handling newly subscribed tickers.

**Suggested fix:** Define the SSE protocol against the existing component's capabilities. Specify an initial full snapshot, subsequent updates, heartbeat behavior, quote timestamps, and reconnection semantics.

Require clients to distinguish a newly observed quote from retransmission of an existing quote.

---

## H11. No credential-free first-launch behavior

**Sections:** §2, §5, §9, §11

First launch promises an immediately usable terminal and AI panel. The Docker command requires an `.env` file, while the OpenAI key is described as required and mock mode defaults to false.

A fresh checkout may have neither an `.env` file nor credentials.

**Suggested fix:** Define an explicit configuration matrix.

| Configuration | Expected behavior |
|---|---|
| No Massive key | Simulator |
| Valid Massive configuration | External market data |
| `LLM_MOCK=true` | Mock chat, no OpenAI key required |
| OpenAI key present, mock disabled | Live AI chat |
| OpenAI key absent, mock disabled | Application starts with chat visibly unavailable |

Ensure startup scripts handle a missing `.env` file gracefully. If the course requires an immediately functional assistant, explicitly select mock mode for credential-free launches.

---

## H12. Unauthenticated deployment exposes account state and paid AI access

**Sections:** §1, §2, §3, §5, §11

The application is designed around one shared, unauthenticated account. The Docker example publishes port 8000 without restricting it to localhost, and the plan mentions optional cloud deployment.

Any client able to reach the application could potentially alter the shared portfolio, read chat history, or initiate calls using the configured AI credentials.

Simulated funds limit financial consequences, but API usage and conversation privacy remain relevant.

**Suggested fix:** Define the initial release as a local-only application and publish the Docker port on loopback:

```bash
-p 127.0.0.1:8000:8000
```

Keep credentials exclusively on the backend, exclude `.env` files from the Docker build context, and avoid logging secrets.

Make authentication, access controls, usage limits, and a persistent-storage strategy explicit prerequisites for shared or public deployment.

---

# Medium

## M1. Portfolio history lacks a lifecycle and retrieval policy

**Sections:** §7, §8, §10, §12

Snapshots are recorded every 30 seconds and after each trade, but the plan does not define:

- Initial snapshot creation.
- Recording when quotes are unavailable.
- History sorting.
- Retrieval limits.
- Retention or downsampling.
- Chart refresh frequency.
- Treatment of duplicate timestamps.

A continuously running instance generates approximately 1.05 million scheduled snapshots per year.

**Suggested fix:** Seed an initial $10,000 snapshot, specify valuation requirements, add timestamp indexing, and define bounded history queries with optional time ranges and sampling intervals.

Specify how the frontend receives new history points.

---

## M2. Main chart history is undefined

**Sections:** §2, §6, §8, §10

Sparklines explicitly accumulate data since page load. The main chart has no corresponding history source or time range.

There is no historical ticker-price endpoint.

**Suggested fix:** Define the initial main chart as a larger view of the same session-local price history used for sparklines, or add a historical-price API requirement.

Specify behavior for newly added symbols, page refreshes, ticker selection, and empty histories.

---

## M3. Frontend price history is unbounded

**Sections:** §2, §6, §10

At two updates per second, ten tickers can generate 1,728,000 price observations over a 24-hour session.

Keeping every observation indefinitely could degrade chart rendering and browser memory usage.

**Suggested fix:** Specify bounded per-ticker buffers, chart sampling intervals, and render throttling. For example, retain 15 minutes of raw observations and downsample older points if longer session history is required.

---

## M4. Ticker validation and normalization are undefined

**Sections:** §6, §7, §8, §9, §10

Manual input and AI-generated actions may supply lowercase symbols, surrounding whitespace, duplicate entries, unsupported symbols, or provider-specific ticker formats.

The simulator and external provider may also support different symbol universes.

**Suggested fix:** Establish a shared backend ticker normalization and validation policy based on the existing market data implementation. Specify supported symbols, canonical casing, duplicate-add behavior, unknown-ticker responses, and removal of nonexistent entries.

Require manual and AI actions to use the same validation service.

---

## M5. Quantity validation and trading constraints are incomplete

**Sections:** §2, §7, §8, §9, §12

The specification requires sufficient cash and sufficient shares but omits basic constraints on submitted quantities.

**Suggested fix:** Explicitly require:

- Positive, finite quantities.
- A defined maximum fractional precision.
- A defined maximum order size.
- No short selling.
- No borrowing or negative cash.
- No acceptance of zero-value orders after rounding.
- Strict side validation.

Document whether supported quantities are submitted as decimal strings or JSON numbers.

---

## M6. External provider polling assumptions need reconciliation

**Sections:** §5, §6

The plan associates a five-calls-per-minute budget with a 15-second polling interval. That schedule permits four polling cycles per minute, but the actual number of requests depends on whether the existing implementation can retrieve all tracked tickers within each cycle.

The plan also describes configurable intervals without documenting the configuration mechanism.

**Suggested fix:** Document the existing client's actual request strategy, batching behavior, supported configurations, rate-limit handling, and backoff policy.

Ensure downstream code does not independently initiate extra provider requests for watchlist additions or trades without accounting for the request budget.

---

## M7. Chat persistence has no frontend retrieval contract

**Sections:** §7, §8, §9, §10

Chat messages are stored and loaded into the LLM context, but the API exposes only `POST /api/chat`.

After a page refresh, the assistant may remember a conversation that the user can no longer see.

**Suggested fix:** Add a paginated `GET /api/chat/history` endpoint or explicitly define chat as visually session-only.

Specify ordering, history limits, storage of failed actions, and whether users can clear conversation history.

---

## M8. LLM error handling and context limits are missing

**Sections:** §5, §9, §12

The plan does not specify runtime behavior for:

- Authentication failures.
- Provider timeouts.
- Rate limits.
- Malformed or incomplete structured output.
- Model refusals.
- Oversized conversation histories.
- Concurrent chat submissions.

“Recent conversation history” has no defined limit.

**Suggested fix:** Define timeouts, bounded retry behavior, context limits, strict response validation, and user-facing errors. Never execute actions from an invalid or incomplete response.

Serialize chat requests for the single conversation or define explicit ordering semantics.

---

## M9. Database initialization does not cover schema upgrades

**Sections:** §4, §7, §11

The directory structure mentions migration logic, while the database section focuses on creating missing tables and seeding a fresh database.

Existing Docker volumes will survive rebuilds. Creating missing tables does not update an existing table when columns or constraints change.

The schema also omits foreign keys, several integrity constraints, and useful indexes.

**Suggested fix:** Introduce lightweight versioned migrations using a schema version table or SQLite's `user_version`.

Define required `NOT NULL`, `CHECK`, uniqueness, and foreign-key constraints, along with indexes for time-ordered history queries. Never reseed deliberately removed watchlist entries during ordinary startup.

---

## M10. Docker build and static serving details are incomplete

**Sections:** §3, §4, §11

The multi-stage outline leaves several implementation choices unresolved:

- Backend working directory and Python import path.
- How the `uv` environment is activated.
- Application import target.
- Container host binding.
- Exact static export destination.
- Static routing precedence.
- Dependency lockfile enforcement.
- Docker build exclusions.

An incorrectly mounted static-file catch-all could intercept API requests.

**Suggested fix:** Specify the application entry point, directory layout inside the image, single-worker startup command, and exact static export copy path.

Register API routes before the static catch-all. Require committed lockfiles, reproducible dependency installation, and a `.dockerignore` covering secrets, runtime databases, virtual environments, and dependency directories.

---

## M11. Test isolation and determinism are insufficient

**Sections:** §5, §6, §9, §12

Mocking the LLM makes AI responses deterministic, but simulated market prices remain random.

Tests checking exact cash balances, P&L values, heatmap colors, and trade prices may intermittently fail. Persistent test databases could also cause one scenario to affect another.

**Suggested fix:** Define a repeatable test environment with:

- A controlled price feed, seeded simulator, or existing market data test fixture.
- An isolated database or volume per test run.
- Explicit test reset and cleanup behavior.
- Fixed mock chat inputs and corresponding structured responses.
- Readiness checks before Playwright begins.
- Assertions based on recorded fill prices where appropriate.

Ensure test infrastructure never mounts the user's normal database volume or requires production credentials.

---

## M12. No agent ownership or integration sequence

**Sections:** §1, §4, §12

The plan says agents coordinate through `planning/`, but does not assign responsibility for shared files, contracts, dependencies, or integration acceptance.

Multiple agents may independently edit shared application entry points, dependency manifests, or database initialization logic.

**Suggested fix:** Add `planning/AGENTS.md` defining:

- Component ownership and writable directories.
- Shared-file ownership.
- Contract approval and change procedures.
- Development dependencies.
- Integration checkpoints.
- Required test commands.
- Definition of done for each component.

Assign one integration owner for the FastAPI application lifecycle, Docker image, and final end-to-end verification.

---

# Low

## L1. Portfolio heatmap semantics are ambiguous

**Sections:** §2, §10

“Position weight” could mean weight relative to invested assets or total equity including cash. P&L coloring could reflect absolute gains, percentage returns, or daily performance.

**Suggested fix:** Specify that tile area represents position market value relative to total invested assets, and color represents unrealized percentage return. Define neutral colors and empty-portfolio behavior.

---

## L2. Connection status conflates transport and market data health

**Sections:** §2, §6, §10

An SSE connection can remain open while the upstream price source is unavailable or stale. The green indicator could therefore imply that prices are current when they are not.

**Suggested fix:** Define separate transport and quote-freshness states. Specify thresholds and what the header displays during upstream failures or delayed data.

---

## L3. Charting library guidance is internally inconsistent

**Section:** §10

The plan prefers canvas-based charting while suggesting libraries with different rendering approaches. It also leaves the treemap implementation unspecified.

**Suggested fix:** Either select libraries explicitly or define chart performance and functionality requirements and let the frontend agent choose compatible implementations.

Include static-export compatibility and browser-only initialization in acceptance criteria.

---

## L4. Schema description contradicts the user profile definition

**Section:** §7

The text says all tables contain a `user_id` column, but `users_profile` uses `id` instead.

The claim that future multi-user support will require no schema migration is also stronger than the documented design establishes.

**Suggested fix:** State that `users_profile.id` identifies the user and that user-owned records reference it through `user_id`. Describe the schema as providing a foundation for future multi-user support.

---

## L5. First-launch and script behavior differ

**Sections:** §2, §4, §11

First launch promises that a browser opens automatically, while the start scripts only optionally open it. The standalone Docker command does not specify a mechanism for launching a host browser.

Script idempotency also lacks rules for an existing stopped container, occupied port, or failed health check.

**Suggested fix:** Define separate expectations for direct Docker invocation and wrapper scripts. Require scripts to use a stable container name, wait for readiness, handle existing containers, report port conflicts, and optionally open the browser after successful startup.

---

# Recommended implementation sequence

The following sequence would resolve the most consequential integration risks while allowing independent development to proceed.

| Phase | Deliverable | Dependency |
|---|---|---|
| 1 | Document the existing market data interface and verify LLM prerequisites | Existing implementation |
| 2 | Freeze REST, SSE, accounting, and AI action contracts | Phase 1 |
| 3 | Implement database lifecycle, portfolio service, and market data integration | Phase 2 |
| 4 | Develop frontend against contract fixtures and AI integration against the shared execution service | Phase 2 contracts, Phase 3 integration |
| 5 | Integrate application lifecycle, static serving, Docker, and scripts | Working components |
| 6 | Run isolated E2E, persistence, concurrency, and failure-recovery tests | Integrated application |

# Recommended additions to `planning/`

| Document | Purpose |
|---|---|
| `API.md` | REST schemas, SSE protocol, errors, examples, and data conventions |
| `MARKET_DATA.md` | Actual interface and lifecycle of the completed component |
| `ACCOUNTING.md` | Precision, rounding, valuation, trade invariants, and worked examples |
| `LLM.md` | Verified configuration, action authorization, execution results, and failure handling |
| `AGENTS.md` | Ownership, shared files, coordination, and integration responsibilities |
| `TESTING.md` | Fixtures, deterministic scenarios, isolation, and acceptance criteria |

# Missing acceptance tests

The existing testing strategy covers the primary happy paths. These additional scenarios would catch many of the highest-risk integration defects.

| Scenario | Required outcome |
|---|---|
| Two concurrent buys exceeding available cash | No negative cash or inconsistent records |
| Duplicate submission of a successful trade | Exactly one execution |
| Database failure during trade execution | Entire trade rolls back |
| Remove a ticker while holding shares | Position remains valued and sellable |
| Sell the final shares of an unwatched ticker | Position disappears and tracking can stop |
| Buy fractional shares repeatedly, then liquidate | No residual position or unexplained rounding drift |
| Trade before first quote arrives | Documented rejection without mutation |
| Market data stops while SSE remains connected | Stale data is visibly identified |
| AI recommends a purchase without authorization | No trade executes |
| AI requests an unaffordable purchase | Accurate rejection appears in chat |
| AI submits dependent actions and the first fails | Remaining actions follow documented failure policy |
| Malformed LLM response | No actions execute |
| Restart with an existing database | Cash, holdings, watchlist, and history persist without reseeding |
| Start without credentials | Documented credential-free behavior |
| Reconnect SSE after missed updates | Client reconciles with current state |
| Rebuild against an older database schema | Existing data survives migration |

---

**Overall assessment:** The plan is a strong product specification, but it needs a contract and integration pass before independent implementation begins. Resolve **C1–C6 first**, particularly the existing market data boundary, accounting invariants, and authoritative execution contracts. Those decisions affect nearly every remaining component and will be considerably more expensive to change after agents have built against competing assumptions.

# Change Review

## Summary

The README is clearer about the project's current state, and the migration from OpenRouter/Cerebras to OpenAI is consistent across the supplied documentation and configuration. The main concerns are the automated review workflow, the hardcoded model identifier, and Windows compatibility.

## High severity

### 1. Automated reviews may expose sensitive or unrelated files

**File:** `.claude/agents/change-reviewer.md`

The review command includes every untracked, non-ignored file in the repository. This could inadvertently send credentials, local configuration, database files, or unrelated personal files to Codex.

Binary files could also corrupt the review input or exhaust the context window.

**Recommendation:** Restrict review input to relevant text files, explicitly exclude sensitive files and generated artifacts, and impose a reasonable file-size limit. Verify that `.env` is ignored.

### 2. The OpenAI model identifier needs verification

**Files:** `.claude/skills/openai-inference/SKILL.md:26`, `planning/PLAN.md:284`

Both files prescribe `openai/gpt-6-luna`. The supplied changes provide no confirmation that this identifier is available through the OpenAI API and supported by LiteLLM.

An unsupported identifier would prevent every non-mocked chat request from succeeding.

**Recommendation:** Verify model availability, structured output support, and compatibility with `reasoning_effort="low"`. Consider making the model configurable through an environment variable.

## Medium severity

### 3. Stop hook triggers unnecessary reviews

**File:** `.claude/settings.json:12`

The hook checks only `stop_hook_active`. It requests a review whenever Claude attempts to stop, including after:

- Answering a question without modifying files.
- Completing a read-only investigation.
- Reviewing changes that have already been reviewed.

The recursion guard prevents repeated activation during the same stop sequence, but it does not establish whether a review is needed or completed.

**Recommendation:** Check for relevant repository changes before requesting a review. Track the last reviewed state to avoid duplicate reviews.

### 4. Review command depends on GNU utilities

**File:** `.claude/agents/change-reviewer.md`

The command uses `xargs -r -d '\n'` and `tail -v -n +1`. These options depend on the available Unix utilities and may fail in some Windows or macOS environments.

Additionally, newline-delimited filenames can be interpreted incorrectly when Git quotes unusual paths.

**Recommendation:** Use a small cross-platform Python script to collect changes, filter files, and construct the review input. Alternatively, use null-delimited Git output and document the required shell environment.

### 5. Review failures can produce misleading results

**Files:** `.claude/agents/change-reviewer.md`, `.claude/agents/codex-reviewer.md`

Both commands append blank lines before generating the review. If execution fails, the file still changes. The pipeline can also conceal failures in input collection, resulting in a review of incomplete changes.

The plan reviewer explicitly acknowledges unreliable exit codes, but the change reviewer provides less precise validation instructions.

**Recommendation:** Generate the review into a temporary file, validate that it contains the expected heading and substantive content, then append it to `planning/REVIEW.md` only after successful validation. Capture errors separately.

### 6. The review history becomes part of subsequent reviews

**File:** `.claude/agents/change-reviewer.md`

The exclusion for `planning/*REVIEW.md` applies only to untracked files. Once `planning/REVIEW.md` is tracked, `git diff HEAD` includes changes to the review history itself.

This can progressively increase review input size and distract the reviewer from actual project changes.

**Recommendation:** Apply the exclusion consistently to both tracked and untracked file collection.

## Low severity

### 7. Inconsistent agent naming

**File:** `.claude/agents/codex-reviewer.md:2`

The agent name includes the `.md` extension, whereas `change-reviewer` does not.

**Recommendation:** Rename the frontmatter value to `codex-reviewer` for consistency and to avoid potential agent discovery issues.

### 8. README introduction implies completed functionality

**File:** `README.md:3`

The introduction describes trading and AI-assisted execution in the present tense, while the status table identifies these capabilities as planned.

**Recommendation:** Describe the intended functionality in the future tense or explicitly identify it as the project's goal.

### 9. Missing trailing newline

**File:** `.claude/skills/openai-inference/SKILL.md`

The new skill file lacks a final newline.

**Recommendation:** Add a trailing newline for consistency with standard text-file conventions.

## Positive observations

- The README clearly distinguishes implemented components from planned functionality.
- The market data demonstration and test instructions improve onboarding.
- OpenAI environment variable naming is consistent across the supplied changes.
- Mock LLM support remains documented.
- The stop hook includes a recursion guard.
- The plan reviewer explicitly requires verification that a review was successfully generated.

## Verdict

**Changes requested.** Prioritize restricting automated review input, verifying the OpenAI model identifier, and improving review reliability before enabling the workflow by default.

*Review scope: Supplied stdin only. No commands were executed, and model availability, repository contents, and runtime behavior were not independently verified.*


# Change Review

## Findings

### High — Automated reviews can disclose sensitive information

**File:** `.claude/hooks/collect-changes.sh`

The exclusion list relies on filenames. Credentials embedded in ordinary source files, configuration files, logs, or tracked diffs—including deleted lines—will still be sent to an external AI service. The Stop hook makes this an automatic workflow.

**Suggested fix:** Add content-based secret detection or redaction before submission, restrict eligible files, and make automatic external reviews explicitly opt-in.

### High — Failed reviews suppress subsequent review requests

**File:** `.claude/hooks/review-on-change.sh`

The hook saves the current change hash before the reviewer has successfully completed. If Codex fails, times out, or produces an empty response, subsequent stops with identical changes will skip the review.

**Suggested fix:** Record the hash only after confirming a successful review. Maintain separate pending and completed states if necessary.

### Medium — Review commands can silently process incomplete input

**Files:** `.claude/agents/change-reviewer.md`, `.claude/agents/codex-reviewer.md`

Neither command enables `pipefail`. A failure in `collect-changes.sh` or `cat planning/PLAN.md` can leave Codex processing incomplete input while the pipeline reports success. Checking for appended output alone cannot establish that the review covered the intended material.

**Suggested fix:** Enable `set -euo pipefail`, validate the collected input before submission, and append the response only after confirming success.

### Medium — Change collection has no aggregate size limit

**File:** `.claude/hooks/collect-changes.sh`

The 200 KB limit applies individually to untracked files. Tracked diffs and the combined review payload remain unrestricted. Large changes could exceed model context limits or cause excessive review latency and cost.

**Suggested fix:** Enforce an aggregate input budget and report omitted files explicitly. Split large reviews into batches when necessary.

### Medium — OpenAI model compatibility needs verification

**Files:** `.claude/skills/openai-inference/SKILL.md`, `planning/PLAN.md` §9

Both files hardcode `openai/gpt-6-luna`. The supplied changes provide no evidence that this identifier is available through LiteLLM or supports the specified reasoning effort and structured outputs.

**Suggested fix:** Verify the model identifier and capabilities with a minimal integration test. Consider making the model configurable through `OPENAI_MODEL`.

### Low — Reviewer agent name includes a file extension

**File:** `.claude/agents/codex-reviewer.md`

The frontmatter declares `name: codex-reviewer.md`, inconsistent with the naming convention used by `change-reviewer`.

**Suggested fix:** Change it to `name: codex-reviewer`.

### Low — Hook activation depends on untracked files

**File:** `.claude/settings.json`

The settings reference a hook whose implementation and supporting agent are currently untracked. Committing only tracked modifications would leave the hook broken in fresh clones.

**Suggested fix:** Include the hook scripts, `.gitattributes`, agent definitions, and `.env.example` in the intended commit.

## Positive changes

- The README now clearly distinguishes implemented functionality from planned features.
- The OpenAI migration is consistent across the supplied documentation, skill, and environment template.
- The collector handles filenames containing spaces, excludes symlinks from untracked content, and avoids feeding review output back into subsequent reviews.
- Enforcing LF endings for Bash scripts improves cross-platform compatibility.

## Recommendation

**Request changes before merging.** Prioritize sensitive-data protection and reliable review completion tracking. The remaining issues can be addressed independently.

*Review based exclusively on the supplied diff and untracked file contents. No commands were run, and runtime behavior and model availability were not independently verified.*
