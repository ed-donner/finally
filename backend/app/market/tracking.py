"""Keeps the active data source in step with the database."""

from __future__ import annotations

from collections.abc import Iterable

from .interface import MarketDataSource


async def sync_tracked_tickers(source: MarketDataSource, wanted: Iterable[str]) -> None:
    """Make the source track exactly `wanted` (watchlist plus open positions)."""
    target = set(wanted)
    current = set(source.get_tickers())
    for ticker in sorted(target - current):
        await source.add_ticker(ticker)
    for ticker in sorted(current - target):
        await source.remove_ticker(ticker)
