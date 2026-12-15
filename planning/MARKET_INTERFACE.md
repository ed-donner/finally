# Market Data Interface

The unified Python API for stock prices in FinAlly. It uses the Massive API when `MASSIVE_API_KEY` is set and the simulator otherwise. The rest of the backend does not know which one is running.

Most of this already exists in `backend/app/market/`. Parts marked **(change)** are not implemented yet and are listed in §7. Related: [MASSIVE_API.md](MASSIVE_API.md), [MARKET_SIMULATOR.md](MARKET_SIMULATOR.md).

## 1. Design

```
MASSIVE_API_KEY set?
   yes → MassiveDataSource    (polls REST every 15 s) ──┐
   no  → SimulatorDataSource  (steps every 0.5 s)     ──┤ writes
                                                        ▼
                                                   PriceCache
                                                        │ reads
                         ┌──────────────────────────────┼─────────────────────┐
                   SSE stream                   portfolio valuation      trade fills
```

- **Sources push, consumers read.** A source writes to the cache on its own schedule. No request handler ever waits for Massive.
- **One data type leaves the layer:** `PriceUpdate`.
- **One source and one cache per process.** Both are in memory, so run uvicorn with a single worker.

| File | Contents |
|---|---|
| `models.py` | `PriceUpdate` |
| `cache.py` | `PriceCache` |
| `interface.py` | `MarketDataSource` (abstract class) |
| `factory.py` | `create_market_data_source()` |
| `massive_client.py` | `MassiveDataSource` |
| `simulator.py`, `seed_prices.py` | `GBMSimulator`, `SimulatorDataSource` and their constants |
| `stream.py` | `create_stream_router()` for `/api/stream/prices` |

## 2. Public API

```python
from app.market import (
    MarketDataSource, PriceCache, PriceUpdate,
    create_market_data_source, create_stream_router,
)
```

### PriceUpdate

```python
@dataclass(frozen=True, slots=True)
class PriceUpdate:
    ticker: str
    price: float
    previous_price: float    # price at the previous update, not the previous day
    timestamp: float         # Unix seconds

    # computed: change, change_percent, direction ("up" | "down" | "flat")
    def to_dict(self) -> dict: ...    # the SSE shape in PLAN.md §6
```

### PriceCache

| Method | Returns |
|---|---|
| `update(ticker, price, timestamp=None)` | The new `PriceUpdate`. Rounds to 2 decimals and works out `previous_price` |
| `get(ticker)` | `PriceUpdate` or `None` |
| `get_price(ticker)` | `float` or `None` |
| `get_all()` | `dict[str, PriceUpdate]`, a copy |
| `remove(ticker)` | Nothing |
| `version` | A counter the SSE stream uses to detect changes |

`None` means "no price yet". Callers must handle it: the API returns `null`, and a trade fails with `409 no_price`.

### MarketDataSource

```python
class MarketDataSource(ABC):
    async def start(self, tickers: list[str]) -> None: ...   # call once
    async def stop(self) -> None: ...                        # safe to repeat
    async def add_ticker(self, ticker: str) -> None: ...     # no-op if present
    async def remove_ticker(self, ticker: str) -> None: ...  # also clears the cache entry
    def get_tickers(self) -> list[str]: ...
```

How the two implementations differ:

| | Simulator | Massive |
|---|---|---|
| Update interval | 0.5 s | 15 s (`poll_interval`) |
| Price after `add_ticker` | Immediately | After the next poll |
| Unknown ticker | Gets a random starting price | Never gets a price |
| Feed failure | Not applicable | Logged; the last price stays and the next poll retries |

Tickers must already be uppercase and valid when they reach this layer. The API routes do that, following PLAN.md §8.

## 3. Choosing the source

```python
def create_market_data_source(
    price_cache: PriceCache,
    starting_prices: dict[str, float] | None = None,      # (change)
) -> MarketDataSource:
    """Massive if MASSIVE_API_KEY is set and non-empty, otherwise the simulator."""
    api_key = os.environ.get("MASSIVE_API_KEY", "").strip()

    if api_key:
        logger.info("Market data source: Massive API (real data)")
        return MassiveDataSource(api_key=api_key, price_cache=price_cache)

    logger.info("Market data source: GBM Simulator")
    return SimulatorDataSource(price_cache=price_cache, starting_prices=starting_prices)
```

`starting_prices` only matters to the simulator, so it goes through the factory and `start()` stays the same for both sources.

There is no automatic fallback. If the key is set but rejected, prices stay empty and the log says why. Showing simulated prices to someone who asked for real ones would be misleading.

## 4. Using it in the app

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()                                                # schema and seed data first
    positions = load_positions()                             # {ticker: avg_cost}
    tickers = sorted(set(load_watchlist()) | set(positions))

    source = create_market_data_source(cache, starting_prices=positions)
    await source.start(tickers)
    app.state.market_source = source
    try:
        yield
    finally:
        await source.stop()


cache = PriceCache()
app = FastAPI(lifespan=lifespan)
app.include_router(create_stream_router(cache))
# mount the static frontend last, so it does not hide /api routes
```

`init_db`, `load_positions` and `load_watchlist` stand for the database layer, which is not built yet.

### Keeping tracked tickers in sync

The tracked set is watchlist ∪ open positions. One helper, called after every watchlist change or trade has been committed, covers every case:

```python
async def sync_tickers(source: MarketDataSource, wanted: set[str]) -> None:
    current = set(source.get_tickers())
    for ticker in sorted(wanted - current):
        await source.add_ticker(ticker)
    for ticker in sorted(current - wanted):
        await source.remove_ticker(ticker)
```

Removing a held ticker from the watchlist then leaves it priced. Selling a ticker that is no longer watched drops it.

## 5. Massive implementation

The target version of `MassiveDataSource`. `extract_price` is defined in MASSIVE_API.md §3.

```python
class MassiveDataSource(MarketDataSource):
    def __init__(self, api_key: str, price_cache: PriceCache, poll_interval: float = 15.0) -> None:
        self._client = RESTClient(api_key=api_key, retries=0)
        self._cache = price_cache
        self._interval = poll_interval
        self._tickers: list[str] = []
        self._task: asyncio.Task | None = None

    async def start(self, tickers: list[str]) -> None:
        self._tickers = list(tickers)
        await self._poll_once()          # so prices are ready when the app is
        self._task = asyncio.create_task(self._poll_loop(), name="massive-poller")

    async def _poll_loop(self) -> None:
        while True:
            await asyncio.sleep(self._interval)
            await self._poll_once()

    async def _poll_once(self) -> None:
        tickers = list(self._tickers)
        if not tickers:                  # an empty list would fetch the whole market
            return
        try:
            snapshots = await asyncio.to_thread(
                self._client.get_snapshot_all, "stocks", tickers=tickers
            )
        except BadResponse as e:
            logger.error("Massive rejected the request; check MASSIVE_API_KEY and your plan: %s", e)
            return
        except Exception as e:           # keep the loop alive whatever happens
            logger.warning("Massive poll failed, retrying in %.0fs: %s", self._interval, e)
            return

        for snap in snapshots:
            if snap.ticker not in self._tickers:
                continue                 # removed while the request was running
            quote = extract_price(snap)
            if quote is None:
                logger.warning("Massive has no price for %s", snap.ticker)
                continue
            price, timestamp = quote
            self._cache.update(ticker=snap.ticker, price=price, timestamp=timestamp)
```

`stop`, `add_ticker`, `remove_ticker` and `get_tickers` stay as they are in the current code.

## 6. Simulator implementation

`SimulatorDataSource` wraps `GBMSimulator` in an asyncio task that steps every 0.5 seconds and writes each price to the cache. See [MARKET_SIMULATOR.md](MARKET_SIMULATOR.md).

## 7. Changes needed in the current code

PLAN.md §6 lists two changes. This research found that **Massive mode cannot work as written**, for two independent reasons (items 1 and 2). The unit tests miss both, because they mock the client and its response objects.

### Required

| # | File | Problem | Change |
|---|---|---|---|
| 1 | `massive_client.py` | Passes `SnapshotMarketType.STOCKS`, which builds a wrong URL | Pass `"stocks"` |
| 2 | `massive_client.py` | Reads `last_trade.timestamp`, which does not exist. The `AttributeError` is caught, so every ticker is skipped | Use `sip_timestamp`, in nanoseconds |
| 3 | `massive_client.py` | No price without a last trade, as on the Starter plan | Use `extract_price` (in PLAN.md) |
| 4 | `massive_client.py` | A rejected key or plan is logged like any other failure | Separate, clear message (in PLAN.md) |
| 5 | `factory.py`, `simulator.py` | No way to set starting prices | Add `starting_prices` (in PLAN.md) |
| 6 | `pyproject.toml` | Client 2.2.0 ignores its timeouts | Require `massive>=2.14.0` |

### Recommended

| # | File | Problem | Change |
|---|---|---|---|
| 7 | `massive_client.py` | A poll in progress can bring back a ticker that was just removed | Check `self._tickers` before writing |
| 8 | `massive_client.py` | Default retries multiply rate-limited requests | `retries=0` |
| 9 | `cache.py`, `stream.py` | Removing a ticker does not change `version`, and an empty cache sends nothing, so clients can keep showing a removed ticker | Increase `version` in `remove()`, and send `{}` when the cache becomes empty |
| 10 | `stream.py` | The router is a module-level object, so creating two apps (as tests do) can serve the wrong cache | Create the `APIRouter` inside `create_stream_router` |

### Open question

After repeated failed polls, the last price stays in the cache and trades still fill at it. PLAN.md sets no age limit. That is reasonable for a simulation, but a limit must not be based on the quote timestamp: delayed plans are always 15 minutes behind, and quotes stop when the market closes.

## 8. Tests

Build test snapshots from documented JSON with the client's real parser, not `MagicMock`, which accepts any attribute name:

```python
from massive.rest.models import TickerSnapshot

snap = TickerSnapshot.from_dict({
    "ticker": "AAPL",
    "lastTrade": {"p": 191.25, "t": 1768487400_000_000_000},
    "prevDay": {"c": 189.50},
})
assert extract_price(snap) == (191.25, 1768487400.0)
```

Cases to cover:

- Each fallback step: last trade, minute, day, previous day, nothing. Include zero values
- The requested path is `/v2/snapshot/locale/us/markets/stocks/tickers` (point `RESTClient(base=...)` at a local test server)
- A rejected key logs an error, leaves the cache empty and does not stop the loop
- A ticker removed during a poll is not written back
- The factory picks the right source for a set, empty, blank and missing key
- Starting prices apply to held tickers only
- `sync_tickers` keeps held tickers and drops those neither watched nor held
