"""Portfolio endpoints: GET /api/portfolio, POST /api/portfolio/trade, GET /api/portfolio/history."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app import db
from app.services import portfolio

HISTORY_LIMIT = 500

router = APIRouter(prefix="/api/portfolio", tags=["portfolio"])


class TradeRequest(BaseModel):
    ticker: str
    side: Literal["buy", "sell"]
    quantity: float  # > 0 is a business rule (400), checked in the service


@router.get("")
def get_portfolio() -> dict:
    return portfolio.get_portfolio()


@router.post("/trade")
async def trade(body: TradeRequest) -> dict:
    # async so a full sell can schedule untracking on the running event loop
    trade = portfolio.execute_trade(body.ticker, body.side, body.quantity)
    return {"trade": trade, "portfolio": portfolio.get_portfolio()}


@router.get("/history")
def history() -> dict:
    return {"snapshots": db.get_snapshots(HISTORY_LIMIT)}
