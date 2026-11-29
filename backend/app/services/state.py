"""Shared application state built in the FastAPI lifespan."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from app.db import Database
from app.market import MarketDataSource, PriceCache


@dataclass
class AppState:
    db: Database
    cache: PriceCache
    source: MarketDataSource
    # Serializes all trades and watchlist mutations (PLAN §7 Atomicity).
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def compute_tracked_tickers(db: Database) -> list[str]:
    """Tracked ticker set = watchlist ∪ open positions (watchlist order first)."""
    tickers = [w["ticker"] for w in db.get_watchlist()]
    seen = set(tickers)
    for p in db.get_positions():
        if p["ticker"] not in seen:
            tickers.append(p["ticker"])
            seen.add(p["ticker"])
    return tickers
