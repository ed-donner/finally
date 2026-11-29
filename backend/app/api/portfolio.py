"""Portfolio routes (PLAN §8)."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.services import AppState, execute_trade, get_history, get_portfolio

from .deps import get_state

router = APIRouter(prefix="/api/portfolio", tags=["portfolio"])


class TradeRequest(BaseModel):
    ticker: str
    quantity: float
    side: str


@router.get("")
def portfolio(state: AppState = Depends(get_state)) -> dict:
    return get_portfolio(state)


@router.post("/trade")
async def trade(body: TradeRequest, state: AppState = Depends(get_state)) -> dict:
    result = await execute_trade(state, body.ticker, body.side, body.quantity)
    return {"trade": result, "portfolio": get_portfolio(state)}


@router.get("/history")
def history(state: AppState = Depends(get_state)) -> dict:
    return {"snapshots": get_history(state)}
