"""Structured output schema the LLM must follow (PLAN §9)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class LLMTrade(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    side: Literal["buy", "sell"]
    quantity: float = Field(gt=0)


class LLMWatchlistChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    action: Literal["add", "remove"]


class LLMResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str
    trades: list[LLMTrade] = Field(default_factory=list)
    watchlist_changes: list[LLMWatchlistChange] = Field(default_factory=list)


def parse_llm_response(content: str | None) -> LLMResponse | None:
    """Parse the model's JSON output; return None if missing, malformed or off-schema."""
    if not content:
        return None
    try:
        return LLMResponse.model_validate_json(content)
    except ValidationError:
        return None
