"""Watchlist management; keeps the market source tracking watchlist ∪ positions."""

from __future__ import annotations

from app import db

from . import state
from .errors import WatchlistError


async def add_to_watchlist(ticker: str) -> str:
    """Validate and add a ticker (idempotent). Returns the normalized ticker."""
    ticker = ticker.upper().strip()
    if ticker not in db.get_watchlist():
        source = state.get_source()
        if not ticker or not await source.validate_ticker(ticker):
            raise WatchlistError(f"Unknown ticker: {ticker}")
        db.add_watchlist_ticker(ticker)
        await source.add_ticker(ticker)
    return ticker


async def remove_from_watchlist(ticker: str) -> None:
    """Remove a ticker (idempotent); keeps pricing it while a position is held."""
    ticker = ticker.upper().strip()
    db.remove_watchlist_ticker(ticker)
    await sync_tracking(ticker)


async def sync_tracking(ticker: str) -> None:
    """Stop tracking a ticker that is neither watched nor held."""
    if ticker not in db.get_watchlist() and db.get_position(ticker) is None:
        await state.get_source().remove_ticker(ticker)


def tracked_tickers() -> list[str]:
    """Watchlist ∪ open positions, watchlist order first."""
    tickers = db.get_watchlist()
    for p in db.get_positions():
        if p["ticker"] not in tickers:
            tickers.append(p["ticker"])
    return tickers


def get_watchlist_with_prices() -> list[dict]:
    cache = state.get_cache()
    rows = []
    for ticker in db.get_watchlist():
        update = cache.get(ticker)
        rows.append(
            {
                "ticker": ticker,
                "price": update.price if update else None,
                "session_change_percent": update.session_change_percent if update else None,
            }
        )
    return rows
