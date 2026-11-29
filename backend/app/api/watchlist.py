"""Watchlist routes (PLAN §8)."""

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

from app.services import AppState, add_to_watchlist, get_watchlist, remove_from_watchlist

from .deps import get_state

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


class WatchlistAdd(BaseModel):
    ticker: str


@router.get("")
def list_watchlist(state: AppState = Depends(get_state)) -> dict:
    return {"tickers": get_watchlist(state)}


@router.post("")
async def add(body: WatchlistAdd, state: AppState = Depends(get_state)) -> dict:
    return await add_to_watchlist(state, body.ticker)


@router.delete("/{ticker}", status_code=204)
async def remove(ticker: str, state: AppState = Depends(get_state)) -> Response:
    await remove_from_watchlist(state, ticker)
    return Response(status_code=204)
