"""Watchlist endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.db import Database
from app.dependencies import get_db, get_market_source, get_price_cache
from app.market import MarketDataSource, PriceCache
from app.services import watchlist as service

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


class AddTickerRequest(BaseModel):
    ticker: str = Field(min_length=1, max_length=12, examples=["PYPL"])


@router.get("")
def read_watchlist(
    db: Database = Depends(get_db), cache: PriceCache = Depends(get_price_cache)
) -> list[dict]:
    """Watched tickers in the order added, with latest prices (null until priced)."""
    return service.list_watchlist(db, cache)


@router.post("", status_code=201)
async def add_ticker(
    body: AddTickerRequest,
    db: Database = Depends(get_db),
    cache: PriceCache = Depends(get_price_cache),
    source: MarketDataSource = Depends(get_market_source),
) -> dict:
    """201 with the new entry; 409 if already watched; 400 for an invalid symbol."""
    try:
        entry, created = await service.add_to_watchlist(db, cache, source, body.ticker)
    except service.WatchlistError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not created:
        raise HTTPException(status_code=409, detail=f"{entry['ticker']} is already on the watchlist")
    return entry


@router.delete("/{ticker}", status_code=204)
async def remove_ticker(
    ticker: str,
    db: Database = Depends(get_db),
    source: MarketDataSource = Depends(get_market_source),
) -> Response:
    if not await service.remove_from_watchlist(db, source, ticker):
        raise HTTPException(status_code=404, detail=f"{ticker.upper()} is not on the watchlist")
    return Response(status_code=204)
