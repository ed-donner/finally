"""FastAPI application entry point."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.market import PriceCache, create_market_data_source, create_stream_router

STATIC_DIR = Path(__file__).parent.parent / "static"


def load_tracked_tickers() -> list[str]:
    """Tickers to price: the watchlist plus any open position.

    Replace with the database query:
        SELECT ticker FROM watchlist WHERE user_id = 'default'
        UNION
        SELECT ticker FROM positions WHERE user_id = 'default' AND quantity > 0
    """
    return ["AAPL", "GOOGL", "MSFT", "AMZN", "TSLA", "NVDA", "META", "JPM", "V", "NFLX"]


def create_app() -> FastAPI:
    price_cache = PriceCache()
    source = create_market_data_source(price_cache)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        await source.start(load_tracked_tickers())
        try:
            yield
        finally:
            await source.stop()

    app = FastAPI(title="FinAlly", lifespan=lifespan)
    app.state.price_cache = price_cache
    app.state.market_source = source

    # API routers first: the "/" mount matches every path, so anything
    # registered after it is unreachable.
    app.include_router(create_stream_router(price_cache))
    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


app = create_app()
