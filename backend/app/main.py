"""FastAPI application: API routers, SSE stream, background tasks and the static frontend."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from app import db
from app.api import chat, health, portfolio, watchlist
from app.market import PriceCache, create_market_data_source, create_stream_router
from app.services import portfolio as portfolio_service
from app.services import state
from app.services import watchlist as watchlist_service
from app.services.errors import ServiceError

BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_DIR.parent / ".env")  # project-root .env, if present; real env wins

STATIC_DIR = BACKEND_DIR / "static"
SNAPSHOT_INTERVAL = 30.0

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

price_cache = PriceCache()


def _snapshot_once() -> None:
    db.insert_snapshot(portfolio_service.get_total_value())


async def _snapshot_loop() -> None:
    """Record total portfolio value every SNAPSHOT_INTERVAL seconds (first one immediately)."""
    while True:
        try:
            _snapshot_once()
        except Exception:
            logger.exception("Portfolio snapshot failed")
        await asyncio.sleep(SNAPSHOT_INTERVAL)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    source = create_market_data_source(price_cache)
    state.set_market(price_cache, source)
    await source.start(watchlist_service.tracked_tickers())
    snapshot_task = asyncio.create_task(_snapshot_loop(), name="portfolio-snapshots")
    try:
        yield
    finally:
        snapshot_task.cancel()
        try:
            await snapshot_task
        except asyncio.CancelledError:
            pass
        await source.stop()
        state.set_market(None, None)


app = FastAPI(title="FinAlly", lifespan=lifespan)


@app.exception_handler(ServiceError)
async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": exc.detail})


app.include_router(health.router)
app.include_router(portfolio.router)
app.include_router(watchlist.router)
app.include_router(chat.router)
app.include_router(create_stream_router(price_cache))


@app.get("/{path:path}", include_in_schema=False)
async def frontend(path: str) -> FileResponse:
    """Serve the static Next.js export, falling back to index.html for client routes."""
    if path == "api" or path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not Found")
    root = STATIC_DIR.resolve()
    index = root / "index.html"
    if path:
        for candidate in (root / path, root / f"{path}.html", root / path / "index.html"):
            candidate = candidate.resolve()
            if candidate.is_relative_to(root) and candidate.is_file():
                return FileResponse(candidate)
    if index.is_file():
        return FileResponse(index)
    raise HTTPException(status_code=404, detail="Frontend not built")
