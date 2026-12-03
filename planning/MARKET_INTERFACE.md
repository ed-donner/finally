# Market Data Interface

The design of FinAlly's market data layer: one Python interface, two implementations (simulator by default, Massive when `MASSIVE_API_KEY` is set), one shared price cache, and the SSE stream that reads from it.

This document turns PLAN.md Sections 6 and 8 into code structure. PLAN.md stays the contract where the two disagree. Related docs:

- `MASSIVE_API.md`: the Massive REST endpoints this layer calls
- `MARKET_SIMULATOR.md`: how the simulator generates prices

---

## 1. Design at a glance

```
                       ┌──────────────────────────────┐
  create_market_source │  MarketDataSource (ABC)      │
  (MASSIVE_API_KEY?) ─►│  start / stop                │
                       │  add_ticker / remove_ticker  │
                       │  tickers                     │
                       └───────┬──────────────┬───────┘
                               │              │
                   SimulatorSource      MassiveSource
                   (GBM, ~500 ms)       (REST poll, 15 s)
                               │              │
                               ▼  writes      ▼
                       ┌──────────────────────────────┐
                       │  PriceCache                  │◄── trades (price at execution)
                       │  {ticker: PriceEntry}        │◄── /api/portfolio, /api/watchlist
                       └──────────────┬───────────────┘◄── portfolio snapshot task
                                      │ reads every 500 ms
                                      ▼
                           GET /api/stream/prices (SSE)
```

Rules that shape the design:

1. **Exactly one writer.** Only the active source writes prices into the cache. Everything else only reads.
2. **The cache's keys are the priced set** (watchlist ∪ held positions). A ticker in the cache is tradeable; a ticker not in the cache is not.
3. **`add_ticker` returns only after the ticker has a price** (or raises). This is what lets a newly added ticker be traded straight away.
4. **Downstream code never knows which source is running.** No `isinstance` checks outside `factory.py`.
5. **Everything runs on the asyncio event loop.** No threads, so the cache needs no lock. Network I/O is `httpx.AsyncClient`; nothing blocks the loop.

## 2. Module layout

```
backend/app/market/
├── __init__.py        # re-exports the public names below
├── tickers.py         # normalize_ticker(), InvalidTickerError
├── models.py          # PriceEntry
├── cache.py           # PriceCache
├── base.py            # MarketDataSource ABC, UnknownTickerError
├── simulator.py       # SimulatorSource + GBM engine   (MARKET_SIMULATOR.md)
├── massive.py         # MassiveSource + REST helpers    (MASSIVE_API.md §7.1)
├── factory.py         # create_market_source()
└── stream.py          # SSE router for /api/stream/prices
```

(`app` is a placeholder for whatever the backend package is called.)

Public API, which is everything other backend modules may import:

```python
from app.market import (
    normalize_ticker, InvalidTickerError, UnknownTickerError,
    PriceEntry, PriceCache, MarketDataSource, create_market_source,
)
```

## 3. Ticker normalisation (`tickers.py`)

Used by the watchlist routes, the trade function and LLM actions alike (PLAN.md §6).

```python
import re

TICKER_RE = re.compile(r"^[A-Z]{1,5}(\.[A-Z]{1,2})?$")


class InvalidTickerError(ValueError):
    """Ticker fails the format check. Routes map it to 400 'Invalid ticker: XYZ'."""

    def __init__(self, raw: str):
        self.ticker = raw.strip().upper()
        super().__init__(f"Invalid ticker: {self.ticker}")


def normalize_ticker(raw: str) -> str:
    sym = raw.strip().upper()
    if not TICKER_RE.fullmatch(sym):
        raise InvalidTickerError(raw)
    return sym
```

Sources assume their input is already normalised.

## 4. Price entry (`models.py`)

```python
from dataclasses import dataclass


@dataclass(slots=True)
class PriceEntry:
    ticker: str
    price: float
    previous_price: float   # price before the last real update
    session_open: float    # baseline for change_pct (seed price / previous close)
    timestamp: float        # Unix seconds of the last real update

    @property
    def direction(self) -> str:
        if self.price > self.previous_price:
            return "up"
        if self.price < self.previous_price:
            return "down"
        return "flat"

    @property
    def change_pct(self) -> float:
        return (self.price - self.session_open) / self.session_open * 100 if self.session_open else 0.0

    def to_dict(self) -> dict:
        """Exact SSE item shape from PLAN.md §8."""
        return {
            "ticker": self.ticker,
            "price": self.price,
            "previous_price": self.previous_price,
            "session_open": self.session_open,
            "change_pct": self.change_pct,
            "direction": self.direction,
            "timestamp": self.timestamp,
        }
```

## 5. Price cache (`cache.py`)

```python
import time
from .models import PriceEntry


class PriceCache:
    def __init__(self) -> None:
        self._entries: dict[str, PriceEntry] = {}

    # ---- writes: called only by the active MarketDataSource ----

    def seed(self, ticker: str, price: float, session_open: float | None = None) -> PriceEntry:
        """Create (or reset) an entry. previous_price = price, so direction starts 'flat'."""
        entry = PriceEntry(ticker, price, price, session_open or price, time.time())
        self._entries[ticker] = entry
        return entry

    def update(self, ticker: str, price: float) -> bool:
        """Record a real price change. Returns False (and changes nothing) when the
        ticker isn't priced any more or the price is unchanged, so timestamp and
        direction keep describing the last real move (PLAN.md §6)."""
        entry = self._entries.get(ticker)
        if entry is None or price == entry.price:
            return False
        entry.previous_price, entry.price, entry.timestamp = entry.price, price, time.time()
        return True

    def set_session_open(self, ticker: str, value: float) -> None:
        """Massive only: the previous close rolls over once per trading day."""
        if (entry := self._entries.get(ticker)) is not None:
            entry.session_open = value

    def remove(self, ticker: str) -> None:
        self._entries.pop(ticker, None)

    # ---- reads: anyone ----

    def get(self, ticker: str) -> PriceEntry | None:
        return self._entries.get(ticker)

    def get_price(self, ticker: str) -> float | None:
        entry = self._entries.get(ticker)
        return entry.price if entry else None

    def tickers(self) -> set[str]:
        return set(self._entries)

    def snapshot(self) -> dict[str, dict]:
        """The SSE payload: every priced ticker."""
        return {t: e.to_dict() for t, e in self._entries.items()}
```

Notes:

- `update()` ignoring unknown tickers is deliberate. A poll that started before a `remove_ticker()` can finish afterwards; its late result must not bring the ticker back.
- Prices are stored unrounded (Massive) or as the simulator publishes them (cents); display rounding is the frontend's job.
- Reads hand out the live `PriceEntry`; callers must treat it as read-only. If code ever needs to hold an entry across an `await`, copy the fields it needs first.

## 6. The interface (`base.py`)

```python
from abc import ABC, abstractmethod
from collections.abc import Iterable
from .cache import PriceCache


class UnknownTickerError(Exception):
    """The data source doesn't recognise a (well-formed) ticker. Routes map it to
    400 'Invalid ticker: XYZ'. Only Massive raises it; the simulator prices anything."""

    def __init__(self, ticker: str):
        self.ticker = ticker
        super().__init__(f"Invalid ticker: {ticker}")


class MarketDataSource(ABC):
    def __init__(self, cache: PriceCache) -> None:
        self.cache = cache

    @abstractmethod
    async def start(self, tickers: Iterable[str]) -> None:
        """Seed every ticker into the cache, then start the background update task.
        Returns once seeding is done; the task keeps running until stop().
        Must not raise for a network problem (log it and leave those tickers unpriced)."""

    @abstractmethod
    async def stop(self) -> None:
        """Cancel the background task and release resources (HTTP client). Idempotent."""

    @abstractmethod
    async def add_ticker(self, ticker: str) -> None:
        """Add to the priced set. On return the ticker has a price in the cache.
        Idempotent: an already-priced ticker is left untouched (session_open kept).
        Raises UnknownTickerError if the source rejects the symbol."""

    @abstractmethod
    async def remove_ticker(self, ticker: str) -> None:
        """Drop from the priced set and from the cache. No-op if not priced."""

    def tickers(self) -> set[str]:
        """The current priced set."""
        return self.cache.tickers()
```

Why `async` for `add_ticker`/`remove_ticker` even though the simulator needs no I/O: Massive must make a network call inside `add_ticker`, and one signature keeps callers source-agnostic.

## 7. Choosing the source (`factory.py`)

```python
import os
from .base import MarketDataSource
from .cache import PriceCache


def create_market_source(cache: PriceCache) -> MarketDataSource:
    api_key = os.getenv("MASSIVE_API_KEY", "").strip()
    if api_key:
        from .massive import MassiveSource
        poll = float(os.getenv("MASSIVE_POLL_SECONDS", "15") or 15)
        return MassiveSource(cache, api_key=api_key, poll_seconds=max(poll, 2.0))
    from .simulator import SimulatorSource
    return SimulatorSource(cache)
```

The backend loads the project-root `.env` (python-dotenv) before this runs, so local dev and Docker behave the same. Log the chosen source at startup (`Market data: simulator` / `Market data: Massive (snapshot mode)`). Never log the key.

## 8. Wiring into the app

### 8.1 Startup order (PLAN.md §6)

```python
from contextlib import asynccontextmanager
import asyncio
from fastapi import FastAPI
from app.market import PriceCache, create_market_source


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()                                          # 1. schema + seed
    cache = PriceCache()
    market = create_market_source(cache)
    await market.start(load_priced_tickers())          # 2. watchlist ∪ positions, all seeded
    snapshots = asyncio.create_task(snapshot_loop(cache))  # 3. every 30 s
    app.state.cache, app.state.market = cache, market
    try:
        yield                                          # 4. serve requests
    finally:
        snapshots.cancel()
        await market.stop()


app = FastAPI(lifespan=lifespan)
```

`load_priced_tickers()` is a DB query: `SELECT ticker FROM watchlist WHERE user_id=? UNION SELECT ticker FROM positions WHERE user_id=?`.

Route handlers reach the objects through small dependencies:

```python
from fastapi import Request

def get_cache(request: Request) -> PriceCache:
    return request.app.state.cache

def get_market(request: Request) -> MarketDataSource:
    return request.app.state.market
```

### 8.2 Keeping the priced set = watchlist ∪ positions

The source doesn't know about the database, so the two routes that can shrink the set ask one helper whether the ticker is still needed:

```python
async def release_if_unused(market: MarketDataSource, db, ticker: str, user_id: str = "default") -> None:
    watched = db.execute("SELECT 1 FROM watchlist WHERE user_id=? AND ticker=?", (user_id, ticker)).fetchone()
    held = db.execute("SELECT 1 FROM positions WHERE user_id=? AND ticker=?", (user_id, ticker)).fetchone()
    if not watched and not held:
        await market.remove_ticker(ticker)
```

| Event                                   | Market call                                                          |
| --------------------------------------- | -------------------------------------------------------------------- |
| `POST /api/watchlist` (and LLM `add`)   | `await market.add_ticker(t)` **before** the DB insert. If it raises, nothing is inserted and the route returns 400. |
| `DELETE /api/watchlist/{t}` (LLM `remove`) | Delete the row, then `release_if_unused(t)` (keeps it priced if held) |
| Trade that **deletes** the position     | After the transaction commits: `release_if_unused(t)` (keeps it if watched) |
| Any buy                                 | Nothing: you can only buy a ticker that is already priced            |

Watchlist add, in full:

```python
@router.post("/api/watchlist")
async def add_to_watchlist(body: TickerIn, market=Depends(get_market), cache=Depends(get_cache)):
    try:
        ticker = normalize_ticker(body.ticker)
        await market.add_ticker(ticker)         # price is in the cache after this line
    except (InvalidTickerError, UnknownTickerError) as e:
        raise HTTPException(400, str(e))
    row = insert_watchlist_row_if_missing(ticker)   # idempotent
    entry = cache.get(ticker)
    return {
        "ticker": ticker,
        "price": entry.price if entry else None,
        "session_open": entry.session_open if entry else None,
        "change_pct": entry.change_pct if entry else None,
        "added_at": row["added_at"],
    }
```

### 8.3 Trades read the cache

The shared trade function (PLAN.md §7) gets its price with `cache.get_price(ticker)` *after* the format check and *before* the quantity check. `None` → `400 "No price available for XYZ"`. The price is read once and used for both the cash check and the fill, inside the `BEGIN IMMEDIATE` transaction.

`/api/portfolio` uses `cache.get_price(t)` per position, falling back to `avg_cost` when it is `None`.

## 9. SSE stream (`stream.py`)

```python
import asyncio
import json
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

router = APIRouter()
PUSH_INTERVAL = 0.5


@router.get("/api/stream/prices")
async def stream_prices(request: Request) -> StreamingResponse:
    cache = request.app.state.cache

    async def events():
        yield "retry: 1000\n\n"                        # EventSource reconnect delay
        while not await request.is_disconnected():
            yield f"data: {json.dumps(cache.snapshot())}\n\n"
            await asyncio.sleep(PUSH_INTERVAL)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
```

- One unnamed `data:` event per ~500 ms carrying **all** priced tickers, as PLAN.md §8 requires. It's sent even when nothing moved; this keeps the connection alive and the payload's `timestamp` tells the frontend whether to append a chart point.
- The push loop is independent of the source's update rate. In Massive mode it re-sends the same cached values for 15 s between polls, which is exactly what PLAN.md §6 describes.
- An empty priced set sends `data: {}`.

## 10. `MassiveSource` (`massive.py`)

Uses the async helpers in `MASSIVE_API.md` §7.1 (`fetch_snapshots`, `current_price`, `previous_close`, `fetch_grouped_daily`).

### 10.1 Two modes, chosen at startup

| Mode         | When                                       | Price / session_open                      | Refresh                |
| ------------ | ------------------------------------------ | ----------------------------------------- | ---------------------- |
| **snapshot** | Key's plan includes snapshots (Starter+)   | §4.3 price chain / `prevDay.c`            | every `MASSIVE_POLL_SECONDS` |
| **eod**      | Snapshot call returns **403** (free Basic plan) | last session's close / the session before's close | every 1 h (fixed) |

`start()` makes one snapshot call for the initial tickers. On 403 it logs `Massive: plan has no snapshot access, using end-of-day prices` and switches to eod mode for the life of the process.

Why eod mode exists: the free tier has no snapshot endpoint (MASSIVE_API.md §3). Without it a free key would leave every ticker unpriced and every trade failing with "No price available". In eod mode prices don't move during the day, so the UI shows no flashes. That's correct for EOD data.

### 10.2 Snapshot mode

```python
CHUNK = 100   # tickers per snapshot call; FinAlly normally needs 1 call


class MassiveSource(MarketDataSource):
    def __init__(self, cache, *, api_key: str, poll_seconds: float = 15.0,
                 client: httpx.AsyncClient | None = None):
        super().__init__(cache)
        self._client = client or make_client(api_key)   # injectable for tests (httpx.MockTransport)
        self._poll = poll_seconds
        self._task: asyncio.Task | None = None
        self._mode = "snapshot"

    async def _poll_once(self) -> None:
        tickers = sorted(self.cache.tickers())
        for i in range(0, len(tickers), CHUNK):
            snaps = await fetch_snapshots(self._client, tickers[i:i + CHUNK])
            for sym, snap in snaps.items():
                if (price := current_price(snap)) is not None:
                    self.cache.update(sym, price)          # no-op if unchanged or removed meanwhile
                if (prev := previous_close(snap)) is not None:
                    self.cache.set_session_open(sym, prev)

    async def _run(self) -> None:
        delay = self._poll
        while True:
            await asyncio.sleep(delay)
            try:
                await self._poll_once()
                delay = self._poll
            except httpx.HTTPStatusError as e:
                delay = min(delay * 2, 300) if e.response.status_code == 429 else self._poll
                log.warning("Massive poll failed: HTTP %s", e.response.status_code)
            except httpx.HTTPError as e:
                log.warning("Massive poll failed: %s", e)

    async def add_ticker(self, ticker: str) -> None:
        if self.cache.get(ticker):
            return
        snaps = await fetch_snapshots(self._client, [ticker])      # the immediate one-off fetch
        snap = snaps.get(ticker)
        price = current_price(snap) if snap else None
        if price is None:
            raise UnknownTickerError(ticker)
        self.cache.seed(ticker, price, previous_close(snap))

    async def remove_ticker(self, ticker: str) -> None:
        self.cache.remove(ticker)
```

- Polling failures never touch the cache: the last good prices stay up and SSE keeps streaming them.
- A network error in `add_ticker` is not an invalid ticker. Let `httpx.HTTPError` propagate, and have the route map it to `400 "No price available for XYZ"`, which keeps errors within PLAN.md §8's 400/404/422 set. Only "the API answered and doesn't know this symbol" becomes `UnknownTickerError`.
- `start()` = seed all tickers with one `_poll_once`-style call that uses `cache.seed` instead of `update`, then `self._task = asyncio.create_task(self._run())`.
- `stop()` = cancel the task, `await` it while suppressing `CancelledError`, then `await self._client.aclose()`.

### 10.3 EOD mode

- On entering eod mode, find the latest two trading days with data, `D1` (latest) and `D0` (the one before): start at yesterday, skip Saturdays/Sundays locally without a call, and walk back one day per empty result (a holiday). Usually 2 calls.
- Keep both grouped results in memory (`{ticker: bar}`, ~10k rows each, a few MB).
- Seed: `price = D1[t]["c"]`, `session_open = D0[t]["c"]` (fall back to `D1[t]["o"]` if `D0` lacks it).
- `add_ticker`: look the ticker up in `D1`; **no API call**, which matters at 5 calls/min. Missing → `UnknownTickerError`.
- Hourly refresh: fetch yesterday's grouped bars again; if it is a newer day than `D1`, shift (`D0 = D1`, `D1 = new`) and `cache.update` / `set_session_open` every priced ticker.

## 11. `SimulatorSource` summary

Full design in `MARKET_SIMULATOR.md`. Interface-relevant behaviour:

- `start(tickers)`: seed each ticker (known seed price, or the stable hash price), then start a 500 ms tick task.
- `add_ticker`: seed immediately, no I/O, never raises `UnknownTickerError`.
- `remove_ticker`: drop from cache and from the engine. Re-adding later re-seeds, which resets `session_open` (PLAN.md §6).
- Each tick writes only the tickers that actually moved, via `cache.update`.

## 12. Testing

| What                          | How                                                                                 |
| ----------------------------- | ----------------------------------------------------------------------------------- |
| `normalize_ticker`            | Table test: `" aapl "`→`AAPL`, `brk.b`→`BRK.B`; `TOOLONG`, `A1`, `BRK.BBB`, `""` raise |
| `PriceCache`                  | seed → flat/0 %; update up/down; unchanged price keeps timestamp & direction; update after remove is ignored; snapshot shape matches PLAN.md §8 |
| Interface conformance         | One parametrised test run against both sources: `start` seeds all, `add_ticker` prices before returning and is idempotent, `remove_ticker` drops it |
| `MassiveSource`               | `httpx.MockTransport` with recorded JSON: price chain incl. zeros after the reset, unknown ticker → `UnknownTickerError`, 403 → eod mode, 429 → back-off, failed poll leaves cache intact |
| API routes                    | Use a `FakeSource(MarketDataSource)` with fixed prices set by the test, injected through `app.state.market` |
| SSE                           | Call the generator directly and parse a couple of `data:` lines (avoids flaky streaming in TestClient) |

Never call the real Massive API from unit tests.

## 13. Changes made to PLAN.md

- 2026-12-01: PLAN.md §5/§6 used to say `MASSIVE_POLL_SECONDS=15` "suits the free tier". The free tier has no snapshot endpoint and only end-of-day data, so PLAN.md §6 now describes the snapshot and end-of-day modes in §10 of this document.
