"""Massive (formerly Polygon.io) REST client for real market data."""

from __future__ import annotations

import asyncio
import logging

from massive import RESTClient
from massive.rest.models import TickerSnapshot

from .cache import PriceCache
from .interface import MarketDataSource
from .tickers import normalize_ticker

logger = logging.getLogger(__name__)


def to_unix_seconds(ts: float) -> float:
    """Convert a s/ms/us/ns Unix timestamp to seconds, judging unit by magnitude.

    Massive mixes units inside one snapshot: trades and 'updated' are in
    nanoseconds, minute bars are in milliseconds.
    """
    for threshold, divisor in ((1e17, 1e9), (1e14, 1e6), (1e11, 1e3)):
        if ts >= threshold:
            return ts / divisor
    return float(ts)


def extract_price(snap: TickerSnapshot) -> tuple[float, float | None] | None:
    """Return (price, unix_seconds or None) from the freshest usable field.

    Order: last trade, minute bar, day bar, previous day's bar. Trades are only
    present on plans that include trade data, and bars are empty or zero between
    the daily reset and the first trade of the session.
    """
    candidates = (
        (snap.last_trade, "price", "sip_timestamp"),
        (snap.min, "close", "timestamp"),
        (snap.day, "close", None),
        (snap.prev_day, "close", None),
    )
    for source, price_field, ts_field in candidates:
        price = getattr(source, price_field, None)
        if price:
            ts = getattr(source, ts_field, None) if ts_field else snap.updated
            return float(price), to_unix_seconds(ts) if ts else None
    return None


class MassiveDataSource(MarketDataSource):
    """MarketDataSource that polls the full market snapshot endpoint.

    One GET /v2/snapshot/locale/us/markets/stocks/tickers call covers every
    tracked ticker, so the request rate does not depend on watchlist size.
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
        if self._task is not None:
            raise RuntimeError("Massive poller already started")
        self._tickers = list(dict.fromkeys(normalize_ticker(t) for t in tickers))
        self._client = self._create_client()

        await self._poll_once()  # Cache has data before the app serves traffic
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
            logger.info("Massive: added ticker %s (priced on next poll)", ticker)

    async def remove_ticker(self, ticker: str) -> None:
        ticker = normalize_ticker(ticker)
        self._tickers = [t for t in self._tickers if t != ticker]
        self._cache.remove(ticker)
        logger.info("Massive: removed ticker %s", ticker)

    def get_tickers(self) -> list[str]:
        return list(self._tickers)

    # --- Internals ---

    def _create_client(self) -> RESTClient:
        # retries=0: the SDK retries 429s immediately, spending more of the quota.
        # Our poll loop is the retry mechanism.
        client = RESTClient(api_key=self._api_key, retries=0)
        # The SDK (2.2.0) builds client.timeout but never passes it to urllib3,
        # so a stalled connection would hang the poller forever without this.
        client.client.connection_pool_kw["timeout"] = client.timeout
        return client

    async def _poll_loop(self) -> None:
        """Poll on interval. The first poll already happened in start()."""
        while True:
            await asyncio.sleep(self._interval)
            await self._poll_once()

    async def _poll_once(self) -> None:
        """Fetch one snapshot and publish it. Never raises: the loop must survive."""
        if not self._tickers or not self._client:
            return
        try:
            # The SDK is synchronous, so keep it off the event loop. Pass a copy:
            # the list may change while the thread is running.
            snapshots = await asyncio.to_thread(self._fetch_snapshots, list(self._tickers))
            self._publish(snapshots)
        except Exception as e:  # BadResponse (401/403/429/5xx), network, timeout
            logger.error("Massive poll failed, retrying in %.0fs: %s", self._interval, e)

    def _fetch_snapshots(self, tickers: list[str]) -> list[TickerSnapshot]:
        """Blocking API call. Runs in a worker thread."""
        # Pass the string, not SnapshotMarketType.STOCKS: the SDK formats this
        # value straight into the URL and a plain Enum renders incorrectly.
        return self._client.get_snapshot_all(market_type="stocks", tickers=tickers)

    def _publish(self, snapshots: list[TickerSnapshot]) -> None:
        """Write usable snapshots to the cache. Runs on the event loop."""
        for snap in snapshots:
            # A ticker removed mid-request must not reappear in the cache.
            if snap.ticker not in self._tickers:
                continue
            quote = extract_price(snap)
            if quote is None:
                logger.warning("Massive: no usable price for %s", snap.ticker)
                continue
            price, timestamp = quote
            self._cache.update(
                ticker=snap.ticker,
                price=price,
                timestamp=timestamp,
                previous_close=getattr(snap.prev_day, "close", None) or None,
            )
        missing = [t for t in self._tickers if t not in self._cache]
        if missing:
            logger.warning("Massive: still no price for %s", ", ".join(missing))
