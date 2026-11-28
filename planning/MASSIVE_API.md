# Massive API (formerly Polygon.io) — Reference for FinAlly

Research notes and code examples for retrieving **real-time** and **end-of-day**
US equity prices for **multiple tickers at once**. This is the input to
`MARKET_INTERFACE.md`, which specifies the abstraction FinAlly codes against.

**How this was verified (2026-11-28):**

- The official docs at `https://massive.com/docs` (endpoint pages fetched directly).
- The installed client source, `massive==2.2.0` (pinned in `backend/uv.lock`):
  method signatures and model field mappings were read from
  `site-packages/massive/rest/`, not recalled.
- Live probes against `api.massive.com` without a key, for the error body shapes.
- A local run that pushed realistic payloads through `TickerSnapshot.from_dict`
  and FinAlly's current poller. See §9.

Anything not verified one of these ways is marked **(unverified)**.

---

## 1. The rebrand

Polygon.io became **Massive** on 30 October 2025.

| Before | After | Notes |
|---|---|---|
| `polygon.io` | `massive.com` | Docs, dashboard and pricing redirect |
| `api.polygon.io` | `api.massive.com` | Both hosts run in parallel during the transition |
| `pip install polygon-api-client` | `pip install massive` | Same classes, same method names |
| `import polygon` | `import massive` | |
| `POLYGON_API_KEY` | `MASSIVE_API_KEY` | Read by the client constructor as its default |

Existing keys keep working. Every URL path (`/v2/...`, `/v3/...`) is unchanged,
so Polygon-era tutorials remain accurate for request and response shapes.

---

## 2. Authentication

```http
GET /v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,MSFT
Host: api.massive.com
Authorization: Bearer <MASSIVE_API_KEY>
```

A query parameter (`?apiKey=...`) also works. Avoid it in server code, because
it leaks the key into access logs.

The Python client sends the Bearer header, plus `Accept-Encoding: gzip`. Its
constructor default is `api_key=os.getenv("MASSIVE_API_KEY")`. If no key is
found it raises `massive.exceptions.AuthError` at construction time, before any
request is made.

> **Gotcha:** that default is evaluated **at import time** (it's a default
> argument). Setting `os.environ["MASSIVE_API_KEY"]` after
> `import massive` has no effect. FinAlly always passes `api_key=`
> explicitly.

Error bodies for a missing or bad key, verified live:

```json
{"status":"ERROR","request_id":"e7e7…","error":"API Key was not provided"}   // HTTP 401
{"status":"ERROR","request_id":"e88d…","error":"Unknown API Key"}            // HTTP 401
```

---

## 3. Plans, entitlements and rate limits

**This section drives FinAlly's design more than any other.**

| Plan | Price (individual) | Rate limit | Recency | History |
|---|---|---|---|---|
| **Stocks Basic** | $0 | **5 requests/min** | **End-of-day only** | 2 years |
| Stocks Starter | $29/mo | Unlimited (soft: stay < 100 req/s) | 15-min delayed | 5 years |
| Stocks Developer | $79/mo | Unlimited | 15-min delayed | 10 years |
| Stocks Advanced | $199/mo | Unlimited | **Real-time** | Full (2003+) |
| Business | Contact sales | Unlimited | Real-time, plus `fmv` | Full |

Prices change. Treat them as a guide. What matters is the **entitlement**
column of the table below.

| Endpoint | Basic (free) | Starter / Developer | Advanced |
|---|---|---|---|
| Full Market Snapshot `/v2/snapshot/.../tickers` (§4.1) | ❌ **not included** | ✅ delayed | ✅ real-time |
| Single Ticker Snapshot (§4.2) | ❌ | ✅ delayed | ✅ real-time |
| Unified Snapshot `/v3/snapshot` (§4.3) | ❌ | ✅ delayed | ✅ real-time |
| Daily Market Summary `/v2/aggs/grouped/...` (§5.1) | ✅ EOD | ✅ | ✅ |
| Previous Day Bar `/v2/aggs/ticker/{t}/prev` (§5.2) | ✅ EOD | ✅ | ✅ |
| Daily Open/Close `/v1/open-close/{t}/{date}` (§5.3) | ✅ EOD | ✅ | ✅ |
| Custom Bars `/v2/aggs/ticker/{t}/range/...` (§5.4) | ✅ EOD | ✅ | ✅ |
| Last Trade `/v2/last/trade/{t}` | ❌ | ❌ | ✅ |

### Consequences for FinAlly

1. **A free key cannot get intraday prices.** An earlier version of
   `PLAN.md` §6 said "Free tier (5 calls/min): poll every 15 seconds", which
   assumed the snapshot works on the free tier. It doesn't: the snapshot call
   returns **403 NOT_AUTHORIZED** on Basic. (`PLAN.md` has since been
   corrected.) With a free key, the best available data is **the most recent
   session's closing prices**, which change once a day. Polling them every 15s
   wastes the budget and moves nothing on screen.
2. The realistic modes are therefore:
   - **Snapshot mode** (Starter and above): poll the multi-ticker snapshot
     every 2–15s. One request covers every ticker. Delayed or real-time
     depending on plan.
   - **EOD mode** (Basic): one *Daily Market Summary* call returns the close
     for **every US ticker**. Refresh it rarely (hourly). It also doubles as
     the symbol universe for watchlist validation.
3. **Every poll must be a single request covering all tracked tickers.** On
   Basic, 5 req/min means one request per 12s at the absolute limit. Per-ticker
   endpoints (§5.2, §5.3) are only usable for one-off lookups.

`MARKET_INTERFACE.md` §6 specifies how the data source detects its tier at
startup and picks a mode.

---

## 4. Snapshot endpoints (Starter and above): current prices

### 4.1 Full Market Snapshot: *the primary real-time endpoint*

```
GET /v2/snapshot/locale/us/markets/stocks/tickers
```

| Param | Type | Notes |
|---|---|---|
| `tickers` | comma-separated string | e.g. `AAPL,MSFT,TSLA`. **Case-sensitive**, so always send upper-case. **Omit it and you get every US ticker** (a very large response), so always pass it. No documented maximum count. |
| `include_otc` | bool | Default `false`. |

Response (from the docs; abridged to one ticker):

```json
{
  "status": "OK",
  "count": 1,
  "tickers": [{
    "ticker": "AAPL",
    "todaysChange": -0.124,
    "todaysChangePerc": -0.601,
    "updated": 1605192894630916600,
    "day":     {"o": 20.64, "h": 20.64, "l": 20.506, "c": 20.506, "v": 37216, "vw": 20.616},
    "prevDay": {"o": 20.79, "h": 21,    "l": 20.5,   "c": 20.63,  "v": 292738, "vw": 20.6939},
    "min":     {"av": 37216, "o": 20.506, "h": 20.506, "l": 20.506, "c": 20.506,
                "v": 5000, "vw": 20.5105, "n": 1, "t": 1684428600000},
    "lastTrade": {"p": 20.506, "s": 2416, "t": 1605192894630916600, "x": 4,
                  "i": "71675577320245", "c": [14, 41]},
    "lastQuote": {"P": 20.6, "S": 22, "p": 20.5, "s": 13, "t": 1605192959994246100}
  }]
}
```

Newer responses also carry decimal-string twins (`dv`, `ds`, `dav`) for
fractional volumes. The client ignores them.

**Compact keys:** `o h l c` = open/high/low/close, `v` volume, `vw` VWAP, `n`
trade count, `av` accumulated day volume, `t` timestamp (see §6).
`lastTrade`: `p` price, `s` size, `t` SIP timestamp, `x` exchange, `i` id,
`c` conditions. `lastQuote`: `p`/`s` bid price/size, `P`/`S` ask price/size.

`lastTrade` and `lastQuote` appear **only if the plan includes them**. Don't
assume they exist even on a paid plan.

**Daily reset:** snapshot data is **cleared at 3:30 AM ET** and repopulates as
exchanges report, from about 4:00 AM ET. (The client's docstring says
"12am EST", but the live docs say 3:30 AM.) In that window `day` is empty or
zeroed, and only `prevDay` is meaningful.

**Which field is "the current price"?** Take the first usable value from this
list:

1. `lastTrade.p`: the latest print. Best while the market is open.
2. `min.c`: close of the latest minute bar.
3. `day.c`: today's running close. **Skip it if it is `0`**, which happens
   after the 3:30 AM reset.
4. `prevDay.c`: the previous session's close. The only meaningful value
   overnight.

**Previous close** (the baseline for the watchlist's "daily change %") is
`prevDay.c`. `todaysChangePerc` is precomputed against it.

### 4.2 Single Ticker Snapshot

```
GET /v2/snapshot/locale/us/markets/stocks/tickers/{stocksTicker}
```

Same payload, wrapped in a `ticker` object instead of a `tickers` array. Use it
to validate one symbol a user types: one ticker, one call.

### 4.3 Unified Snapshot (v3)

```
GET /v3/snapshot?ticker.any_of=AAPL,MSFT&limit=250
```

A cross-asset endpoint with a friendlier decoded shape (`last_trade.price`,
`session.previous_close`, `session.change_percent`, `market_status` ∈
`open | closed | early_trading | late_trading`, and `timeframe` ∈
`REAL-TIME | DELAYED`). Unknown symbols come back as **inline error rows**,
`{"ticker":"TSLAAPL","error":"NOT_FOUND","message":"Ticker not found."}`,
instead of being silently dropped, which is nice for validation.

Limits: `ticker.any_of` takes **at most 250** symbols. `limit` **defaults to
10** (max 250), and results paginate via `next_url`.

> **Gotcha:** forget `limit` and a 15-ticker watchlist silently returns 10
> rows on the first page. The client's `list_universal_snapshots` paginates
> automatically, so each extra page is another request against the rate limit.

FinAlly uses v2 (§4.1). It's one request with no pagination, the client
returns a plain list, and `prevDay` is inline. v3 is noted as an alternative.

### 4.4 WebSockets: explicitly not used

`wss://socket.massive.com/stocks` needs a paid plan and a second connection
lifecycle. `PLAN.md` §6 mandates REST polling.

---

## 5. Aggregate endpoints (all plans, including free): end-of-day prices

### 5.1 Daily Market Summary (grouped daily): *the primary EOD endpoint*

```
GET /v2/aggs/grouped/locale/us/market/stocks/{date}?adjusted=true
```

**One request returns the OHLC bar for every US stock on `date`.** This is the
only multi-ticker endpoint on the free tier. Filtering to the tracked tickers
happens client-side.

| Param | Notes |
|---|---|
| `date` | `YYYY-MM-DD`. A weekend or holiday returns `resultsCount: 0` and an empty or missing `results`. |
| `adjusted` | Default `true` (split-adjusted). |
| `include_otc` | Default `false`. |

```json
{
  "status": "OK", "adjusted": true, "queryCount": 3, "resultsCount": 3,
  "request_id": "…",
  "results": [
    {"T": "AAPL", "o": 26.07, "h": 26.25, "l": 25.91, "c": 25.9102,
     "v": 4369, "vw": 26.0407, "n": 74, "t": 1602705600000}
  ]
}
```

Here `T` is the ticker, and `t` is a **millisecond** timestamp for the end of
the window. The response holds roughly 10–12k rows, a few hundred KB gzipped.
That's fine at one call an hour.

**Finding the latest completed session.** On Basic, the current day is
generally not available until after the close, and weekends and holidays are
empty. Walk backwards from yesterday until a non-empty result comes back. For
example, on Saturday 2026-11-28: try 11-27 (Friday's half-day session), which
returns data, and stop. Allow for up to 4 empty days (a holiday next to a
weekend). Each attempt is one request.

### 5.2 Previous Day Bar

```
GET /v2/aggs/ticker/{stocksTicker}/prev?adjusted=true
```

```json
{"status":"OK","ticker":"AAPL","adjusted":true,"queryCount":1,"resultsCount":1,
 "results":[{"T":"AAPL","o":115.55,"h":117.59,"l":114.13,"c":115.97,
             "v":131704427,"vw":116.3058,"t":1605042000000}]}
```

**One ticker per call.** Good for a single lookup, such as seeding one newly
added ticker. Never use it as the steady-state poll: 10 tickers would take 10
requests, two minutes of free-tier budget.

### 5.3 Daily Open/Close

```
GET /v1/open-close/{stocksTicker}/{date}?adjusted=true
```

One ticker and one date. Returns `open`, `close`, `high`, `low`, `volume`,
plus `preMarket` and `afterHours` prices. Useful only if after-hours pricing is
ever wanted.

### 5.4 Custom Bars: historical backfill

```
GET /v2/aggs/ticker/{t}/range/{multiplier}/{timespan}/{from}/{to}?adjusted=true&sort=asc&limit=5000
```

`timespan` ∈ `second | minute | hour | day | week | month | quarter | year`.
Paginates via `next_url`. **Not needed for the MVP:** `PLAN.md` §10 accumulates
chart history on the frontend from SSE. It's the natural upgrade path if
pre-filled charts are ever wanted.

---

## 6. Timestamps: three units in one API

| Where | Unit | Example (digits) |
|---|---|---|
| `lastTrade.t`, `lastQuote.t`, snapshot `updated` (SIP times) | **nanoseconds** | `1605192894630916600` (19) |
| Bar `t` in `day`/`prevDay`/`min`, grouped and prev results | **milliseconds** | `1602705600000` (13) |
| Python `time.time()`, FinAlly `PriceUpdate.timestamp` | **seconds** (float) | `1602705600.0` (10) |

Normalize by magnitude at the boundary:

```python
def to_unix_seconds(raw: int | float | None) -> float | None:
    """Normalize a Massive timestamp (ns, µs, ms or s) to Unix seconds."""
    if not raw:
        return None
    raw = float(raw)
    if raw >= 1e17:   # nanoseconds
        return raw / 1e9
    if raw >= 1e14:   # microseconds
        return raw / 1e6
    if raw >= 1e11:   # milliseconds
        return raw / 1e3
    return raw        # already seconds
```

(Numeric thresholds avoid `len(str(...))`, which misbehaves on floats like
`1.6e18`.)

---

## 7. The official Python client (`massive` 2.2.0)

```python
from massive import RESTClient
from massive.rest.models import SnapshotMarketType

client = RESTClient(api_key=key, retries=0, connect_timeout=5.0, read_timeout=10.0)
```

Constructor defaults: `connect_timeout=10.0`, `read_timeout=10.0`,
`retries=3`, `base="https://api.massive.com"`, `pagination=True`. Also
`trace=True` (logs URLs with the key redacted) and `custom_json=orjson`.

### Key facts

- **Synchronous.** Built on `urllib3`, with no async variant. Call it via
  `asyncio.to_thread(...)` from FastAPI, or it freezes the event loop and
  every SSE stream with it.
- `get_*` returns a model or a list. `list_*` returns an auto-paginating
  iterator, so each page is a request.
- Every model field is `Optional`. Missing JSON keys become `None`, never
  `AttributeError`.

### Error behaviour (read from `rest/base.py`; matters for the rate budget)

| Situation | What the client does |
|---|---|
| No key at construction | raises `massive.exceptions.AuthError` |
| HTTP 413/429/499/500/502/503/504 | **Retries internally** (`urllib3.Retry`, `backoff_factor=0.1`, honours `Retry-After`). Once retries run out it raises **`urllib3.exceptions.MaxRetryError`**, not `BadResponse`. |
| Any other non-200 (401, 403, 404) | raises `massive.exceptions.BadResponse(body_text)`. The exception has **no status attribute**, so you classify it by parsing the JSON body. |
| Connect/read timeout | `urllib3` raises `MaxRetryError` / `TimeoutError` subclasses |

> **Budget gotcha:** with the default `retries=3`, a single 429 turns into
> **four** requests, nearly the whole free-tier minute. Construct the poller's
> client with **`retries=0`**. The poll loop is the retry mechanism: it skips
> the cycle and tries again next interval.

The 403 body has the Polygon-era shape (**unverified** against the live API,
because verifying it needs a free key):

```json
{"status":"NOT_AUTHORIZED","request_id":"…","message":"You are not entitled to this data. Please upgrade your plan at https://massive.com/pricing"}
```

Classify defensively. Match `"NOT_AUTHORIZED"` or `"not entitled"`
(case-insensitive) anywhere in `str(exc)`:

```python
import json
from massive.exceptions import BadResponse

def classify(exc: Exception) -> str:
    """'auth' | 'entitlement' | 'rate_limit' | 'transient'"""
    text = str(exc)
    if isinstance(exc, BadResponse):
        try:
            body = json.loads(text)
        except ValueError:
            body = {}
        status = str(body.get("status", "")).upper()
        if status == "NOT_AUTHORIZED" or "not entitled" in text.lower():
            return "entitlement"
        if "api key" in text.lower():
            return "auth"
    if "429" in text:
        return "rate_limit"
    return "transient"
```

### Calls relevant to FinAlly, with the exact signatures

```python
# Multi-ticker snapshot: one HTTP request (Starter+)
snaps = client.get_snapshot_all(
    SnapshotMarketType.STOCKS,           # market_type, first positional arg (required)
    tickers=["AAPL", "GOOGL", "MSFT"],   # list is joined with commas by the client
)                                         # -> list[TickerSnapshot]

# Single ticker snapshot (Starter+): symbol validation
snap = client.get_snapshot_ticker(SnapshotMarketType.STOCKS, "AAPL")   # -> TickerSnapshot

# Whole-market EOD bars for one date: one HTTP request (all plans)
bars = client.get_grouped_daily_aggs("2026-11-27", adjusted=True)     # -> list[GroupedDailyAgg]

# Previous close, one ticker (all plans)
prev = client.get_previous_close_agg("AAPL")   # -> PreviousCloseAgg (note: *_agg suffix)

# Open/close + pre/after-hours, one ticker, one date (all plans)
oc = client.get_daily_open_close_agg("AAPL", "2026-11-27")            # -> DailyOpenCloseAgg

# Historical bars (auto-paginating iterator)
bars = list(client.list_aggs("AAPL", 5, "minute", "2026-11-20", "2026-11-27"))
```

### Parsed model fields (JSON key → attribute)

`TickerSnapshot`: `ticker`, `day: Agg`, `prev_day: Agg` (`prevDay`),
`min: MinuteSnapshot`, `last_trade: LastTrade` (`lastTrade`),
`last_quote: LastQuote`, `todays_change`, `todays_change_percent`
(`todaysChangePerc`), `updated` (ns), `fair_market_value` (`fmv`).

`LastTrade`: **`price`** (`p`), `size` (`s`), **`sip_timestamp`** (`t`, ns),
`participant_timestamp` (`y`), `trf_timestamp` (`f`), `exchange` (`x`),
`conditions` (`c`), `id` (`i`), `tape` (`z`). **There is no `timestamp`
attribute.**

`Agg` (`day`, `prev_day`) and `MinuteSnapshot` (`min`): `open`, `high`, `low`,
`close`, `volume`, `vwap`, `timestamp` (ms), `transactions`.
`MinuteSnapshot` adds `accumulated_volume` (`av`).

`GroupedDailyAgg`: **`ticker`** (`T`), `open`, `high`, `low`, `close`,
`volume`, `vwap`, `timestamp` (ms), `transactions`.

`PreviousCloseAgg`: `ticker` (`T`), `close`, `open`, `high`, `low`,
`timestamp`, `volume`, `vwap`.

---

## 8. Worked examples

### 8.1 Real-time / delayed: snapshot poll (Starter+)

```python
import asyncio, logging
from massive import RESTClient
from massive.rest.models import SnapshotMarketType

log = logging.getLogger(__name__)


def extract(snap) -> tuple[float, float | None, float | None] | None:
    """(price, unix_seconds, previous_close) from a TickerSnapshot, or None."""
    prev_close = snap.prev_day.close if snap.prev_day and snap.prev_day.close else None
    lt = snap.last_trade
    if lt and lt.price:
        return lt.price, to_unix_seconds(lt.sip_timestamp), prev_close
    for bar in (snap.min, snap.day, snap.prev_day):
        if bar and bar.close:                       # skips None *and* 0.0 (post-reset)
            return bar.close, to_unix_seconds(bar.timestamp), prev_close
    return None


def fetch_snapshot(client: RESTClient, tickers: list[str]) -> dict[str, tuple]:
    out = {}
    for snap in client.get_snapshot_all(SnapshotMarketType.STOCKS, tickers=tickers):
        if snap.ticker and (row := extract(snap)):
            out[snap.ticker] = row
    return out


async def poll_forever(key: str, tickers: list[str], interval: float = 5.0):
    client = RESTClient(api_key=key, retries=0)
    while True:
        try:
            prices = await asyncio.to_thread(fetch_snapshot, client, tickers)
            log.info("priced %d/%d", len(prices), len(tickers))
        except Exception as exc:
            log.warning("poll failed (%s): %s", classify(exc), exc)
        await asyncio.sleep(interval)
```

### 8.2 End-of-day: grouped daily (all plans, including free)

```python
from datetime import date, timedelta


def latest_session_closes(client: RESTClient, max_lookback: int = 5
                          ) -> tuple[date, dict[str, float]]:
    """Walk back from yesterday to the latest session with data.
    Returns (session_date, {ticker: close}) for the WHOLE market."""
    d = date.today()
    for _ in range(max_lookback):
        d -= timedelta(days=1)
        bars = client.get_grouped_daily_aggs(d.isoformat(), adjusted=True)
        closes = {b.ticker: b.close for b in bars if b.ticker and b.close}
        if closes:
            return d, closes
    raise LookupError(f"no session found in the last {max_lookback} days")


session, closes = latest_session_closes(RESTClient(api_key=key, retries=0))
watch = {t: closes.get(t) for t in ["AAPL", "MSFT", "NOTREAL"]}   # NOTREAL -> None
```

`closes` covers the entire market, so it's also the symbol universe. A ticker
that's missing from it isn't a listed US stock, or didn't trade that day.

### 8.3 Raw HTTP, no client library

```python
import httpx

async def snapshot_raw(key: str, tickers: list[str]) -> dict[str, float]:
    async with httpx.AsyncClient(base_url="https://api.massive.com", timeout=10) as http:
        r = await http.get(
            "/v2/snapshot/locale/us/markets/stocks/tickers",
            params={"tickers": ",".join(t.upper() for t in tickers)},
            headers={"Authorization": f"Bearer {key}"},
        )
        r.raise_for_status()            # 401 / 403 / 429 surface here with real status codes
        out = {}
        for t in r.json().get("tickers", []):
            for src in ("lastTrade", "min", "day", "prevDay"):
                px = (t.get(src) or {}).get("p" if src == "lastTrade" else "c")
                if px:
                    out[t["ticker"]] = px
                    break
        return out
```

`httpx` would give real status codes and native async. It isn't adopted
because the `massive` client is already a dependency and the models remove the
key-decoding. Keep this pattern in mind if the client's error handling becomes
a problem.

---

## 9. Defects in the current `massive_client.py` (verified)

A real-shaped payload run through `TickerSnapshot.from_dict` and then
`MassiveDataSource._poll_once` left the **cache empty**:

```
Skipping snapshot for AAPL: 'LastTrade' object has no attribute 'timestamp'
Skipping snapshot for MSFT: 'NoneType' object has no attribute 'price'   # market-closed snapshot
cache after poll: {}
```

Meanwhile all 73 backend tests pass, because `test_massive.py` builds
`MagicMock` snapshots that set `last_trade.timestamp`, a field the real model
doesn't have. The defects:

1. It reads `last_trade.timestamp / 1000.0`. The field is `sip_timestamp`, and
   it's in **nanoseconds**.
2. There's no fallback when `last_trade` is `None` (closed market, plan
   without trades). It should use `min → day → prev_day`.
3. It assumes the snapshot endpoint is entitled. On a free key every poll
   gets 403, logged as a generic error forever.
4. `RESTClient` uses the default `retries=3`, so each 429 costs 4 requests.

The fixes are specified in `MARKET_INTERFACE.md` §6. The tests must build
inputs with `TickerSnapshot.from_dict({...})` from real JSON, never
`MagicMock`, so the models enforce real field names.

---

## 10. Error-handling policy for FinAlly

| Condition | Response |
|---|---|
| 401 (`auth`) | Log **once** at ERROR. Stop polling and mark the source unhealthy, because retrying won't fix a bad key. Prices freeze at the last cached values. |
| 403 (`entitlement`) on the snapshot | Switch to **EOD mode** (§5.1), once, and log at WARNING. |
| 429 (`rate_limit`) | Skip the cycle. Double the interval for the next cycle (capped at 60s), then return to normal. |
| 5xx / timeout (`transient`) | Skip the cycle, retry at the normal interval. |
| Ticker absent from the response | Keep the last cached price, and log at DEBUG. |
| `last_trade` is `None`, or `day.c` is `0` | Fall back to `min → day → prev_day` (§4.1). |

The governing rule is that **a market data failure never takes down the app.**
Stale prices are better than a blank terminal.

---

## 11. Decisions summary

| Decision | Choice | Why |
|---|---|---|
| Package | `massive` 2.x | Current name. The env var already matches `PLAN.md` |
| Transport | REST polling | `PLAN.md` §6. WebSockets need a paid plan |
| Paid-tier endpoint | `get_snapshot_all(STOCKS, tickers=…)` | One request for all tickers, with current price and previous close |
| Free-tier endpoint | `get_grouped_daily_aggs(date)` | The only multi-ticker endpoint on Basic. Gives the whole market |
| Tier detection | Try the snapshot once. 403 means EOD mode | No plan-introspection endpoint exists |
| Poll interval | Snapshot: 15s default (env-overridable, 2s min). EOD: 1h | Budget, and how often the data actually changes |
| Client retries | `retries=0` | The poll loop retries. Avoids 4× budget burn |
| Blocking | `asyncio.to_thread` | The client is synchronous |
| Price field | `last_trade.price → min.close → day.close → prev_day.close` | Works in and out of market hours |
| Timestamps | Magnitude-based normalization to Unix seconds | ns, ms and s appear in one payload |

---

## Sources

- [Massive docs home](https://massive.com/docs)
- [Full Market Snapshot](https://massive.com/docs/rest/stocks/snapshots/full-market-snapshot)
- [Single Ticker Snapshot](https://massive.com/docs/rest/stocks/snapshots/single-ticker-snapshot)
- [Unified Snapshot (v3)](https://massive.com/docs/rest/stocks/snapshots/unified-snapshot)
- [Daily Market Summary (grouped daily)](https://massive.com/docs/rest/stocks/aggregates/daily-market-summary)
- [Previous Day Bar](https://massive.com/docs/rest/stocks/aggregates/previous-day-bar)
- [Request limit (knowledge base)](https://massive.com/knowledge-base/article/what-is-the-request-limit-for-massives-restful-apis)
- [Pricing](https://massive.com/pricing)
- [massive-com/client-python](https://github.com/massive-com/client-python). Installed source `massive==2.2.0` was read directly.
- [Forum: Stocks Basic and the current day](https://forum.polygon.technology/t/does-the-aggs-ticker-with-stocks-basic-not-include-the-current-day/20666)
