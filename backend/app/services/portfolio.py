"""Trade execution, portfolio valuation and value snapshots."""

from __future__ import annotations

import logging
import math
from dataclasses import asdict, dataclass

from app.db import DEFAULT_USER, Database, repository
from app.market import MarketDataSource, PriceCache, normalize_ticker

logger = logging.getLogger(__name__)

QTY_EPSILON = 1e-9  # fractional-share dust below this counts as zero
CASH_EPSILON = 1e-6


class TradeError(ValueError):
    """A trade was rejected. The message is safe to show the user (and the LLM)."""


class PriceUnavailableError(TradeError):
    pass


@dataclass(frozen=True)
class TradeResult:
    id: str
    ticker: str
    side: str
    quantity: float
    price: float
    total: float
    cash_balance: float
    position_quantity: float
    executed_at: str

    def to_dict(self) -> dict:
        return asdict(self)


async def get_execution_price(
    ticker: str, cache: PriceCache, source: MarketDataSource
) -> float:
    """Latest cached price. Starts tracking an unknown ticker first (the simulator
    prices it instantly; Massive only after its next poll)."""
    update = cache.get(ticker)
    if update is None:
        await source.add_ticker(ticker)
        update = cache.get(ticker)
    if update is None:
        raise PriceUnavailableError(
            f"No price available for {ticker} yet; try again in a few seconds"
        )
    return update.price


async def execute_trade(
    db: Database,
    cache: PriceCache,
    source: MarketDataSource,
    ticker: str,
    side: str,
    quantity: float,
    user_id: str = DEFAULT_USER,
) -> TradeResult:
    """Execute a market order at the current price. Raises TradeError on rejection.

    Used by POST /api/portfolio/trade and by trades the LLM requests.
    """
    try:
        ticker = normalize_ticker(ticker)
    except ValueError as exc:
        raise TradeError(str(exc)) from None
    side = (side or "").strip().lower()
    if side not in ("buy", "sell"):
        raise TradeError(f"Side must be 'buy' or 'sell', got {side!r}")
    if not isinstance(quantity, (int, float)) or not math.isfinite(quantity) or quantity <= 0:
        raise TradeError("Quantity must be a positive number")
    quantity = float(quantity)

    newly_tracked = ticker not in source.get_tickers()
    try:
        price = await get_execution_price(ticker, cache, source)
        result, closed_untracked = _apply_trade(db, ticker, side, quantity, price, user_id)
    except TradeError:
        if newly_tracked:
            await _untrack_if_unused(db, source, ticker, user_id)
        raise

    if closed_untracked:  # sold out of a ticker that isn't on the watchlist
        await source.remove_ticker(ticker)
    record_snapshot(db, cache, user_id)
    logger.info(
        "Trade: %s %g %s @ %.2f (cash now %.2f)", side, quantity, ticker, price, result.cash_balance
    )
    return result


def _apply_trade(
    db: Database, ticker: str, side: str, quantity: float, price: float, user_id: str
) -> tuple[TradeResult, bool]:
    """All checks and writes in one IMMEDIATE transaction. Returns (result, closed_untracked)."""
    total = round(quantity * price, 2)
    with db.transaction() as conn:
        cash = repository.get_cash(conn, user_id)
        position = repository.get_position(conn, ticker, user_id)
        held = float(position["quantity"]) if position else 0.0
        avg_cost = float(position["avg_cost"]) if position else 0.0

        if side == "buy":
            if total > cash + CASH_EPSILON:
                raise TradeError(
                    f"Insufficient cash: buying {quantity:g} {ticker} at ${price:,.2f} costs "
                    f"${total:,.2f}, but only ${cash:,.2f} is available"
                )
            new_qty = held + quantity
            new_avg = (held * avg_cost + quantity * price) / new_qty
            cash = max(round(cash - total, 2), 0.0)
            repository.upsert_position(conn, ticker, new_qty, new_avg, user_id)
        else:
            if quantity > held + QTY_EPSILON:
                raise TradeError(
                    f"Insufficient shares: tried to sell {quantity:g} {ticker}, "
                    f"but you hold {held:g}"
                )
            new_qty = held - quantity
            cash = round(cash + total, 2)
            if new_qty <= QTY_EPSILON:
                new_qty = 0.0
                repository.delete_position(conn, ticker, user_id)
            else:
                repository.upsert_position(conn, ticker, new_qty, avg_cost, user_id)

        repository.set_cash(conn, cash, user_id)
        trade_id, executed_at = repository.insert_trade(
            conn, ticker, side, quantity, price, user_id
        )
        closed_untracked = new_qty == 0.0 and not repository.in_watchlist(conn, ticker, user_id)

    result = TradeResult(
        id=trade_id,
        ticker=ticker,
        side=side,
        quantity=quantity,
        price=price,
        total=total,
        cash_balance=cash,
        position_quantity=new_qty,
        executed_at=executed_at,
    )
    return result, closed_untracked


async def _untrack_if_unused(
    db: Database, source: MarketDataSource, ticker: str, user_id: str
) -> None:
    with db.read() as conn:
        used = ticker in repository.tracked_tickers(conn, user_id)
    if not used:
        await source.remove_ticker(ticker)


def get_portfolio(db: Database, cache: PriceCache, user_id: str = DEFAULT_USER) -> dict:
    """Cash, positions valued at live prices, totals and unrealized P&L.

    A position without a live price is valued at its average cost, so a missing
    price never breaks valuation (it shows zero P&L instead).
    """
    with db.read() as conn:
        cash = repository.get_cash(conn, user_id)
        rows = repository.list_positions(conn, user_id)
    prices = cache.get_all()

    positions = []
    for row in rows:
        ticker, qty, avg = row["ticker"], float(row["quantity"]), float(row["avg_cost"])
        update = prices.get(ticker)
        current = update.price if update else avg
        market_value = qty * current
        cost_basis = qty * avg
        pnl = market_value - cost_basis
        positions.append(
            {
                "ticker": ticker,
                "quantity": qty,
                "avg_cost": round(avg, 4),
                "current_price": current,
                "price_available": update is not None,
                "market_value": round(market_value, 2),
                "cost_basis": round(cost_basis, 2),
                "unrealized_pnl": round(pnl, 2),
                "unrealized_pnl_percent": round(pnl / cost_basis * 100, 4) if cost_basis else 0.0,
                "day_change_percent": update.day_change_percent if update else None,
            }
        )

    positions_value = sum(p["market_value"] for p in positions)
    total_cost = sum(p["cost_basis"] for p in positions)
    for p in positions:  # heatmap sizing: share of invested value
        p["weight"] = round(p["market_value"] / positions_value * 100, 4) if positions_value else 0.0

    unrealized = positions_value - total_cost
    return {
        "cash_balance": round(cash, 2),
        "positions": positions,
        "positions_value": round(positions_value, 2),
        "total_value": round(cash + positions_value, 2),
        "total_cost_basis": round(total_cost, 2),
        "unrealized_pnl": round(unrealized, 2),
        "unrealized_pnl_percent": round(unrealized / total_cost * 100, 4) if total_cost else 0.0,
    }


def record_snapshot(db: Database, cache: PriceCache, user_id: str = DEFAULT_USER) -> dict:
    """Store the current total portfolio value (for the P&L chart)."""
    total = get_portfolio(db, cache, user_id)["total_value"]
    with db.transaction() as conn:
        recorded_at = repository.insert_snapshot(conn, total, user_id)
    return {"total_value": total, "recorded_at": recorded_at}


def get_history(db: Database, limit: int | None = None, user_id: str = DEFAULT_USER) -> list[dict]:
    with db.read() as conn:
        rows = repository.list_snapshots(conn, limit, user_id)
    return [{"total_value": r["total_value"], "recorded_at": r["recorded_at"]} for r in rows]
