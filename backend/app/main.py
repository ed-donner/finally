"""FinAlly FastAPI application: REST API, SSE stream and the static frontend on one port."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.db import Database, repository
from app.db.database import PROJECT_ROOT
from app.market import MarketDataSource, PriceCache, create_market_data_source, create_stream_router
from app.routes import chat, portfolio, watchlist
from app.services.portfolio import record_snapshot

# PLAN.md §5: read .env from the project root (Docker passes --env-file instead).
load_dotenv(PROJECT_ROOT / ".env", override=False)

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

SNAPSHOT_INTERVAL_SECONDS = 30.0


def default_static_dir() -> Path:
    override = os.environ.get("FINALLY_STATIC_DIR", "").strip()
    return Path(override) if override else Path(__file__).resolve().parent.parent / "static"


async def _snapshot_loop(db: Database, cache: PriceCache, interval: float) -> None:
    """Record total portfolio value every `interval` seconds (PLAN.md §7)."""
    while True:
        await asyncio.sleep(interval)
        try:
            record_snapshot(db, cache)
        except Exception:
            logger.exception("Portfolio snapshot failed")


def create_app(
    db: Database | None = None,
    price_cache: PriceCache | None = None,
    market_source: MarketDataSource | None = None,
    snapshot_interval: float = SNAPSHOT_INTERVAL_SECONDS,
    static_dir: Path | None = None,
) -> FastAPI:
    """Build the app. Arguments exist for tests; production uses the defaults."""
    # `is None`, not `or`: an empty PriceCache is falsy (it defines __len__).
    db = Database() if db is None else db
    price_cache = PriceCache() if price_cache is None else price_cache
    if market_source is None:
        market_source = create_market_data_source(price_cache)
    static_dir = default_static_dir() if static_dir is None else static_dir

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.init()  # create + seed the database on first run
        with db.read() as conn:
            tickers = repository.tracked_tickers(conn)  # watchlist ∪ open positions
        await market_source.start(tickers)
        record_snapshot(db, price_cache)  # P&L chart has a first point straight away
        snapshots = asyncio.create_task(
            _snapshot_loop(db, price_cache, snapshot_interval), name="portfolio-snapshots"
        )
        logger.info("FinAlly ready: db=%s, %d tickers", db.path, len(tickers))
        try:
            yield
        finally:
            snapshots.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await snapshots
            await market_source.stop()

    app = FastAPI(title="FinAlly", version="0.1.0", lifespan=lifespan)
    app.state.db = db
    app.state.price_cache = price_cache
    app.state.market_source = market_source

    app.include_router(create_stream_router(price_cache))
    app.include_router(portfolio.router)
    app.include_router(watchlist.router)
    app.include_router(chat.router)

    @app.get("/api/health", tags=["system"])
    def health() -> dict:
        db_ok = db.ping()
        return {
            "status": "ok" if db_ok else "degraded",
            "database": "ok" if db_ok else "error",
            "market_source": type(market_source).__name__,
            "tickers_tracked": len(market_source.get_tickers()),
            "tickers_priced": len(price_cache),
        }

    if static_dir.is_dir():  # Next.js static export; mounted last so /api/* wins
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
    else:
        logger.info("No frontend build at %s; serving the API only", static_dir)
    return app


app = create_app()  # uvicorn app.main:app --host 0.0.0.0 --port 8000
