"""Massive (formerly Polygon.io) API client for real market data."""

from __future__ import annotations

import asyncio
import logging

from massive import RESTClient
from massive.rest.models import TickerSnapshot

from .cache import PriceCache
from .interface import MarketDataSource
from .models import normalize_ticker

logger = logging.getLogger(__name__)


def extract_price(snap: TickerSnapshot) -> tuple[float, float | None] | None:
    """Return (price, unix_seconds) from the freshest populated field, or None.

    last_trade is absent on plans without trades, and the day bar is zero before
    the open, so fall back: last trade -> minute bar -> day bar -> previous day.
    Units differ: last_trade and updated are nanoseconds, min is milliseconds.
    """
    trade, minute = snap.last_trade, snap.min
    if trade and trade.price:
        return trade.price, trade.sip_timestamp / 1e9 if trade.sip_timestamp else None
    if minute and minute.close:
        return minute.close, minute.timestamp / 1e3 if minute.timestamp else None
    for bar in (snap.day, snap.prev_day):
        if bar and bar.close:
            return bar.close, snap.updated / 1e9 if snap.updated else None
    return None


class MassiveDataSource(MarketDataSource):
    """MarketDataSource backed by the Massive REST API.

    Polls GET /v2/snapshot/locale/us/markets/stocks/tickers for all tracked
    tickers in a single API call, then writes results to the PriceCache.
    Requires a plan that includes snapshots (Starter or above).
    """

    def __init__(
        self,
        api_key: str,
        price_cache: PriceCache,
        poll_interval: float = 15.0,
    ) -> None:
        self._api_key = api_key
        self._cache = price_cache
        self._interval = poll_interval
        self._tickers: list[str] = []
        self._task: asyncio.Task | None = None
        self._client: RESTClient | None = None

    async def start(self, tickers: list[str]) -> None:
        # retries=0: the poll loop is the retry. The client's default of 3 would
        # turn one rate-limited poll into four requests within a second.
        self._client = RESTClient(
            api_key=self._api_key, connect_timeout=5.0, read_timeout=10.0, retries=0
        )
        self._tickers = list(dict.fromkeys(normalize_ticker(t) for t in tickers))

        # Do an immediate first poll so the cache has data right away
        await self._poll_once()

        self._task = asyncio.create_task(self._poll_loop(), name="massive-poller")
        logger.info(
            "Massive poller started: %d tickers, %.1fs interval",
            len(self._tickers),
            self._interval,
        )

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        self._client = None
        logger.info("Massive poller stopped")

    async def add_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        if ticker not in self._tickers:
            self._tickers.append(ticker)
            logger.info("Massive: added ticker %s (will appear on next poll)", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        self._tickers = [t for t in self._tickers if t != ticker]
        self._cache.remove(ticker)
        logger.info("Massive: removed ticker %s", ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- Internal ---

    async def _poll_loop(self) -> None:
        """Poll on interval. First poll already happened in start()."""
        while True:
            await asyncio.sleep(self._interval)
            await self._poll_once()

    async def _poll_once(self) -> None:
        """Execute one poll cycle: fetch snapshots, update cache."""
        if not self._tickers or not self._client:
            return

        try:
            # The RESTClient is synchronous, so run it in a thread. Pass copies:
            # the event loop may change our state while the request is in flight.
            snapshots = await asyncio.to_thread(
                self._fetch_snapshots, self._client, list(self._tickers)
            )
        except Exception as e:
            # Don't re-raise: the loop retries on the next interval.
            # 401/403 = bad key or plan without snapshots, 429 = rate limit.
            logger.error("Massive poll failed: %s", e)
            return

        processed = 0
        for snap in snapshots:
            if snap.ticker not in self._tickers:
                continue  # Removed while the request was in flight
            extracted = extract_price(snap)
            if extracted is None:
                logger.warning("No usable price in snapshot for %s", snap.ticker)
                continue
            price, timestamp = extracted
            self._cache.update(
                ticker=snap.ticker,
                price=price,
                timestamp=timestamp,
                reference_price=(snap.prev_day.close or None) if snap.prev_day else None,
            )
            processed += 1
        logger.debug("Massive poll: updated %d/%d tickers", processed, len(self._tickers))

    @staticmethod
    def _fetch_snapshots(client: RESTClient, tickers: list[str]) -> list[TickerSnapshot]:
        """Synchronous call to the Massive REST API. Runs in a thread."""
        # Pass the plain string "stocks". SnapshotMarketType.STOCKS is formatted
        # into the URL as its member name, which requests a path that doesn't exist.
        return client.get_snapshot_all(market_type="stocks", tickers=tickers)
