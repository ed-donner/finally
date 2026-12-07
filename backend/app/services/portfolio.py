"""Trade execution and portfolio valuation."""

from __future__ import annotations

import asyncio

from app import db

from . import state
from .errors import TradeError

ZERO_QUANTITY = 1e-6


def execute_trade(ticker: str, side: str, quantity: float) -> dict:
    """Execute a market order at the current cached price. Raises TradeError on rule violations.

    Returns {"ticker", "side", "quantity", "price", "executed_at"}.
    """
    ticker = ticker.upper().strip()
    side = side.lower().strip()
    if side not in ("buy", "sell"):
        raise TradeError("Side must be 'buy' or 'sell'")
    quantity = round(float(quantity), 4)
    if quantity <= 0:
        raise TradeError("Quantity must be greater than 0")

    price = state.get_cache().get_price(ticker)
    if price is None:
        raise TradeError(f"No live price for {ticker}")

    cash = db.get_cash_balance()
    position = db.get_position(ticker)
    held = position["quantity"] if position else 0.0
    avg_cost = position["avg_cost"] if position else 0.0

    if side == "buy":
        cost = quantity * price
        if cost > cash + 1e-9:
            raise TradeError("Insufficient cash")
        new_cash = cash - cost
        new_quantity = held + quantity
        new_avg_cost = (held * avg_cost + cost) / new_quantity
    else:
        if quantity > held + ZERO_QUANTITY:
            raise TradeError("Insufficient shares")
        new_cash = cash + quantity * price
        new_quantity = held - quantity
        new_avg_cost = avg_cost
        if new_quantity <= ZERO_QUANTITY:
            new_quantity = 0.0

    trade = db.apply_trade(ticker, side, quantity, price, new_cash, new_quantity, new_avg_cost)
    if new_quantity == 0.0:
        _schedule_untrack(ticker)
    return trade


def _schedule_untrack(ticker: str) -> None:
    """Stop pricing a fully sold ticker that isn't watched (needs a running event loop)."""
    from .watchlist import sync_tracking

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(sync_tracking(ticker))


def get_portfolio() -> dict:
    """Cash, positions valued at live prices, total value and unrealized P&L (PLAN §8 shape)."""
    cache = state.get_cache()
    cash = db.get_cash_balance()
    positions = []
    for p in db.get_positions():
        current = cache.get_price(p["ticker"])
        if current is None:
            current = p["avg_cost"]  # no live price yet: value at cost
        market_value = p["quantity"] * current
        cost_basis = p["quantity"] * p["avg_cost"]
        pnl = market_value - cost_basis
        positions.append(
            {
                "ticker": p["ticker"],
                "quantity": p["quantity"],
                "avg_cost": round(p["avg_cost"], 4),
                "current_price": current,
                "market_value": round(market_value, 2),
                "unrealized_pnl": round(pnl, 2),
                "unrealized_pnl_percent": round(pnl / cost_basis * 100, 4) if cost_basis else 0.0,
            }
        )
    total = cash + sum(p["market_value"] for p in positions)
    return {
        "cash_balance": round(cash, 2),
        "total_value": round(total, 2),
        "unrealized_pnl": round(sum(p["unrealized_pnl"] for p in positions), 2),
        "positions": positions,
    }


def get_total_value() -> float:
    return get_portfolio()["total_value"]
