"""Chat endpoints (PLAN §8): POST /api/chat, GET /api/chat/history."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import get_state
from app.llm import get_history, handle_chat

router = APIRouter(tags=["chat"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


@router.post("/api/chat")
async def post_chat(body: ChatRequest, state=Depends(get_state)) -> dict:
    return await handle_chat(state, body.message)


@router.get("/api/chat/history")
def chat_history(state=Depends(get_state)) -> dict:
    return {"messages": get_history(state, 50)}
