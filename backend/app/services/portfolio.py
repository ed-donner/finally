"""Portfolio valuation, history and periodic snapshots."""

from __future__ import annotations

import asyncio
import logging
import sqlite3

from app.db import Database
from app.market import PriceCache

from .state import AppState

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 500


def _valuation_price(cache: PriceCache, ticker: str, avg_cost: float) -> float:
    """Current cached price, falling back to avg_cost when no price is known."""
    price = cache.get_price(ticker)
    return float(price) if price is not None else float(avg_cost)


def compute_total_value(
    db: Database, cache: PriceCache, conn: sqlite3.Connection | None = None
) -> float:
    """cash + Σ quantity × price (avg_cost fallback), rounded to 2 dp."""
    cash = db.get_cash(conn=conn)
    positions = db.get_positions(conn=conn)
    value = cash + sum(
        p["quantity"] * _valuation_price(cache, p["ticker"], p["avg_cost"]) for p in positions
    )
    return round(value, 2)


def get_portfolio(state: AppState) -> dict:
    """PLAN §8 GET /api/portfolio shape."""
    cash = state.db.get_cash()
    rows = []
    for p in state.db.get_positions():
        qty = float(p["quantity"])
        avg = float(p["avg_cost"])
        price = _valuation_price(state.cache, p["ticker"], avg)
        market_value = qty * price
        pnl = (price - avg) * qty
        rows.append(
            {
                "ticker": p["ticker"],
                "quantity": qty,
                "avg_cost": avg,
                "current_price": price,
                "market_value": round(market_value, 2),
                "unrealized_pnl": round(pnl, 2),
                "unrealized_pnl_percent": round((price - avg) / avg * 100, 2) if avg else 0.0,
                "_mv": market_value,
                "_pnl": pnl,
            }
        )

    positions_value = sum((r["_mv"] for r in rows), 0.0)
    total_value = cash + positions_value
    unrealized = sum((r["_pnl"] for r in rows), 0.0)
    for r in rows:
        r["weight"] = round(r.pop("_mv") / total_value, 4) if total_value > 0 else 0.0
        r.pop("_pnl")

    return {
        "cash_balance": round(cash, 2),
        "positions_value": round(positions_value, 2),
        "total_value": round(total_value, 2),
        "unrealized_pnl": round(unrealized, 2),
        "positions": rows,
    }


def get_history(state: AppState) -> list[dict]:
    """Last 500 portfolio snapshots, oldest first."""
    return state.db.get_snapshots(limit=HISTORY_LIMIT)


def record_snapshot(state: AppState) -> float:
    """Insert one portfolio snapshot at current prices; returns the recorded value."""
    with state.db.transaction() as conn:
        value = compute_total_value(state.db, state.cache, conn=conn)
        state.db.insert_snapshot(value, conn=conn)
    return value


async def run_snapshot_loop(state: AppState, interval: float) -> None:
    """Background task: record a snapshot every `interval` seconds until cancelled."""
    while True:
        await asyncio.sleep(interval)
        try:
            async with state.lock:
                record_snapshot(state)
        except Exception:
            logger.exception("Portfolio snapshot failed")
