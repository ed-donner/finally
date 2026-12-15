# Massive API Reference

How to get real-time and end-of-day prices for multiple US stocks from Massive (formerly Polygon.io), and which calls FinAlly uses.

Researched 2026-12-14 from the official docs and from the source of the `massive` Python client, versions 2.2.0 (pinned in `backend/uv.lock`) and 2.14.0 (latest). This replaces `archive/MASSIVE_API.md`, which has wrong field names and timestamp units.

**What was not tested:** no live call was made with a valid key. The code examples follow the documented responses and the client source but have not been executed. The `401` response below was observed from the live API.

## 1. Summary

| Need | Call | API calls for N tickers | Cheapest plan |
|---|---|---|---|
| Latest price, many tickers (**FinAlly uses this**) | `get_snapshot_all("stocks", tickers=[...])` | 1 | Starter |
| Latest price, alternative | `list_universal_snapshots(ticker_any_of=[...])` | 1 per 250 | Starter |
| End-of-day bars, whole market for one date | `get_grouped_daily_aggs(date)` | 1 | Basic (free) |
| Previous day's bar, one ticker | `get_previous_close_agg(ticker)` | N | Basic (free) |
| Daily history, one ticker | `list_aggs(ticker, 1, "day", from_, to)` | N | Basic (free) |

Three things to know first:

1. **The free plan has no snapshot access.** It only gives end-of-day data, so it cannot drive a live price stream. Without a paid plan, use the simulator.
2. **Pass `"stocks"` as a string, never `SnapshotMarketType.STOCKS`.** The enum produces a wrong URL (§4).
3. **The last trade time is `last_trade.sip_timestamp`, in nanoseconds.** There is no `last_trade.timestamp`.

## 2. Basics

| | |
|---|---|
| Base URL | `https://api.massive.com` |
| Authentication | `Authorization: Bearer <key>` header (preferred) or `?apiKey=<key>` |
| Python package | `massive`, imported as `from massive import RESTClient` |
| Tickers | Case-sensitive, uppercase |

The client is synchronous. In async code, call it through `asyncio.to_thread`.

```python
import os
from massive import RESTClient

client = RESTClient(api_key=os.environ["MASSIVE_API_KEY"], retries=0)
```

If `api_key` is omitted, the client uses the `MASSIVE_API_KEY` value that was set when `massive` was first imported. Pass it explicitly to avoid depending on import order. `retries=0` is explained in §7.

### Plans

| Plan | Snapshot | Last trade in snapshot | Recency | Daily history | REST limit |
|---|---|---|---|---|---|
| Stocks Basic (free) | No | No | End of day | 2 years | 5 requests/minute |
| Stocks Starter | Yes | No | 15 min delayed | 5 years | None |
| Stocks Developer | Yes | Yes | 15 min delayed | 10 years | None |
| Stocks Advanced | Yes | Yes | Real-time | All | None |

- "Last trade in snapshot" is inferred: the snapshot docs say `lastTrade` is returned only if the plan includes trades, and the last-trade endpoint lists Starter as not included.
- Limits apply per asset class, and extra API keys do not raise them.
- Check current prices at [massive.com/pricing](https://massive.com/pricing?product=stocks).

## 3. Latest prices for multiple tickers

`GET /v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,MSFT`

| Parameter | Notes |
|---|---|
| `tickers` | Comma-separated. **Empty returns the whole market (10,000+ tickers)**, so never call it with an empty list |
| `include_otc` | Default `false` |

```python
snapshots = client.get_snapshot_all("stocks", tickers=["AAPL", "MSFT", "NVDA"])

for snap in snapshots:
    print(snap.ticker, snap.last_trade, snap.min, snap.day, snap.prev_day)
```

The same request with curl:

```bash
curl -H "Authorization: Bearer $MASSIVE_API_KEY" \
  "https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,MSFT"
```

### Response

Documentation sample, shortened:

```json
{
  "count": 1,
  "status": "OK",
  "tickers": [{
    "ticker": "BCAT",
    "day":       {"o": 20.64, "h": 20.64, "l": 20.506, "c": 20.506, "v": 37216, "vw": 20.616},
    "min":       {"o": 20.506, "h": 20.506, "l": 20.506, "c": 20.506, "v": 5000, "av": 37216, "t": 1684428600000},
    "prevDay":   {"o": 20.79, "h": 21, "l": 20.5, "c": 20.63, "v": 292738, "vw": 20.6939},
    "lastTrade": {"p": 20.506, "s": 2416, "x": 4, "t": 1605192894630916600},
    "lastQuote": {"p": 20.5, "s": 13, "P": 20.6, "S": 22, "t": 1605192959994246100},
    "todaysChange": -0.124,
    "todaysChangePerc": -0.601,
    "updated": 1605192894630916600
  }]
}
```

### Field mapping

| JSON | Python | Notes |
|---|---|---|
| `lastTrade.p` | `snap.last_trade.price` | `last_trade` is `None` without trade access |
| `lastTrade.t` | `snap.last_trade.sip_timestamp` | **Nanoseconds** |
| `min.c` | `snap.min.close` | Latest minute bar |
| `min.t` | `snap.min.timestamp` | **Milliseconds** |
| `day.c` | `snap.day.close` | The daily bar so far; no timestamp |
| `prevDay.c` | `snap.prev_day.close` | Previous day's close; no timestamp |
| `updated` | `snap.updated` | **Nanoseconds** |
| `todaysChangePerc` | `snap.todays_change_percent` | Change from the previous day |
| `lastQuote.p` / `.P` | `snap.last_quote.bid_price` / `.ask_price` | `None` without quote access |

The docs do not state the timestamp units. They are read from the size of the sample values: 19 digits is nanoseconds and 13 digits is milliseconds.

### Extracting a usable price

Any block can be missing, depending on the plan and time of day. Take the first usable value, in the order set by PLAN.md §6, and pair it with its own timestamp:

```python
import math
import time

NANOS = 1_000_000_000
MILLIS = 1_000


def extract_price(snap) -> tuple[float, float] | None:
    """Return (price, unix_seconds) from a TickerSnapshot, or None if nothing is usable."""
    trade, minute, day, prev = snap.last_trade, snap.min, snap.day, snap.prev_day
    updated = snap.updated / NANOS if snap.updated else None

    candidates = [
        (trade and trade.price, trade and trade.sip_timestamp and trade.sip_timestamp / NANOS),
        (minute and minute.close, minute and minute.timestamp and minute.timestamp / MILLIS),
        (day and day.close, updated),
        (prev and prev.close, updated),
    ]
    for price, timestamp in candidates:
        if price and math.isfinite(price) and price > 0:
            return float(price), timestamp or time.time()
    return None
```

Zero is treated as missing, because bars can be empty after the daily reset.

### Daily reset

Since 2026-12-06, snapshot data is cleared each day before the overnight session opens at **9:00 PM ET**, and fills again as trades arrive. Older text, including the client's docstrings, still says midnight. Shortly after the reset, expect `prev_day` to be the only usable block for quiet tickers.

## 4. The `SnapshotMarketType` trap

`get_snapshot_all` accepts `SnapshotMarketType.STOCKS` according to its type hints, but the client source does this:

```python
if market_type == SnapshotMarketType.STOCKS.value:   # enum == "stocks" is False
    return "us"
return "global"
...
url = f"/v2/snapshot/locale/{locale}/markets/{market_type}/tickers"
```

`SnapshotMarketType` is a plain `Enum`, so the enum member builds this path:

```
/v2/snapshot/locale/global/markets/SnapshotMarketType.STOCKS/tickers    # wrong
/v2/snapshot/locale/us/markets/stocks/tickers                           # "stocks"
```

Both 2.2.0 and 2.14.0 have this problem. **The current `backend/app/market/massive_client.py` passes the enum**; see MARKET_INTERFACE.md §7.

## 5. Alternative: unified snapshot

`GET /v3/snapshot?ticker.any_of=AAPL,MSFT&limit=250`

```python
for snap in client.list_universal_snapshots(ticker_any_of=["AAPL", "MSFT"], limit=250):
    if snap.error:
        print(snap.ticker, "failed:", snap.message)
    elif snap.session:
        print(snap.ticker, snap.session.price, snap.session.previous_close, snap.market_status)
```

- At most 250 tickers per request. The default `limit` is 10, which means one request per 10 tickers
- Reports unknown tickers through `error` and `message`
- Returns `market_status`: `open`, `closed`, `early_trading`, `late_trading` or `overnight_trading`
- Price fields are omitted for a ticker that has not traded in the current session, leaving only `previous_close`
- Same plan access as the v2 snapshot

FinAlly uses the v2 endpoint: one call covers every ticker, and it includes the minute and previous-day bars needed for the fallback.

## 6. End-of-day prices

All of these work on the free plan. Prices are adjusted for splits unless `adjusted=False`.

### All tickers for one date (best for multiple tickers)

`GET /v2/aggs/grouped/locale/us/market/stocks/{date}`

There is no ticker filter. One call returns every US stock, and you pick the ones you need. Weekends and holidays return no results, so step back to the last trading day:

```python
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


def latest_closes(client, tickers: list[str], max_days_back: int = 5) -> dict[str, float]:
    """Closing prices for the most recent completed trading day."""
    wanted = set(tickers)
    today = datetime.now(ZoneInfo("America/New_York")).date()
    for back in range(1, max_days_back + 1):
        bars = client.get_grouped_daily_aggs((today - timedelta(days=back)).isoformat())
        if bars:
            return {bar.ticker: bar.close for bar in bars if bar.ticker in wanted}
    return {}
```

The search starts from yesterday, because today's bar is not final until the session ends. With `max_days_back=5`, the worst case uses the free plan's whole 5 requests for that minute.

```json
{"status": "OK", "resultsCount": 3, "adjusted": true, "results": [
  {"T": "VSAT", "o": 34.9, "h": 35.47, "l": 34.21, "c": 34.24, "v": 312583, "vw": 34.4736, "n": 4966, "t": 1602705600000}
]}
```

### One ticker, previous day

`GET /v2/aggs/ticker/{ticker}/prev`

```python
bars = client.get_previous_close_agg("AAPL")   # a list with one item
if bars:
    print(bars[0].close)
```

### One ticker, date range

`GET /v2/aggs/ticker/{ticker}/range/{multiplier}/{timespan}/{from}/{to}`

```python
for bar in client.list_aggs("AAPL", 1, "day", "2026-11-01", "2026-11-30", limit=50000):
    print(bar.timestamp, bar.open, bar.high, bar.low, bar.close, bar.volume)
```

`list_aggs` follows pagination automatically. `from_` and `to` are inclusive. `limit` counts base bars (default 5000, maximum 50000).

Since 2026-12-07, daily bars here are timestamped at 9:00 PM ET on the **prior evening**, when the overnight session opens. Converting `timestamp` directly to a date therefore gives the day before the trading day.

### One ticker, one date, with extended hours

`GET /v1/open-close/{ticker}/{date}`

```python
day = client.get_daily_open_close_agg("AAPL", "2026-12-11")
print(day.open, day.close, day.pre_market, day.after_hours)
```

## 7. Errors

| HTTP | Meaning | Raised by the client |
|---|---|---|
| 401 | Missing or unknown key | `massive.exceptions.BadResponse` |
| 403 | Plan does not include the endpoint | `BadResponse` |
| 429 | Over the request limit | `urllib3.exceptions.MaxRetryError` |
| 413, 499, 500, 502, 503, 504 | Server or gateway problem | `MaxRetryError` |
| Network failure | | `MaxRetryError` |
| No key given | | `massive.exceptions.AuthError`, from the constructor |

Observed for an invalid key:

```json
{"status": "ERROR", "request_id": "…", "error": "Unknown API Key"}
```

The 403 row was not observed. It is the expected response for a plan without access.

`BadResponse` carries only the response body as text, with no status code attribute.

```python
from massive.exceptions import BadResponse
from urllib3.exceptions import HTTPError

try:
    snapshots = client.get_snapshot_all("stocks", tickers=tickers)
except BadResponse as e:
    logger.error("Massive rejected the request; check MASSIVE_API_KEY and your plan: %s", e)
except HTTPError as e:      # parent of MaxRetryError
    logger.warning("Massive is unavailable, retrying on the next poll: %s", e)
```

**Retries.** The default `retries=3` turns one rate-limited request into four, all counted against the limit. A polling loop already retries on its next cycle, so use `retries=0`.

**Timeouts.** Version 2.2.0 accepts `connect_timeout` and `read_timeout` but never passes them to urllib3, so a stalled connection can block a poll indefinitely. Version 2.14.0 applies them (10 seconds each by default). Upgrade:

```bash
cd backend
uv add "massive>=2.14.0"
```

## 8. How FinAlly uses it

- One `get_snapshot_all("stocks", tickers=...)` call every 15 seconds, covering watchlist ∪ open positions
- `extract_price` picks the price, and the result goes into the shared `PriceCache`
- Paid plans have no request limit, so the interval can go as low as 2 seconds. On a 15-minute delayed plan, faster polling gives smoother movement but not fresher prices
- A missing ticker in the response means it is unknown or has no data. Its price stays empty

Massive also offers WebSocket streams, but PLAN.md chooses REST polling for simplicity.

## Sources

- [Full market snapshot](https://massive.com/docs/rest/stocks/snapshots/full-market-snapshot)
- [Unified snapshot](https://massive.com/docs/rest/stocks/snapshots/unified-snapshot)
- [Last trade](https://massive.com/docs/rest/stocks/trades-quotes/last-trade)
- [Daily market summary](https://massive.com/docs/rest/stocks/aggregates/daily-market-summary)
- [Previous day bar](https://massive.com/docs/rest/stocks/aggregates/previous-day-bar)
- [Custom bars](https://massive.com/docs/rest/stocks/aggregates/custom-bars)
- [Daily ticker summary](https://massive.com/docs/rest/stocks/aggregates/daily-ticker-summary)
- [REST quickstart](https://massive.com/docs/rest/quickstart)
- [Request limits](https://massive.com/knowledge-base/article/what-is-the-request-limit-for-massives-restful-apis)
- [`massive` on PyPI](https://pypi.org/project/massive/)
