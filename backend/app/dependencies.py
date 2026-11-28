"""FastAPI dependencies: the single shared Database, PriceCache and MarketDataSource."""

from fastapi import Request

from app.db import Database
from app.market import MarketDataSource, PriceCache


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_price_cache(request: Request) -> PriceCache:
    return request.app.state.price_cache


def get_market_source(request: Request) -> MarketDataSource:
    return request.app.state.market_source
