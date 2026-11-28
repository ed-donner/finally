"""Portfolio endpoints: positions, trades and value history."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.db import Database
from app.dependencies import get_db, get_market_source, get_price_cache
from app.market import MarketDataSource, PriceCache
from app.services import portfolio as service

router = APIRouter(prefix="/api/portfolio", tags=["portfolio"])


class TradeRequest(BaseModel):
    ticker: str = Field(min_length=1, max_length=12, examples=["AAPL"])
    quantity: float = Field(gt=0, allow_inf_nan=False, examples=[10])
    side: Literal["buy", "sell"]


@router.get("")
def read_portfolio(
    db: Database = Depends(get_db), cache: PriceCache = Depends(get_price_cache)
) -> dict:
    return service.get_portfolio(db, cache)


@router.post("/trade")
async def trade(
    body: TradeRequest,
    db: Database = Depends(get_db),
    cache: PriceCache = Depends(get_price_cache),
    source: MarketDataSource = Depends(get_market_source),
) -> dict:
    """Market order, filled instantly at the current price. 400 with a reason if rejected."""
    try:
        result = await service.execute_trade(
            db, cache, source, body.ticker, body.side, body.quantity
        )
    except service.TradeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"trade": result.to_dict(), "portfolio": service.get_portfolio(db, cache)}


@router.get("/history")
def history(
    limit: int | None = Query(default=None, ge=1, le=10_000),
    db: Database = Depends(get_db),
) -> list[dict]:
    """Portfolio value snapshots, oldest first (for the P&L chart)."""
    return service.get_history(db, limit)
