"""Watchlist rules and tracked-ticker maintenance (PLAN §6, §8)."""

import pytest

from app.services import (
    MAX_WATCHLIST,
    NotFoundError,
    TradeError,
    add_to_watchlist,
    compute_tracked_tickers,
    execute_trade,
    get_watchlist,
    remove_from_watchlist,
)


def test_get_watchlist_default(state):
    entries = get_watchlist(state)
    assert [e["ticker"] for e in entries][:3] == ["AAPL", "GOOGL", "MSFT"]
    assert len(entries) == 10
    aapl = entries[0]
    assert set(aapl) == {"ticker", "price", "previous_price", "session_open", "direction", "added_at"}
    assert aapl["price"] == 190.0
    assert aapl["session_open"] == 190.0


async def test_add_uppercases_and_tracks(state):
    entry = await add_to_watchlist(state, " pypl ")
    assert entry["ticker"] == "PYPL"
    assert entry["price"] == 60.0
    assert entry["added_at"]
    assert "PYPL" in state.source.get_tickers()
    assert get_watchlist(state)[-1]["ticker"] == "PYPL"


async def test_add_unpriced_ticker_has_null_prices(state):
    entry = await add_to_watchlist(state, "ABC")
    assert entry["price"] is None
    assert entry["session_open"] is None
    assert entry["direction"] is None


async def test_add_is_idempotent(state):
    await add_to_watchlist(state, "PYPL")
    await add_to_watchlist(state, "PYPL")
    assert [e["ticker"] for e in get_watchlist(state)].count("PYPL") == 1
    assert state.source.added == ["PYPL"]


@pytest.mark.parametrize("bad", ["", "TOOLONGX", "AB1", "BRK-B", "A B"])
async def test_add_invalid_symbol(state, bad):
    with pytest.raises(TradeError):
        await add_to_watchlist(state, bad)


async def test_add_dotted_symbol_ok(state):
    entry = await add_to_watchlist(state, "brk.b")
    assert entry["ticker"] == "BRK.B"


async def test_watchlist_full(state):
    for i in range(MAX_WATCHLIST - 10):
        await add_to_watchlist(state, "X" + "ABCDEFGHIJ"[i])
    with pytest.raises(TradeError) as e:
        await add_to_watchlist(state, "ZZZ")
    assert "full" in str(e.value)
    # re-adding an existing ticker while full is still a no-op success
    await add_to_watchlist(state, "AAPL")


async def test_remove_not_found(state):
    with pytest.raises(NotFoundError):
        await remove_from_watchlist(state, "ZZZ")


async def test_remove_untracks_when_not_held(state):
    await remove_from_watchlist(state, "aapl")
    assert "AAPL" not in state.source.get_tickers()
    assert state.cache.get("AAPL") is None


async def test_remove_held_ticker_stays_tracked(state):
    await execute_trade(state, "AAPL", "buy", 1)
    await remove_from_watchlist(state, "AAPL")
    assert "AAPL" in state.source.get_tickers()
    assert state.cache.get_price("AAPL") == 190.0
    assert "AAPL" in compute_tracked_tickers(state.db)


async def test_closing_position_off_watchlist_untracks(state):
    await execute_trade(state, "AAPL", "buy", 1)
    await remove_from_watchlist(state, "AAPL")
    await execute_trade(state, "AAPL", "sell", 1)
    assert "AAPL" not in state.source.get_tickers()
    assert state.source.removed == ["AAPL"]


async def test_closing_position_on_watchlist_keeps_tracking(state):
    await execute_trade(state, "AAPL", "buy", 1)
    await execute_trade(state, "AAPL", "sell", 1)
    assert "AAPL" in state.source.get_tickers()
    assert state.source.removed == []


async def test_partial_sell_off_watchlist_keeps_tracking(state):
    await execute_trade(state, "AAPL", "buy", 2)
    await remove_from_watchlist(state, "AAPL")
    await execute_trade(state, "AAPL", "sell", 1)
    assert "AAPL" in state.source.get_tickers()


def test_tracked_tickers_union(state):
    state.db.upsert_position("PYPL", 1.0, 50.0)
    state.db.upsert_position("AAPL", 1.0, 50.0)
    tracked = compute_tracked_tickers(state.db)
    assert tracked[-1] == "PYPL"
    assert tracked.count("AAPL") == 1
    assert len(tracked) == 11
