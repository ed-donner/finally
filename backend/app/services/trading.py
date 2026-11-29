"""Trade execution — one shared code path for manual and LLM trades (PLAN §7)."""

from __future__ import annotations

import math

from .errors import TradeError
from .portfolio import compute_total_value
from .state import AppState

QTY_EPSILON = 1e-6
MIN_QUANTITY = 0.0001


def _fmt_qty(q: float) -> str:
    """Human-friendly quantity: 100.0 -> '100', 2.5 -> '2.5', 0.0001 -> '0.0001'."""
    text = f"{q:.4f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


def _normalize_quantity(quantity) -> float:
    try:
        q = float(quantity)
    except (TypeError, ValueError):
        raise TradeError("Quantity must be a number") from None
    if not math.isfinite(q) or q <= 0:
        raise TradeError("Quantity must be greater than 0")
    q = round(q, 4)
    if q < MIN_QUANTITY:
        raise TradeError("Quantity must be at least 0.0001")
    return q


async def execute_trade(state: AppState, ticker: str, side: str, quantity: float) -> dict:
    """Execute a market order at the current cached price.

    Returns the trade dict ({"id","ticker","side","quantity","price","executed_at"}).
    Raises TradeError with a human-readable message on any rule violation.
    """
    ticker = str(ticker or "").strip().upper()
    side = str(side or "").strip().lower()
    if side not in ("buy", "sell"):
        raise TradeError("Side must be 'buy' or 'sell'")
    if not ticker:
        raise TradeError("Ticker is required")
    qty = _normalize_quantity(quantity)

    db = state.db
    async with state.lock:
        price = state.cache.get_price(ticker)
        if price is None:
            raise TradeError(f"No price available for {ticker}. Add it to the watchlist first.")
        price = round(float(price), 2)
        position_closed = False

        with db.transaction() as conn:
            cash = db.get_cash(conn=conn)
            position = db.get_position(ticker, conn=conn)
            held = float(position["quantity"]) if position else 0.0
            old_avg = float(position["avg_cost"]) if position else 0.0

            if side == "buy":
                cost = qty * price
                if round(cost, 2) > round(cash, 2):
                    raise TradeError(f"Insufficient cash: need ${cost:,.2f}, have ${cash:,.2f}")
                new_qty = round(held + qty, 4)
                new_avg = round((held * old_avg + qty * price) / new_qty, 4)
                db.upsert_position(ticker, new_qty, new_avg, conn=conn)
                db.set_cash(round(cash - cost, 2), conn=conn)
            else:
                if held + QTY_EPSILON < qty:
                    raise TradeError(
                        f"Insufficient shares: hold {_fmt_qty(held)}, tried to sell {_fmt_qty(qty)}"
                    )
                remaining = held - qty
                if remaining < QTY_EPSILON:
                    db.delete_position(ticker, conn=conn)
                    position_closed = True
                else:
                    db.upsert_position(ticker, round(remaining, 4), old_avg, conn=conn)
                db.set_cash(round(cash + qty * price, 2), conn=conn)

            trade = db.insert_trade(ticker, side, qty, price, conn=conn)
            db.insert_snapshot(compute_total_value(db, state.cache, conn=conn), conn=conn)

        # Tracked-ticker maintenance after commit (PLAN §6).
        if position_closed:
            on_watchlist = any(w["ticker"] == ticker for w in db.get_watchlist())
            if not on_watchlist:
                await state.source.remove_ticker(ticker)

    return trade
