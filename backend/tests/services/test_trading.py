"""Trade execution rules (PLAN §7)."""

import pytest

from app.services import TradeError, execute_trade, get_history, get_portfolio


async def test_buy_creates_position_and_debits_cash(state):
    trade = await execute_trade(state, "aapl", "buy", 10)
    assert trade["ticker"] == "AAPL"
    assert trade["side"] == "buy"
    assert trade["quantity"] == 10.0
    assert trade["price"] == 190.0
    assert trade["id"] and trade["executed_at"].endswith("Z")
    assert state.db.get_cash() == 8100.0
    pos = state.db.get_position("AAPL")
    assert pos["quantity"] == 10.0
    assert pos["avg_cost"] == 190.0


async def test_avg_cost_weighted(state):
    await execute_trade(state, "AAPL", "buy", 10)
    state.cache.update("AAPL", 200.0)
    await execute_trade(state, "AAPL", "buy", 5)
    pos = state.db.get_position("AAPL")
    assert pos["quantity"] == 15.0
    assert pos["avg_cost"] == round((10 * 190 + 5 * 200) / 15, 4)  # 193.3333


async def test_sell_keeps_avg_cost_and_credits_cash(state):
    await execute_trade(state, "AAPL", "buy", 10)
    state.cache.update("AAPL", 180.0)  # sell at a loss
    await execute_trade(state, "AAPL", "sell", 4)
    pos = state.db.get_position("AAPL")
    assert pos["quantity"] == 6.0
    assert pos["avg_cost"] == 190.0
    assert state.db.get_cash() == 8100.0 + 720.0


async def test_selling_entire_position_deletes_row(state):
    await execute_trade(state, "AAPL", "buy", 2.5)
    await execute_trade(state, "AAPL", "sell", 2.5)
    assert state.db.get_position("AAPL") is None
    assert state.db.get_cash() == 10000.0


async def test_sell_within_tolerance_closes_position(state):
    await execute_trade(state, "AAPL", "buy", 1.00005)  # rounds to 1.0001
    await execute_trade(state, "AAPL", "sell", 1.0001)
    assert state.db.get_position("AAPL") is None


async def test_insufficient_cash_message(state):
    state.db.set_cash(1200.0)
    with pytest.raises(TradeError) as e:
        await execute_trade(state, "AAPL", "buy", 10.026315789)  # rounds 10.0263 -> 1905.00
    assert str(e.value) == "Insufficient cash: need $1,905.00, have $1,200.00"
    assert state.db.get_cash() == 1200.0
    assert state.db.get_position("AAPL") is None


async def test_buy_exact_cash_allowed(state):
    state.db.set_cash(1900.0)
    await execute_trade(state, "AAPL", "buy", 10)
    assert state.db.get_cash() == 0.0


async def test_insufficient_shares_message(state):
    with pytest.raises(TradeError) as e:
        await execute_trade(state, "TSLA", "sell", 100)
    assert str(e.value) == "Insufficient shares: hold 0, tried to sell 100"


async def test_selling_more_than_owned(state):
    await execute_trade(state, "AAPL", "buy", 2)
    with pytest.raises(TradeError) as e:
        await execute_trade(state, "AAPL", "sell", 2.5)
    assert str(e.value) == "Insufficient shares: hold 2, tried to sell 2.5"
    assert state.db.get_position("AAPL")["quantity"] == 2.0


async def test_unpriced_ticker_rejected(state):
    with pytest.raises(TradeError) as e:
        await execute_trade(state, "xyz", "buy", 1)
    assert str(e.value) == "No price available for XYZ. Add it to the watchlist first."


@pytest.mark.parametrize("qty", [0, -1, 0.00004, float("nan"), float("inf"), "abc"])
async def test_invalid_quantity(state, qty):
    with pytest.raises(TradeError):
        await execute_trade(state, "AAPL", "buy", qty)
    assert state.db.get_cash() == 10000.0


async def test_invalid_side(state):
    with pytest.raises(TradeError):
        await execute_trade(state, "AAPL", "hold", 1)


async def test_quantity_rounded_to_4dp(state):
    trade = await execute_trade(state, "AAPL", "buy", 1.234567)
    assert trade["quantity"] == 1.2346
    assert state.db.get_cash() == round(10000 - 1.2346 * 190.0, 2)


async def test_cash_rounded_to_2dp(state):
    state.cache.update("AAPL", 190.33)
    await execute_trade(state, "AAPL", "buy", 0.3333)
    cash = state.db.get_cash()
    assert cash == round(cash, 2)


async def test_trade_records_snapshot(state):
    before = len(get_history(state))
    await execute_trade(state, "AAPL", "buy", 10)
    snaps = get_history(state)
    assert len(snaps) == before + 1
    assert snaps[-1]["total_value"] == 10000.0


async def test_failed_trade_writes_nothing(state):
    before = len(get_history(state))
    with pytest.raises(TradeError):
        await execute_trade(state, "AAPL", "sell", 1)
    assert len(get_history(state)) == before
    count = state.db._conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]
    assert count == 0


async def test_portfolio_after_trades(state):
    await execute_trade(state, "AAPL", "buy", 10)
    state.cache.update("AAPL", 191.24)
    p = get_portfolio(state)
    assert p["cash_balance"] == 8100.0
    assert p["positions_value"] == 1912.4
    assert p["total_value"] == 10012.4
    assert p["unrealized_pnl"] == 12.4
