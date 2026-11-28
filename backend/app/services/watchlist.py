"""Watchlist management, kept in sync with the market data source."""

from __future__ import annotations

from app.db import DEFAULT_USER, Database, repository
from app.market import MarketDataSource, PriceCache, PriceUpdate, normalize_ticker

# Keys of PriceUpdate.to_dict() other than "ticker"; null until a price arrives.
_PRICE_KEYS = (
    "price", "previous_price", "timestamp", "change", "change_percent", "direction",
    "session_open", "day_change", "day_change_percent",
)


class WatchlistError(ValueError):
    """Invalid watchlist request. The message is safe to show the user (and the LLM)."""


def _entry(ticker: str, added_at: str | None, update: PriceUpdate | None) -> dict:
    prices = update.to_dict() if update else {}
    return {"ticker": ticker, "added_at": added_at, **{k: prices.get(k) for k in _PRICE_KEYS}}


def list_watchlist(db: Database, cache: PriceCache, user_id: str = DEFAULT_USER) -> list[dict]:
    with db.read() as conn:
        rows = repository.list_watchlist(conn, user_id)
    prices = cache.get_all()
    return [_entry(r["ticker"], r["added_at"], prices.get(r["ticker"])) for r in rows]


async def add_to_watchlist(
    db: Database,
    cache: PriceCache,
    source: MarketDataSource,
    raw_ticker: str,
    user_id: str = DEFAULT_USER,
) -> tuple[dict, bool]:
    """Add a ticker and start pricing it. Returns (entry, created)."""
    try:
        ticker = normalize_ticker(raw_ticker)
    except ValueError as exc:
        raise WatchlistError(str(exc)) from None
    with db.transaction() as conn:
        created = repository.add_watchlist(conn, ticker, user_id)
        added_at = next(
            r["added_at"] for r in repository.list_watchlist(conn, user_id) if r["ticker"] == ticker
        )
    await source.add_ticker(ticker)  # idempotent
    return _entry(ticker, added_at, cache.get(ticker)), created


async def remove_from_watchlist(
    db: Database,
    source: MarketDataSource,
    raw_ticker: str,
    user_id: str = DEFAULT_USER,
) -> bool:
    """Remove a ticker. Keeps pricing it while a position is held. Returns False if absent."""
    ticker = (raw_ticker or "").strip().upper()
    with db.transaction() as conn:
        removed = repository.remove_watchlist(conn, ticker, user_id)
        held = repository.get_position(conn, ticker, user_id) is not None
    if removed and not held:
        await source.remove_ticker(ticker)
    return removed
