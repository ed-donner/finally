# Massive API Reference (formerly Polygon.io)

Research notes for the FinAlly market data layer. It covers how to get **current** prices and **end-of-day** prices for **many tickers at once** from Massive's REST API. The design that uses it is in `MARKET_INTERFACE.md`.

Researched 2026-12-01 from massive.com docs, the massive.com/stocks plan page, and the official Python client (`massive-com/client-python`). Items marked **(verify)** were inferred and should be checked against one live call before relying on them.

---

## 1. Background

- Polygon.io renamed itself **Massive.com** on 2025-10-30. Accounts and API keys carried over unchanged.
- New REST base URL: **`https://api.massive.com`**. The old `https://api.polygon.io` keeps working in parallel for an extended period. Paths and JSON shapes are identical on both hosts.
- Official Python SDK: `pip install massive-api-client` (import name `massive`). The older `polygon-api-client` package still points at `api.polygon.io`.
- Docs: `https://massive.com/docs/rest/stocks/overview`. Every docs page also has a `.md` version, and there is an index at `https://massive.com/docs/llms.txt`.

## 2. Authentication

Two ways to send the key on every request (standard since the Polygon days):

```
GET https://api.massive.com/v2/...?apiKey=YOUR_KEY        # query parameter
Authorization: Bearer YOUR_KEY                            # header (preferred: keeps the key out of logs/URLs)
```

The SDK reads the key from the `MASSIVE_API_KEY` environment variable when none is passed. This happens to be the same variable name FinAlly uses.

## 3. Plans, data freshness, rate limits

Individual Stocks plans (from massive.com/stocks, 2026-12):

| Plan      | Price   | Freshness          | API calls   | Snapshot endpoints | Last trade |
| --------- | ------- | ------------------ | ----------- | ------------------ | ---------- |
| Basic     | $0      | **End-of-day only** | **5 / min** | **No**             | No         |
| Starter   | $29/mo  | 15-min delayed     | Unlimited   | Yes                | No         |
| Developer | $79/mo  | 15-min delayed     | Unlimited   | Yes                | Yes        |
| Advanced  | $199/mo | Real-time          | Unlimited   | Yes                | Yes (+ quotes) |

Consequences for FinAlly:

- **The free tier cannot use the snapshot endpoint.** It only gets aggregate (bar) endpoints, with end-of-day data. A free key therefore gives yesterday's closes, not live prices.
- On Starter/Developer, "live" prices are 15 minutes behind. Only Advanced and above are real-time.
- Starter has no `lastTrade` in snapshots, so the current price must come from the minute bar or day bar instead (Section 4.3).
- "Unlimited" on paid plans still means be reasonable: Massive recommends staying under ~100 requests/second.
- Exceeding the limit returns HTTP **429**.

## 4. Real-time / delayed prices: snapshots

### 4.1 Multi-ticker snapshot (the one FinAlly uses)

```
GET /v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,MSFT,NVDA
```

| Query param   | Type    | Default | Notes                                                                 |
| ------------- | ------- | ------- | --------------------------------------------------------------------- |
| `tickers`     | string  | all     | Comma-separated, **case-sensitive** (send uppercase). Omitted/empty returns the **whole market** (10,000+ rows), so always send it. |
| `include_otc` | boolean | false   | Include OTC securities.                                               |

**One call covers every ticker in the list**, which is what makes a 15 s poll cheap. Tickers that Massive doesn't know are simply absent from `tickers[]` (no error) **(verify)**. Massive's knowledge base suggests batching only up to "a few hundred" symbols per call; FinAlly needs ~10–30.

Response:

```json
{
  "status": "OK",
  "count": 2,
  "tickers": [
    {
      "ticker": "AAPL",
      "todaysChange": 0.98,
      "todaysChangePerc": 0.82,
      "updated": 1764316800123456789,
      "day":     {"o": 119.62, "h": 120.53, "l": 118.81, "c": 120.42, "v": 28727868, "vw": 119.725},
      "prevDay": {"o": 117.19, "h": 119.63, "l": 116.44, "c": 119.44, "v": 112061629, "vw": 118.4734},
      "min":     {"o": 120.43, "h": 120.44, "l": 120.42, "c": 120.42, "v": 7186, "vw": 120.43, "av": 28724441, "n": 59, "t": 1764316740000},
      "lastTrade": {"p": 120.42, "s": 100, "x": 4, "i": "4046", "c": [14, 41], "t": 1764316799987654321},
      "lastQuote": {"p": 120.41, "s": 2, "P": 120.43, "S": 4, "t": 1764316799999999999}
    }
  ]
}
```

(Shape from the docs; values illustrative.)

Field meanings:

| Field              | Meaning                                                            |
| ------------------ | ------------------------------------------------------------------ |
| `day`              | Today's bar so far: `o` open, `h` high, `l` low, `c` close (latest), `v` volume, `vw` VWAP |
| `prevDay`          | Previous trading day's bar. **`prevDay.c` = previous close.**      |
| `min`              | Most recent minute bar. `av` accumulated volume today, `n` trade count, `t` bar start (**ms**) |
| `lastTrade`        | `p` price, `s` size, `x` exchange id, `c` condition codes, `t` SIP time (**ns**). Developer plan and up. |
| `lastQuote`        | `p`/`s` bid price/size, `P`/`S` ask price/size, `t` (**ns**). Advanced plan and up. |
| `todaysChange`     | Price change vs `prevDay.c`                                        |
| `todaysChangePerc` | Percent change vs `prevDay.c` (already ×100, e.g. `0.82` = 0.82 %) |
| `updated`          | Last update time of this snapshot (**nanoseconds** since epoch)    |
| `fmv`              | Fair market value, Business plans only                             |

**Timestamp units differ by field:** `updated`, `lastTrade.t`, `lastQuote.t` are nanoseconds (19 digits); bar `t` values are milliseconds (13 digits).

**Daily reset:** snapshot data is cleared overnight and repopulates as exchanges report, from about 4:00 AM ET. The docs page says the clear happens at 3:30 AM EST, the SDK docstring says 12 AM EST. Either way, in the early morning `day`, `min` and `lastTrade` can be zeros/missing while `prevDay` is still valid.

### 4.2 Single-ticker snapshot

```
GET /v2/snapshot/locale/us/markets/stocks/tickers/{TICKER}
```

Same object as one element of 4.1, wrapped as `{"status": "OK", "request_id": "...", "ticker": {...}}` (note: `ticker`, singular, not an array). FinAlly doesn't need it, since 4.1 with one symbol does the same job and parses the same way.

### 4.3 Picking "the current price" from a snapshot

Use the first value that is present and > 0:

1. `lastTrade.p` (Developer and up; the true last print)
2. `min.c` (latest minute close; Starter has this but no `lastTrade`)
3. `day.c` (today's running close)
4. `prevDay.c` (pre-market after the daily reset, or a ticker that hasn't traded today)

Baseline for "daily change %" (`session_open` in FinAlly): **`prevDay.c`**. That matches how Massive itself computes `todaysChangePerc`.

### 4.4 Unified snapshot (v3, alternative)

```
GET /v3/snapshot?ticker.any_of=AAPL,MSFT&limit=250
```

Newer, multi-asset, with readable field names (`session.close`, `session.previous_close`, `last_trade.price`, `market_status`). Max 250 tickers per page (`limit` default 10, so always set it), paginated with `next_url`. Starter plan and up. It works, but the v2 snapshot is simpler (no pagination, one shape), so FinAlly uses v2.

### 4.5 Last trade (per ticker)

```
GET /v2/last/trade/{TICKER}   ->  {"status":"OK","results":{"T":"AAPL","p":129.8473,"s":25,"t":1617901342969834000,...}}
```

One call per ticker and Developer plan and up, so not suitable for polling a watchlist. Listed for completeness.

## 5. End-of-day prices: aggregate bars

These are the **only price endpoints on the free tier**. All bar timestamps `t` are **milliseconds**. `adjusted=true` (default) means split-adjusted.

### 5.1 Daily market summary (grouped daily): every ticker, one day, one call

```
GET /v2/aggs/grouped/locale/us/market/stocks/{YYYY-MM-DD}?adjusted=true
```

```json
{
  "status": "OK", "adjusted": true, "queryCount": 3, "resultsCount": 3,
  "results": [
    {"T": "AAPL", "o": 115.55, "h": 117.59, "l": 114.13, "c": 115.97, "v": 131704427, "vw": 116.3058, "n": 902112, "t": 1605042000000}
  ]
}
```

- `T` is the symbol. One call returns the whole US market (~10k rows) for that date, so it is the efficient way to get many EOD prices on a 5-calls/min key.
- A weekend, holiday, or a date that isn't finished yet returns `resultsCount: 0` (or a free-tier "not entitled" error for today). Walk back day by day until you get results.
- `include_otc` (default false) is also accepted.

### 5.2 Previous day bar (one ticker)

```
GET /v2/aggs/ticker/{TICKER}/prev?adjusted=true
```

```json
{"status":"OK","ticker":"AAPL","resultsCount":1,
 "results":[{"T":"AAPL","o":115.55,"h":117.59,"l":114.13,"c":115.97,"v":131704427,"vw":116.3058,"t":1605042000000}]}
```

An unknown ticker returns `resultsCount: 0` and no `results` **(verify)**.

### 5.3 Custom bars (history for one ticker)

```
GET /v2/aggs/ticker/{TICKER}/range/{multiplier}/{timespan}/{from}/{to}?adjusted=true&sort=asc&limit=5000
```

- `timespan`: `minute`, `hour`, `day`, `week`, `month`, `quarter`, `year`; `from`/`to` are `YYYY-MM-DD` or ms timestamps, both inclusive.
- `limit` default 5000, max 50000. More pages via `next_url`.
- Bar `t` is the **start** of the window. Windows without trades produce no bar.
- Not needed by FinAlly today; useful if the main chart ever gets historical backfill.

## 6. Errors

Errors come back as JSON with a non-2xx status:

```json
{"status": "ERROR", "request_id": "…", "error": "You are not entitled to this data. Please upgrade your plan at https://massive.com/pricing"}
```

| HTTP | Meaning                                       | FinAlly handling                                    |
| ---- | --------------------------------------------- | --------------------------------------------------- |
| 401  | Missing/invalid key                           | Log once; keep the cache as it is                   |
| 403  | Plan doesn't include this endpoint            | Snapshot 403 → switch to end-of-day mode (MARKET_INTERFACE.md) |
| 404  | Unknown path/ticker on single-ticker endpoints | Treat as "unknown ticker"                           |
| 429  | Rate limit (free tier: 5/min)                 | Back off (double the interval, up to 5 min)         |
| 5xx  | Server problem                                | Log, retry on the next poll                         |

(The exact error message text varies; branch on the HTTP status, not the message.)

## 7. Code examples

### 7.1 Plain `httpx` (async). This is what FinAlly uses

The backend is async FastAPI; the official SDK is synchronous (urllib3), so FinAlly calls the REST API directly with `httpx.AsyncClient`. This is one dependency, has no blocking calls, and we only need three endpoints.

```python
import os
import httpx

BASE_URL = "https://api.massive.com"


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {os.environ['MASSIVE_API_KEY']}"},
        timeout=10.0,
    )


async def fetch_snapshots(client: httpx.AsyncClient, tickers: list[str]) -> dict[str, dict]:
    """One call for all tickers. Returns {ticker: raw snapshot dict}. Unknown tickers are absent."""
    resp = await client.get(
        "/v2/snapshot/locale/us/markets/stocks/tickers",
        params={"tickers": ",".join(tickers)},
    )
    resp.raise_for_status()
    return {t["ticker"]: t for t in resp.json().get("tickers") or []}


def current_price(snap: dict) -> float | None:
    """lastTrade -> minute bar -> day bar -> previous close (Section 4.3)."""
    for value in (
        (snap.get("lastTrade") or {}).get("p"),
        (snap.get("min") or {}).get("c"),
        (snap.get("day") or {}).get("c"),
        (snap.get("prevDay") or {}).get("c"),
    ):
        if value:  # skips None and the 0 values seen right after the daily reset
            return float(value)
    return None


def previous_close(snap: dict) -> float | None:
    value = (snap.get("prevDay") or {}).get("c")
    return float(value) if value else None


async def fetch_grouped_daily(client: httpx.AsyncClient, day: str) -> dict[str, dict]:
    """End-of-day bars for the whole market on one date ('YYYY-MM-DD'). {} if no session that day."""
    resp = await client.get(f"/v2/aggs/grouped/locale/us/market/stocks/{day}", params={"adjusted": "true"})
    resp.raise_for_status()
    return {bar["T"]: bar for bar in resp.json().get("results") or []}


async def fetch_previous_close(client: httpx.AsyncClient, ticker: str) -> float | None:
    resp = await client.get(f"/v2/aggs/ticker/{ticker}/prev", params={"adjusted": "true"})
    resp.raise_for_status()
    results = resp.json().get("results") or []
    return float(results[0]["c"]) if results else None
```

Usage:

```python
import asyncio

async def main():
    async with make_client() as client:
        snaps = await fetch_snapshots(client, ["AAPL", "MSFT", "NVDA"])
        for sym, snap in snaps.items():
            price, prev = current_price(snap), previous_close(snap)
            print(f"{sym}: {price:.2f}  ({(price - prev) / prev * 100:+.2f}% vs prev close)")

asyncio.run(main())
```

Last completed trading day on a free key (walk back over weekends/holidays):

```python
from datetime import date, timedelta

async def latest_eod(client: httpx.AsyncClient, max_days_back: int = 7) -> tuple[str, dict[str, dict]]:
    d = date.today() - timedelta(days=1)
    for _ in range(max_days_back):
        try:
            bars = await fetch_grouped_daily(client, d.isoformat())
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 403:   # 403: date not available on this plan yet
                raise
            bars = {}
        if bars:
            return d.isoformat(), bars
        d -= timedelta(days=1)
    raise RuntimeError("no end-of-day data found")
```

Each loop iteration is one API call; on the free tier (5/min) a long weekend plus a holiday uses most of a minute's budget.

### 7.2 Official SDK (`massive-api-client`), for scripts and exploration

```python
from massive import RESTClient

client = RESTClient()              # reads MASSIVE_API_KEY; or RESTClient("your-key")

# Multi-ticker snapshot (Starter+). Returns list[TickerSnapshot].
for s in client.get_snapshot_all("stocks", tickers=["AAPL", "MSFT", "NVDA"]):
    last = s.last_trade.price if s.last_trade else None
    print(s.ticker, last, s.prev_day.close if s.prev_day else None, s.todays_change_percent)

# End-of-day, whole market, one date (all plans)
for bar in client.get_grouped_daily_aggs("2026-11-27"):
    if bar.ticker in {"AAPL", "MSFT"}:
        print(bar.ticker, bar.close)

# Previous close for one ticker (all plans)
print(client.get_previous_close_agg("AAPL"))

# History (paginates automatically)
bars = list(client.list_aggs("AAPL", 1, "day", "2026-01-01", "2026-11-27", limit=50000))
```

The SDK maps the single-letter JSON keys to readable attributes (`p` → `price`, `prevDay` → `prev_day`, `c` → `close`). It blocks, so inside FastAPI it would have to run in `asyncio.to_thread(...)`. That's the reason FinAlly uses `httpx` instead.

### 7.3 Quick check from the shell

```bash
curl -s -H "Authorization: Bearer $MASSIVE_API_KEY" \
  "https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL,MSFT" | python -m json.tool
```

A free key gets a 403 here; try `/v2/aggs/ticker/AAPL/prev` instead.

## 8. WebSockets (not used)

Massive also streams trades/quotes/minute bars over WebSocket (`wss://socket.massive.com/stocks`, delayed feed on `delayed.massive.com`). WebSockets are not available on the free tier, and PLAN.md chose REST polling for simplicity, so FinAlly does not use them.

## 9. Sources

- [Full Market Snapshot](https://massive.com/docs/rest/stocks/snapshots/full-market-snapshot)
- [Single Ticker Snapshot](https://massive.com/docs/rest/stocks/snapshots/single-ticker-snapshot)
- [Unified Snapshot](https://massive.com/docs/rest/stocks/snapshots/unified-snapshot)
- [Previous Day Bar](https://massive.com/docs/rest/stocks/aggregates/previous-day-bar)
- [Daily Market Summary](https://massive.com/docs/rest/stocks/aggregates/daily-market-summary)
- [Custom Bars](https://massive.com/docs/rest/stocks/aggregates/custom-bars)
- [Last Trade](https://massive.com/docs/rest/stocks/trades-quotes/last-trade)
- [Stocks plans](https://massive.com/stocks)
- [Polygon is now Massive](https://massive.com/blog/polygon-is-now-massive)
- [Official Python client](https://github.com/massive-com/client-python)
- [Max tickers per snapshot (KB)](https://massive.com/knowledge-base/article/what-is-the-max-number-of-tickers-i-can-pass-through-polygons-snapshot)
