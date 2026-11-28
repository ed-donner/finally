# Market Data Interface — Unified Python API

FinAlly gets every stock price through this one abstraction. It has one
interface and two implementations, and the factory picks one:

- **`MASSIVE_API_KEY` set and non-empty** → `MassiveDataSource` (real data, REST polling)
- **otherwise** → `SimulatorDataSource` (GBM simulation, `MARKET_SIMULATOR.md`)

Nothing downstream knows or cares which one is running. That covers SSE, the
portfolio valuation, trade fills, and the LLM context builder.

Companion docs: `MASSIVE_API.md` (the upstream API) and `MARKET_SIMULATOR.md`.
The code lives in `backend/app/market/`. Most of it already exists. **§13 lists
every change this design makes to the current code**, so it doubles as the
implementation checklist.

---

## 1. Shape

```
                 create_market_data_source(cache)
                              │
             MASSIVE_API_KEY set? ──yes──►  MassiveDataSource
                              │              ├─ snapshot mode (paid plans: live/delayed, poll 15s)
                              no             └─ eod mode      (free plan: last close, refresh 1h)
                              ▼
                      SimulatorDataSource  (GBM, tick 500ms)
                              │
                              │   producers write only here
                              ▼
                   ┌─────────────────────┐
                   │     PriceCache      │  thread-safe, in-memory, versioned
                   │ ticker → PriceUpdate│
                   └──────────┬──────────┘
                              │   consumers read only here
         ┌───────────────┬────┴─────────┬──────────────────┐
         ▼               ▼              ▼                  ▼
   SSE /api/stream   GET /api/      trade fill        LLM context
      /prices        portfolio,     price             builder
                     /watchlist
```

**The rule:** producers write to the cache, consumers read from the cache, and
the two never talk to each other. A price read is a synchronous dict lookup. It
can't block, can't raise, and never awaits the network. That's why valuing a
portfolio on every request is cheap, and why swapping the source is a one-line
change.

There's one sanctioned exception, and it's for control rather than prices.
App code tells the source which tickers to track (§8), and may ask it to
validate a symbol (§5).

---

## 2. Public surface

```python
from app.market import (
    PriceUpdate,                 # immutable price record
    PriceCache,                  # thread-safe store
    MarketDataSource,            # the ABC
    SourceStatus,                # what the source is doing (for /api/health + header badge)
    create_market_data_source,   # factory
    create_stream_router,        # FastAPI SSE router
)
```

`SimulatorDataSource`, `MassiveDataSource` and `GBMSimulator` aren't
exported from the package root. App code never names a concrete
implementation. Tests import them from their modules.

---

## 3. `PriceUpdate`

```python
@dataclass(frozen=True, slots=True)
class PriceUpdate:
    ticker: str
    price: float
    previous_price: float                 # previous *tick* (drives the flash)
    timestamp: float = field(default_factory=time.time)   # Unix seconds
    reference_price: float | None = None  # previous session close (drives "daily change %")

    change: float            # price - previous_price, 4dp
    change_percent: float    # vs previous_price, 4dp; 0.0 if previous_price == 0
    direction: str           # "up" | "down" | "flat"  (tick-over-tick)
    day_change: float | None           # price - reference_price, 4dp; None if no reference
    day_change_percent: float | None   # vs reference_price, 2dp; None if no reference

    def to_dict(self) -> dict  # every field and property above, JSON-ready
```

**Two "changes", deliberately kept apart.** The September draft of this
doc left this as an open item. This design closes it.

| Field | Baseline | Used by |
|---|---|---|
| `change`, `change_percent`, `direction` | the previous **tick** | green/red flash (`PLAN.md` §2) |
| `day_change`, `day_change_percent` | the previous **session close** | the watchlist's "daily change %" column (`PLAN.md` §10) |

Where `reference_price` comes from:

- **Massive snapshot mode:** `prev_day.close`.
- **Massive EOD mode:** the close of the session *before* the one being shown.
- **Simulator:** the ticker's price when the simulator started tracking it,
  which is the session open.

If a reference isn't known yet, it's `None` and the UI shows "—". Never `0`.

Invariants:

- **Frozen.** Updates replace the object instead of mutating it, so a reader
  can hold one without a lock.
- **`timestamp` is always Unix seconds.** Massive's ns/ms values are
  normalized at the boundary (`MASSIVE_API.md` §6).
- Prices are rounded to 2dp **by the cache**, not by the producer.

---

## 4. `PriceCache`

```python
class PriceCache:
    def update(self, ticker: str, price: float, *,
               timestamp: float | None = None,
               reference_price: float | None = None) -> PriceUpdate: ...
    def get(self, ticker: str) -> PriceUpdate | None: ...
    def get_price(self, ticker: str) -> float | None: ...
    def get_all(self) -> dict[str, PriceUpdate]: ...     # shallow copy
    def remove(self, ticker: str) -> None: ...

    @property
    def version(self) -> int: ...                       # +1 on every update()/remove()
    def __len__(self) -> int: ...
    def __contains__(self, ticker: str) -> bool: ...
```

**`update()` semantics:**

- `previous_price` is the prior entry's `price`. On the first update it equals
  `price`, so the direction is `"flat"` and the ticker doesn't flash when it
  first appears.
- `reference_price=None` means **keep the prior entry's reference**. A
  producer sets it when it learns it, and later ticks don't have to repeat it.
- `timestamp=None` means `time.time()`.

**Concurrency.** One `threading.Lock` guards every method. The simulator writes
from the event loop. Massive's fetch runs in a worker thread, but writes happen
after the `await`, back on the loop. `threading.Lock` is correct for both.
Critical sections are a handful of dict operations.

**`version`** is the SSE change detector. It's bumped on every write and
**on `remove()`** (a change from the current code), so a removed ticker
disappears from the stream promptly instead of lingering until the next price
write.

---

## 5. `MarketDataSource`: the contract

```python
class MarketDataSource(ABC):
    @abstractmethod
    async def start(self, tickers: Iterable[str]) -> None: ...
    @abstractmethod
    async def stop(self) -> None: ...
    @abstractmethod
    async def add_ticker(self, ticker: str) -> None: ...
    @abstractmethod
    async def remove_ticker(self, ticker: str) -> None: ...
    @abstractmethod
    def get_tickers(self) -> list[str]: ...

    # Concrete defaults; implementations override where they know better
    async def set_tickers(self, tickers: Iterable[str]) -> None:
        """Reconcile to exactly this set (adds missing, removes extras)."""
        want = {normalize_ticker(t) for t in tickers}
        have = set(self.get_tickers())
        for t in sorted(want - have):
            await self.add_ticker(t)
        for t in sorted(have - want):
            await self.remove_ticker(t)

    async def validate_ticker(self, ticker: str) -> bool:
        """Is this a symbol we can price? Default: well-formed."""
        return TICKER_RE.fullmatch(normalize_ticker(ticker)) is not None

    def status(self) -> SourceStatus: ...
```

```python
TICKER_RE = re.compile(r"[A-Z][A-Z0-9.\-]{0,9}")     # AAPL, BRK.B, BF-B

def normalize_ticker(t: str) -> str:
    return t.strip().upper()

@dataclass(frozen=True)
class SourceStatus:
    source: Literal["simulator", "massive"]
    mode: Literal["simulated", "realtime", "delayed", "eod"]
    healthy: bool                 # False after a 401, or N consecutive poll failures
    last_update: float | None     # Unix seconds of last successful cache write
    detail: str = ""              # e.g. "EOD close of 2026-11-27", "invalid API key"
```

### Obligations

| Method | Every implementation must |
|---|---|
| `start(tickers)` | Normalize the tickers. Put a price in the cache for every ticker it *can* price **before returning**, then launch its background task. Called exactly once. |
| `stop()` | Cancel the task and await it. Idempotent, and safe without `start()`. No cache writes afterwards. |
| `add_ticker(t)` | Normalize. Idempotent. Price it as soon as the source can (§7). |
| `remove_ticker(t)` | Normalize. Idempotent. Call `cache.remove(t)`. |
| `get_tickers()` | Synchronous. Returns a sorted copy. |
| `validate_ticker(t)` | Never raise. A network error counts as `True` (don't block the user because of a hiccup). |
| `status()` | Synchronous and cheap. Feeds `/api/health` and the header badge. |

**Normalization happens inside the source**, not only at the API layer. The
Massive snapshot endpoint is case-sensitive (`MASSIVE_API.md` §4.1), and today
`SimulatorDataSource` doesn't normalize at all. Putting it in the contract
makes the two sources agree.

`add_ticker`/`remove_ticker` stay `async` even where nothing is awaited, so a
future socket-subscription source doesn't force a signature change.

---

## 6. `MassiveDataSource`

```python
MassiveDataSource(
    api_key: str,
    price_cache: PriceCache,
    poll_interval: float = 15.0,     # snapshot mode; MASSIVE_POLL_INTERVAL, min 2.0
    eod_refresh: float = 3600.0,     # eod mode;      MASSIVE_EOD_REFRESH
    client: RESTClient | None = None # injected in tests
)
```

### 6.1 Tier detection: "snapshot" or "eod" mode

There's no plan-introspection endpoint, so `start()` probes:

```
start(tickers):
    client = RESTClient(api_key, retries=0, connect_timeout=5, read_timeout=10)
    try:   snapshot poll for tickers            → mode = "snapshot"
    except entitlement (403 NOT_AUTHORIZED):    → mode = "eod"; load EOD closes
    except auth (401):                          → healthy=False; no task; log ERROR once
    except anything else:                       → mode = "snapshot"; loop will retry
    launch _run() task
```

- **Snapshot mode** (Starter and above) gives live or delayed prices. One
  `get_snapshot_all` call per cycle covers every tracked ticker. The status
  mode is `"realtime"` or `"delayed"`. The API doesn't say which in v2, so
  `MASSIVE_REALTIME=true` (default false) marks it real-time for the badge.
- **EOD mode** (free Basic plan) gives the most recent session's closes.
  `get_grouped_daily_aggs` walks back from yesterday to the latest non-empty
  session (`MASSIVE_API.md` §5.1), and the source keeps the **whole-market**
  `{ticker: close}` map in memory. It then fetches the session before that for
  `reference_price`, from the background task, so `start()` stays quick.
  Refreshes run every `eod_refresh`. Prices don't move intraday in this mode.
  That's the honest limit of a free key, and the header badge says `EOD`.

> An earlier version of `PLAN.md` §6 said the free tier polls every 15
> seconds. A free key can't call the snapshot endpoint, and polling the EOD
> endpoint every 15s burns the 5 req/min budget on data that changes once a
> day. `PLAN.md` §6 now describes this two-mode behaviour.

### 6.2 The loop

```python
async def _run(self) -> None:
    while True:
        await self._sleep_or_wake(self._next_delay())   # returns early when _wake is set
        try:
            if self._mode == "snapshot":
                await self._poll_snapshot()
            else:
                await self._refresh_eod()
            self._failures = 0
        except Exception as exc:                        # never let the task die
            self._on_error(exc)                         # classify → backoff / mode switch / unhealthy
```

`_sleep_or_wake` waits on an `asyncio.Event` with a timeout. `add_ticker`
sets the event (§7), so a new ticker is fetched promptly **and the timer
resets**. That keeps the request rate constant, at one request per interval
whatever the user does.

`_on_error` applies `MASSIVE_API.md` §10:

- **entitlement:** switch to EOD mode.
- **auth:** set `healthy=False` and stop polling.
- **rate_limit:** double the next delay, up to 60s.
- **transient:** use the normal delay.
- **5 consecutive failures:** set `healthy=False` until the next success.

### 6.3 Parsing, at the boundary

```python
def _price_from_snapshot(snap) -> tuple[float, float | None, float | None] | None:
    """(price, unix_seconds, reference_price) or None. Never raises."""
    ref = snap.prev_day.close if snap.prev_day and snap.prev_day.close else None
    lt = snap.last_trade
    if lt and lt.price:
        return lt.price, to_unix_seconds(lt.sip_timestamp), ref
    for bar in (snap.min, snap.day, snap.prev_day):
        if bar and bar.close:                 # skips None and the post-3:30am 0.0
            return bar.close, to_unix_seconds(bar.timestamp), ref
    return None
```

The thread does the fetch and parse together, so the event loop never touches
raw models:

```python
async def _poll_snapshot(self) -> None:
    tickers = self.get_tickers()
    if not tickers:
        return
    rows = await asyncio.to_thread(self._fetch_snapshot_rows, tickers)
    for ticker, (price, ts, ref) in rows.items():
        if ticker in self._tickers:                      # removed mid-flight? drop it
            self._cache.update(ticker, price, timestamp=ts, reference_price=ref)
```

The `ticker in self._tickers` check closes a race. If a ticker is removed while
the fetch is in flight, the result would otherwise re-insert it into the cache
after `remove_ticker` cleared it.

### 6.4 Timestamps

`to_unix_seconds()` is defined in `MASSIVE_API.md` §6 and lives in
`massive_client.py`. Nothing else in the system sees ns or ms.

---

## 7. `SimulatorDataSource`, and the latency asymmetry

```python
SimulatorDataSource(price_cache, update_interval=0.5, event_probability=0.001,
                    initial_prices: Mapping[str, float] | None = None, seed: int | None = None)
```

`MARKET_SIMULATOR.md` covers the internals. What matters at this layer:

| | Simulator | Massive snapshot | Massive EOD |
|---|---|---|---|
| `add_ticker` → price in cache | **immediately** | next poll, triggered at once (~0.3–1s) | **immediately** (from the whole-market map) |
| Unknown symbol | invents a price (`validate_ticker` accepts well-formed ones) | `get_snapshot_ticker`; `False` if it returns nothing priceable | `False` if absent from the market map |
| Updates per minute | 120 | 4 (default 15s) to 30 (2s) | ~0 |
| `reference_price` | price at start of tracking | `prev_day.close` | prior session close |

**The rule for consumers:** a tracked ticker may briefly have **no** price.

- `GET /api/watchlist` returns `"price": null` for it, never `0.0`. Zero
  renders as a real price and looks like a crash.
- `POST /api/portfolio/trade` on a ticker with no cached price returns
  **409** `{"error": "No price available for PYPL yet — try again in a moment"}`.
  It never fills at a stale price or at zero.

---

## 8. The tracked set: `watchlist ∪ open positions`

`PLAN.md` §6 requires a position's ticker to stay priced after it leaves the
watchlist. Scattering `if not has_position(...)` checks across routes is how
that breaks. Instead there's **one** function, called after every mutation:

```python
# app/market_tracking.py  (app layer: it knows the DB; app.market does not)
async def sync_tracked_tickers(db, source: MarketDataSource, user_id: str = "default") -> None:
    wanted = set(db.watchlist_tickers(user_id)) | set(db.position_tickers(user_id))  # qty > 0
    await source.set_tickers(wanted)
```

| Event | Call |
|---|---|
| App startup | `await source.start(wanted)` (the initial set comes from the same query) |
| `POST /api/watchlist` | after the insert → `sync_tracked_tickers` |
| `DELETE /api/watchlist/{t}` | after the delete → `sync_tracked_tickers` (keeps `t` if a position is open; never blocks the delete) |
| `POST /api/portfolio/trade` | after commit → `sync_tracked_tickers` (a full sell of an unwatched ticker drops it) |
| LLM-executed trades / watchlist changes | same calls, via the same service functions |

There's a catch with buying a ticker that isn't tracked yet. The trade route
must price it **before** filling. For a trade on an untracked ticker it calls
`await source.add_ticker(t)`. The simulator then has a price at once, and
Massive's EOD mode does too. Massive snapshot mode gets one on the wake-up
poll, so the route returns 409 if the price isn't there yet (§7). Afterwards,
`sync_tracked_tickers` removes the ticker again if the trade failed and nothing
else holds it.

---

## 9. Factory

```python
def create_market_data_source(
    price_cache: PriceCache,
    env: Mapping[str, str] = os.environ,       # injectable for tests
) -> MarketDataSource:
    key = env.get("MASSIVE_API_KEY", "").strip()
    if key:
        return MassiveDataSource(
            api_key=key,
            price_cache=price_cache,
            poll_interval=max(2.0, float(env.get("MASSIVE_POLL_INTERVAL", 15))),
            eod_refresh=float(env.get("MASSIVE_EOD_REFRESH", 3600)),
        )
    return SimulatorDataSource(price_cache=price_cache)
```

It returns an **unstarted** source. The factory never does I/O. Tier detection
happens in `start()`.

| Env var | Default | Meaning |
|---|---|---|
| `MASSIVE_API_KEY` | empty | Set → Massive; empty → simulator |
| `MASSIVE_POLL_INTERVAL` | `15` | Snapshot-mode seconds between polls (floor 2) |
| `MASSIVE_EOD_REFRESH` | `3600` | EOD-mode seconds between refreshes |
| `MASSIVE_REALTIME` | `false` | Label snapshot data "realtime" instead of "delayed" |

---

## 10. FastAPI wiring

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    db = init_db()                                       # lazy schema + seed (PLAN.md §7)
    cache = PriceCache()
    source = create_market_data_source(cache)
    await source.start(db.watchlist_tickers() + db.position_tickers())

    app.state.db, app.state.price_cache, app.state.market = db, cache, source
    try:
        yield
    finally:
        await source.stop()


app = FastAPI(lifespan=lifespan)
app.include_router(create_stream_router(lambda: app.state.price_cache))
```

> There's no `main.py` yet. The September draft of this doc passed
> `app.state.price_cache` to `create_stream_router` at import time, before the
> lifespan has run, when that attribute doesn't exist yet. Either build the
> cache at module level and pass it in, or pass a getter as above. The getter
> keeps the lifespan the owner of every object.

Reading a price anywhere:

```python
price = request.app.state.price_cache.get_price(ticker)
if price is None:
    raise HTTPException(409, f"No price available for {ticker} yet — try again in a moment")
```

Health:

```python
@app.get("/api/health")
def health(request: Request):
    s = request.app.state.market.status()
    return {"status": "ok", "market": asdict(s)}    # 200 even if market unhealthy: app is up
```

---

## 11. SSE: `create_stream_router`

`GET /api/stream/prices` (`text/event-stream`):

1. First it sends `retry: 1000`, so `EventSource` reconnects after 1s.
2. Every 500ms it compares `cache.version` with the version last sent, and
   emits only on a change.
3. Each event is **one JSON object keyed by ticker** containing every tracked
   ticker, `{ "AAPL": PriceUpdate.to_dict(), ... }`. The client applies a
   consistent snapshot, and a removed ticker is simply absent from it.
4. Every 15s with nothing new it sends a **comment heartbeat** (`: ping\n\n`),
   so proxies don't close an idle EOD-mode stream. A comment doesn't fire
   `onmessage`.
5. The loop exits on `request.is_disconnected()`, and swallows
   `CancelledError` at shutdown.

```
retry: 1000

data: {"AAPL":{"ticker":"AAPL","price":190.52,"previous_price":190.49,"timestamp":1764331200.5,
       "reference_price":189.10,"change":0.03,"change_percent":0.0157,"direction":"up",
       "day_change":1.42,"day_change_percent":0.75}, "GOOGL":{...}}

: ping
```

Headers: `Cache-Control: no-cache`, `Connection: keep-alive`, and
`X-Accel-Buffering: no`.

The stream's cadence is independent of the source. A 15s Massive poll just
means about 29 of every 30 checks send nothing.

> The current `stream.py` creates `router = APIRouter(...)` at **module
> level** and decorates it inside the factory. Calling the factory twice (as
> tests do) registers the route twice. Create the router inside the factory.

---

## 12. Testing the abstraction

**Conformance suite.** One parametrized suite runs against both sources: the
simulator, and Massive with an injected fake client. Each must pass the same
checks:

- `start` populates the cache.
- `stop` is idempotent and halts writes.
- `add` and `remove` are idempotent and normalize case (`"aapl "` → `"AAPL"`).
- `remove_ticker` clears the cache entry and bumps `version`.
- `set_tickers` reconciles correctly.
- `get_tickers` returns a sorted copy.
- `status()` never raises.

**Massive, with no network.** Inject a fake `RESTClient` whose methods return
**real models built from real JSON**:

```python
from massive.rest.models import TickerSnapshot, GroupedDailyAgg
snap = TickerSnapshot.from_dict({"ticker": "AAPL",
                                 "lastTrade": {"p": 190.5, "t": 1764331200123456789},
                                 "prevDay": {"c": 189.1}})
```

**Never `MagicMock` a model.** A mock accepts any attribute name, which is
exactly how the `last_trade.timestamp` bug passed 73 tests
(`MASSIVE_API.md` §9). Required cases:

- ns → s conversion.
- `last_trade=None` falls back to `prev_day`.
- `day.close == 0` is skipped.
- A 403 `BadResponse` switches to EOD mode.
- A 401 makes the source unhealthy, with no busy loop.
- A 429 `MaxRetryError` backs off and leaves the cache untouched.
- An unknown ticker is absent, while the others still update.
- Removal during an in-flight poll doesn't resurrect the ticker.
- The EOD walk-back skips empty days.
- `add_ticker` in EOD mode prices instantly, with zero calls.

**Determinism.** `SimulatorDataSource(seed=...)` (see `MARKET_SIMULATOR.md`
§6).

**Hermetic by default.** With `MASSIVE_API_KEY` unset, the factory picks the
simulator. CI and the `LLM_MOCK=true` E2E runs never touch the network.

---

## 13. Changes from the current code (implementation checklist)

| # | File | Change |
|---|---|---|
| 1 | `models.py` | Add `reference_price`, `day_change`, `day_change_percent`; include them in `to_dict()` |
| 2 | `cache.py` | `update(..., *, timestamp, reference_price)` with keep-prior semantics; bump `version` in `remove()` |
| 3 | `interface.py` | Add `set_tickers`, `validate_ticker`, `status`, `SourceStatus`, `normalize_ticker`, `TICKER_RE`; `get_tickers` sorted |
| 4 | `massive_client.py` | Fix the `sip_timestamp` field and ns conversion; add the price fallback chain; snapshot/EOD modes; `retries=0`; error classification; wake-on-add; in-flight-removal guard; `reference_price` |
| 5 | `simulator.py` | Normalize tickers; set `reference_price`; `initial_prices`; `seed` (`MARKET_SIMULATOR.md` §6) |
| 6 | `factory.py` | `env` injection; read `MASSIVE_POLL_INTERVAL`, `MASSIVE_EOD_REFRESH` |
| 7 | `stream.py` | Create the router inside the factory; accept a cache getter; heartbeat comment |
| 8 | `tests/market/test_massive.py` | Replace `MagicMock` snapshots with `TickerSnapshot.from_dict`; add the §12 cases |
| 9 | new `tests/market/test_conformance.py` | The parametrized contract suite |
| 10 | `planning/PLAN.md` §6 | ✅ Done: free tier now described as EOD prices, refreshed hourly |

---

## 14. Out of scope here

| Not provided | Owner |
|---|---|
| Price history and chart backfill | Frontend, accumulated from SSE (`PLAN.md` §10). The upgrade path is `/v2/aggs` (`MASSIVE_API.md` §5.4) |
| Persistence | Nothing here is durable. SQLite owns positions, trades and snapshots |
| Per-user isolation | Prices aren't per-user. One cache and one source per process is correct even with future auth |

## 15. Adding a third source

1. Implement `MarketDataSource` in `app/market/<name>_client.py`.
2. Add a branch to `create_market_data_source()`.
3. Add it to the conformance suite's parameters.

If a new source needs a change anywhere else, the interface has leaked. Fix
the interface.
