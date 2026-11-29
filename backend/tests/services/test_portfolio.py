"""Portfolio valuation (PLAN §8) and snapshots."""

import asyncio

from app.services import get_history, get_portfolio, record_snapshot, run_snapshot_loop


def test_empty_portfolio(state):
    p = get_portfolio(state)
    assert p == {
        "cash_balance": 10000.0,
        "positions_value": 0.0,
        "total_value": 10000.0,
        "unrealized_pnl": 0.0,
        "positions": [],
    }


def test_plan_example_shape(state):
    state.db.set_cash(8095.0)
    state.db.upsert_position("AAPL", 10.0, 190.5)
    state.cache.update("AAPL", 191.24)
    p = get_portfolio(state)
    assert p["cash_balance"] == 8095.0
    assert p["positions_value"] == 1912.4
    assert p["total_value"] == 10007.4
    assert p["unrealized_pnl"] == 7.4
    assert p["positions"] == [
        {
            "ticker": "AAPL",
            "quantity": 10.0,
            "avg_cost": 190.5,
            "current_price": 191.24,
            "market_value": 1912.4,
            "unrealized_pnl": 7.4,
            "unrealized_pnl_percent": 0.39,
            "weight": 0.1911,
        }
    ]


def test_missing_price_falls_back_to_avg_cost(state):
    state.db.upsert_position("ZZZ", 2.0, 50.0)
    p = get_portfolio(state)
    pos = p["positions"][0]
    assert pos["current_price"] == 50.0
    assert pos["market_value"] == 100.0
    assert pos["unrealized_pnl"] == 0.0
    assert p["total_value"] == 10100.0


def test_loss_and_weights(state):
    state.db.set_cash(0.0)
    state.db.upsert_position("AAPL", 1.0, 200.0)  # price 190 -> loss
    state.db.upsert_position("MSFT", 1.0, 420.0)
    p = get_portfolio(state)
    by = {x["ticker"]: x for x in p["positions"]}
    assert by["AAPL"]["unrealized_pnl"] == -10.0
    assert by["AAPL"]["unrealized_pnl_percent"] == -5.0
    assert round(by["AAPL"]["weight"] + by["MSFT"]["weight"], 3) == 1.0


def test_seeded_history_and_record_snapshot(state):
    snaps = get_history(state)
    assert len(snaps) == 1
    assert snaps[0]["total_value"] == 10000.0
    state.db.upsert_position("AAPL", 1.0, 100.0)
    assert record_snapshot(state) == 10190.0
    assert get_history(state)[-1]["total_value"] == 10190.0


async def test_snapshot_loop_records_and_cancels(state):
    task = asyncio.create_task(run_snapshot_loop(state, 0.01))
    await asyncio.sleep(0.05)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    assert len(get_history(state)) >= 2
