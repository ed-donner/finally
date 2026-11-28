"""Massive (Polygon.io) REST poller for real market data."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from massive import RESTClient
from massive.rest.models import SnapshotMarketType

from .cache import PriceCache
from .interface import MarketDataSource

logger = logging.getLogger(__name__)

MAX_BACKOFF_MULTIPLIER = 8


@dataclass(frozen=True, slots=True)
class ParsedQuote:
    ticker: str
    price: float
    timestamp: float  # Unix seconds
    session_open: float | None  # previous close


def _to_seconds(ts: int | float | None) -> float | None:
    """Convert a Massive epoch timestamp to seconds, detecting its unit by size.

    Snapshot trade/updated timestamps are nanoseconds; bar timestamps are ms.
    """
    if not ts or ts <= 0:
        return None
    if ts > 1e17:  # ns  (~1.7e18 today)
        return ts / 1e9
    if ts > 1e14:  # µs  (~1.7e15)
        return ts / 1e6
    if ts > 1e11:  # ms  (~1.7e12)
        return ts / 1e3
    return float(ts)  # s


def _positive(*values: Any) -> float | None:
    """First value that is a positive number, else None."""
    for v in values:
        if isinstance(v, (int, float)) and v > 0:
            return float(v)
    return None


def parse_snapshot(snap: Any) -> ParsedQuote | None:
    """Extract (ticker, price, timestamp, session_open) from a TickerSnapshot.

    Returns None when the snapshot has no usable price.
    """
    ticker = getattr(snap, "ticker", None)
    if not ticker:
        return None

    last_trade = getattr(snap, "last_trade", None)
    minute = getattr(snap, "min", None)
    day = getattr(snap, "day", None)
    prev_day = getattr(snap, "prev_day", None)

    price = _positive(
        getattr(last_trade, "price", None),
        getattr(minute, "close", None),
        getattr(day, "close", None),
        getattr(prev_day, "close", None),
    )
    if price is None:
        return None

    timestamp = (
        _to_seconds(getattr(last_trade, "sip_timestamp", None))
        or _to_seconds(getattr(snap, "updated", None))
        or time.time()
    )
    session_open = _positive(getattr(prev_day, "close", None))
    return ParsedQuote(ticker.upper(), price, timestamp, session_open)


class MassiveDataSource(MarketDataSource):
    """Polls the Massive snapshot endpoint for all tracked tickers in one call.

    Rate limits: free tier 5 req/min → 15s default interval.
    Paid tiers can use MASSIVE_POLL_INTERVAL=2..5.
    """

    def __init__(
        self,
        api_key: str,
        price_cache: PriceCache,
        poll_interval: float = 15.0,
        client: Any | None = None,  # injectable for tests
    ) -> None:
        self._api_key = api_key
        self._cache = price_cache
        self._interval = poll_interval
        self._client = client
        self._tickers: list[str] = []
        self._task: asyncio.Task | None = None
        self._failures = 0
        self._warned_missing: set[str] = set()

    async def start(self, tickers: list[str]) -> None:
        if self._task is not None:
            raise RuntimeError("MassiveDataSource already started")
        if self._client is None:
            # retries=1: our own loop retries; extra urllib3 retries burn rate limit
            self._client = RESTClient(api_key=self._api_key, retries=1, read_timeout=10.0)
        self._tickers = list(dict.fromkeys(t.strip().upper() for t in tickers))

        await self._poll_once()  # populate the cache before the app serves requests
        self._task = asyncio.create_task(self._poll_loop(), name="massive-poller")
        logger.info(
            "Massive poller started: %d tickers, %.1fs interval", len(self._tickers), self._interval
        )

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        logger.info("Massive poller stopped")

    async def add_ticker(self, ticker: str) -> None:
        ticker = ticker.strip().upper()
        if ticker not in self._tickers:
            self._tickers.append(ticker)
            logger.info("Massive: added %s (price arrives on next poll)", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = ticker.strip().upper()
        self._tickers = [t for t in self._tickers if t != ticker]
        self._warned_missing.discard(ticker)
        self._cache.remove(ticker)
        logger.info("Massive: removed %s", ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- Internals ---

    async def _poll_loop(self) -> None:
        while True:
            backoff = min(2**self._failures, MAX_BACKOFF_MULTIPLIER)
            await asyncio.sleep(self._interval * backoff)
            await self._poll_once()

    async def _poll_once(self) -> None:
        tickers = list(self._tickers)  # copy: the worker thread must not see mutations
        if not tickers or self._client is None:
            return

        try:
            snapshots = await asyncio.to_thread(self._fetch_snapshots, tickers)
        except Exception as exc:  # 401 bad key, 429 rate limit, network, 5xx...
            self._failures += 1
            log = logger.error if self._failures == 1 else logger.warning
            log("Massive poll failed (%d in a row): %s", self._failures, exc)
            return
        self._failures = 0

        active = set(self._tickers)  # re-read: tickers may have been removed mid-poll
        seen: set[str] = set()
        for snap in snapshots:
            quote = parse_snapshot(snap)
            if quote is None:
                logger.debug("Skipping unusable snapshot: %r", getattr(snap, "ticker", None))
                continue
            seen.add(quote.ticker)
            if quote.ticker not in active:
                continue
            current = self._cache.get(quote.ticker)
            if (
                current is not None
                and current.timestamp == quote.timestamp
                and current.price == round(quote.price, 2)
            ):
                continue  # unchanged (e.g. market closed): don't bump version
            self._cache.update(
                quote.ticker, quote.price, timestamp=quote.timestamp,
                session_open=quote.session_open,
            )

        for missing in set(tickers) - seen - self._warned_missing:
            logger.warning("Massive returned no data for %s (unknown symbol?)", missing)
            self._warned_missing.add(missing)

    def _fetch_snapshots(self, tickers: list[str]) -> list:
        """Blocking HTTP call. Runs in a worker thread via asyncio.to_thread."""
        return self._client.get_snapshot_all(
            market_type=SnapshotMarketType.STOCKS,
            tickers=tickers,
        )
