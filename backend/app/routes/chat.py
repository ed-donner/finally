"""AI chat endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.db import Database
from app.dependencies import get_db, get_market_source, get_price_cache
from app.market import MarketDataSource, PriceCache
from app.services import chat as service

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=service.MAX_MESSAGE_CHARS)


@router.post("")
async def chat(
    body: ChatRequest,
    db: Database = Depends(get_db),
    cache: PriceCache = Depends(get_price_cache),
    source: MarketDataSource = Depends(get_market_source),
) -> dict:
    """Send a message; get the complete reply plus any trades/watchlist changes executed.

    Always 200 once the message is accepted: if the LLM is unavailable, `error` explains
    why and `message` is a user-facing apology.
    """
    return await service.handle_chat(db, cache, source, body.message)


@router.get("/history")
def history(
    limit: int = Query(default=50, ge=1, le=500), db: Database = Depends(get_db)
) -> list[dict]:
    """Recent conversation, oldest first, for restoring the chat panel on page load."""
    return service.get_chat_history(db, limit)
