"""Watchlist management with tracked-ticker maintenance (PLAN §6, §8)."""

from __future__ import annotations

import re

from .errors import NotFoundError, TradeError
from .state import AppState

TICKER_RE = re.compile(r"^[A-Z.]{1,6}$")
MAX_WATCHLIST = 20


def _entry(state: AppState, ticker: str, added_at: str | None) -> dict:
    update = state.cache.get(ticker)
    return {
        "ticker": ticker,
        "price": update.price if update else None,
        "previous_price": update.previous_price if update else None,
        "session_open": update.session_open if update else None,
        "direction": update.direction if update else None,
        "added_at": added_at,
    }


def get_watchlist(state: AppState) -> list[dict]:
    """Watchlist entries (ordered by added_at) with latest cached prices."""
    return [_entry(state, w["ticker"], w["added_at"]) for w in state.db.get_watchlist()]


async def add_to_watchlist(state: AppState, ticker: str) -> dict:
    """Add a ticker (idempotent). Raises TradeError for invalid symbol / full watchlist."""
    ticker = str(ticker or "").strip().upper()
    if not TICKER_RE.match(ticker):
        raise TradeError(f"Invalid ticker symbol: {ticker or '(empty)'}")

    async with state.lock:
        existing = {w["ticker"]: w for w in state.db.get_watchlist()}
        if ticker not in existing:
            if len(existing) >= MAX_WATCHLIST:
                raise TradeError(f"Watchlist is full (max {MAX_WATCHLIST} tickers)")
            state.db.add_watchlist(ticker)
        if ticker not in state.source.get_tickers():
            await state.source.add_ticker(ticker)
        added_at = next(
            (w["added_at"] for w in state.db.get_watchlist() if w["ticker"] == ticker), None
        )
    return _entry(state, ticker, added_at)


async def remove_from_watchlist(state: AppState, ticker: str) -> None:
    """Remove a ticker. Raises NotFoundError if absent. Held tickers stay tracked."""
    ticker = str(ticker or "").strip().upper()
    async with state.lock:
        if not state.db.remove_watchlist(ticker):
            raise NotFoundError(f"{ticker} is not on the watchlist")
        if state.db.get_position(ticker) is None:
            await state.source.remove_ticker(ticker)
