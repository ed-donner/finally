"""Tests for app.services.watchlist."""

import asyncio

import pytest

from app import db
from app.services import WatchlistError, portfolio, watchlist


async def test_add_normalizes_and_tracks(market):
    cache, source = market
    assert await watchlist.add_to_watchlist(" pypl ") == "PYPL"
    assert "PYPL" in db.get_watchlist()
    assert "PYPL" in source.get_tickers()
    assert cache.get_price("PYPL") is not None


async def test_add_is_idempotent(market):
    await watchlist.add_to_watchlist("AAPL")
    await watchlist.add_to_watchlist("AAPL")
    assert db.get_watchlist().count("AAPL") == 1


async def test_add_unknown_ticker(market):
    with pytest.raises(WatchlistError) as e:
        await watchlist.add_to_watchlist("appl")
    assert e.value.detail == "Unknown ticker: APPL"
    assert "APPL" not in db.get_watchlist()


async def test_remove_stops_tracking(market):
    cache, source = market
    await watchlist.remove_from_watchlist("googl")
    assert "GOOGL" not in db.get_watchlist()
    assert "GOOGL" not in source.get_tickers()
    assert cache.get("GOOGL") is None


async def test_remove_keeps_tracking_when_held(market):
    cache, source = market
    portfolio.execute_trade("AAPL", "buy", 1)
    await watchlist.remove_from_watchlist("AAPL")
    assert "AAPL" not in db.get_watchlist()
    assert "AAPL" in source.get_tickers()
    assert cache.get_price("AAPL") == 190.0


async def test_remove_not_watched_is_noop(market):
    await watchlist.remove_from_watchlist("PYPL")


async def test_full_sell_of_unwatched_stops_tracking(market):
    _, source = market
    portfolio.execute_trade("AAPL", "buy", 1)
    await watchlist.remove_from_watchlist("AAPL")
    portfolio.execute_trade("AAPL", "sell", 1)  # schedules untracking on the running loop
    await asyncio.sleep(0.01)
    assert "AAPL" not in source.get_tickers()


def test_get_watchlist_with_prices(market):
    db.add_watchlist_ticker("PYPL")  # in DB but no price yet
    rows = {r["ticker"]: r for r in watchlist.get_watchlist_with_prices()}
    assert rows["AAPL"] == {"ticker": "AAPL", "price": 190.0, "session_change_percent": 0.0}
    assert rows["PYPL"] == {"ticker": "PYPL", "price": None, "session_change_percent": None}
