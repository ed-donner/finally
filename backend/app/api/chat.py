"""Chat endpoints: POST /api/chat and GET /api/chat/history."""

from fastapi import APIRouter
from pydantic import BaseModel

from app import db
from app.llm import handle_chat

HISTORY_LIMIT = 50

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatRequest(BaseModel):
    message: str


@router.post("")
async def post_chat(body: ChatRequest) -> dict:
    return await handle_chat(body.message)


@router.get("/history")
def get_history() -> dict:
    messages = db.get_chat_messages(HISTORY_LIMIT)
    return {
        "messages": [
            {k: m[k] for k in ("role", "content", "actions", "created_at")} for m in messages
        ]
    }
