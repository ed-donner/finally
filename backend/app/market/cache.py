"""Thread-safe in-memory price cache."""

from __future__ import annotations

import math
import time
from threading import Lock

from .models import PriceUpdate


class PriceCache:
    """Latest price per ticker. One writer (the active data source), many readers.

    Thread-safe: the Massive poller may write from a worker thread while SSE
    streams and API routes read on the event loop.
    """

    def __init__(self) -> None:
        self._prices: dict[str, PriceUpdate] = {}
        self._lock = Lock()
        self._version = 0

    # --- Writes ---

    def update(
        self,
        ticker: str,
        price: float,
        timestamp: float | None = None,
        session_open: float | None = None,
    ) -> PriceUpdate:
        """Record a new price and return the resulting PriceUpdate.

        - previous_price is the last cached price (== price on first update, so
          the first update is always 'flat').
        - session_open, if omitted, is carried over from the previous update.
        - Prices are rounded to cents; sources keep full precision internally.
        """
        if not math.isfinite(price) or price <= 0:
            raise ValueError(f"Invalid price for {ticker}: {price!r}")

        with self._lock:
            prev = self._prices.get(ticker)
            if session_open is None and prev is not None:
                session_open = prev.session_open

            update = PriceUpdate(
                ticker=ticker,
                price=round(price, 2),
                previous_price=prev.price if prev else round(price, 2),
                timestamp=time.time() if timestamp is None else timestamp,
                session_open=None if session_open is None else round(session_open, 2),
            )
            self._prices[ticker] = update
            self._version += 1
            return update

    def remove(self, ticker: str) -> None:
        """Drop a ticker. Bumps version so SSE clients see the removal promptly."""
        with self._lock:
            if self._prices.pop(ticker, None) is not None:
                self._version += 1

    # --- Reads ---

    def get(self, ticker: str) -> PriceUpdate | None:
        with self._lock:
            return self._prices.get(ticker)

    def get_price(self, ticker: str) -> float | None:
        update = self.get(ticker)
        return update.price if update else None

    def get_all(self) -> dict[str, PriceUpdate]:
        """Shallow copy of all prices (PriceUpdate objects are immutable)."""
        with self._lock:
            return dict(self._prices)

    def snapshot(self) -> tuple[int, dict[str, PriceUpdate]]:
        """Atomically read (version, all prices). Used by the SSE stream."""
        with self._lock:
            return self._version, dict(self._prices)

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def __len__(self) -> int:
        with self._lock:
            return len(self._prices)

    def __contains__(self, ticker: object) -> bool:
        with self._lock:
            return ticker in self._prices
