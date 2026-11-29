"""FastAPI application: lifespan (PLAN §3), routers, static frontend (Contract 4)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import config
from app.api.chat import router as chat_router
from app.api.health import router as health_router
from app.api.portfolio import router as portfolio_router
from app.api.watchlist import router as watchlist_router
from app.db import Database
from app.market import MarketDataSource, PriceCache, create_market_data_source, create_stream_router
from app.services import (
    AppState,
    NotFoundError,
    TradeError,
    compute_tracked_tickers,
    run_snapshot_loop,
)

logger = logging.getLogger(__name__)


def create_app(
    *,
    db_path: str | None = None,
    cache: PriceCache | None = None,
    source_factory: Callable[[PriceCache], MarketDataSource] | None = None,
    snapshot_interval: float | None = None,
    static_dir: str | None = None,
) -> FastAPI:
    """Build the app. Arguments exist for tests; production uses the defaults from env."""
    cache = cache if cache is not None else PriceCache()  # needed now by the SSE router
    make_source = source_factory or create_market_data_source
    interval = snapshot_interval or config.SNAPSHOT_INTERVAL_SECONDS

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # 1. Database: create tables + seed if missing
        db = Database(db_path or config.db_path())
        db.init()
        # 2-3. Tracked tickers -> market data source
        source = make_source(cache)
        await source.start(compute_tracked_tickers(db))
        state = AppState(db=db, cache=cache, source=source)
        app.state.services = state
        # 4. Periodic portfolio snapshots
        snapshot_task = asyncio.create_task(run_snapshot_loop(state, interval))
        try:
            yield
        finally:
            # 5. Shutdown
            snapshot_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await snapshot_task
            await source.stop()
            db.close()

    app = FastAPI(title="FinAlly", lifespan=lifespan)

    @app.exception_handler(TradeError)
    async def _trade_error(_: Request, exc: TradeError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(NotFoundError)
    async def _not_found(_: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    app.include_router(health_router)
    app.include_router(portfolio_router)
    app.include_router(watchlist_router)
    app.include_router(chat_router)
    app.include_router(create_stream_router(cache))

    # Static frontend last, so /api/* always wins.
    static = config.static_dir() if static_dir is None else Path(static_dir)
    if static.is_dir():
        app.mount("/", StaticFiles(directory=str(static), html=True), name="static")
    else:
        logger.info("Static dir %s not found; serving API only", static)

    return app


app = create_app()
