"""Watchlist endpoints: GET/POST /api/watchlist, DELETE /api/watchlist/{ticker}."""

from fastapi import APIRouter, Response
from pydantic import BaseModel

from app.services import watchlist

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


class AddTickerRequest(BaseModel):
    ticker: str


@router.get("")
def get_watchlist() -> dict:
    return {"tickers": watchlist.get_watchlist_with_prices()}


@router.post("")
async def add_ticker(body: AddTickerRequest) -> dict:
    return {"ticker": await watchlist.add_to_watchlist(body.ticker)}


@router.delete("/{ticker}", status_code=204)
async def remove_ticker(ticker: str) -> Response:
    await watchlist.remove_from_watchlist(ticker)
    return Response(status_code=204)
