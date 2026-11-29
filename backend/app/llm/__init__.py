"""LLM chat integration (PLAN §9): structured output schema, prompt, LiteLLM call, mock mode."""

from .client import ERROR_MESSAGE, NOT_CONFIGURED_MESSAGE, LLMError, parse_llm_content
from .mock import mock_response
from .schema import LLMResponse, TradeRequest, WatchlistChange
from .service import execute_actions, get_history, handle_chat

__all__ = [
    "ERROR_MESSAGE",
    "NOT_CONFIGURED_MESSAGE",
    "LLMError",
    "LLMResponse",
    "TradeRequest",
    "WatchlistChange",
    "execute_actions",
    "get_history",
    "handle_chat",
    "mock_response",
    "parse_llm_content",
]
