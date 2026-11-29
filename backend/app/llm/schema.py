"""Structured output schema for the FinAlly assistant (PLAN §9)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class TradeRequest(BaseModel):
    ticker: str
    side: Literal["buy", "sell"]
    quantity: float

    @field_validator("ticker", mode="before")
    @classmethod
    def _upper_ticker(cls, v):
        return v.strip().upper() if isinstance(v, str) else v

    @field_validator("side", mode="before")
    @classmethod
    def _lower_side(cls, v):
        return v.strip().lower() if isinstance(v, str) else v


class WatchlistChange(BaseModel):
    ticker: str
    action: Literal["add", "remove"]

    @field_validator("ticker", mode="before")
    @classmethod
    def _upper_ticker(cls, v):
        return v.strip().upper() if isinstance(v, str) else v

    @field_validator("action", mode="before")
    @classmethod
    def _lower_action(cls, v):
        return v.strip().lower() if isinstance(v, str) else v


class LLMResponse(BaseModel):
    """Parsed assistant response. `trades` / `watchlist_changes` are optional."""

    message: str
    trades: list[TradeRequest] = Field(default_factory=list)
    watchlist_changes: list[WatchlistChange] = Field(default_factory=list)

    @field_validator("trades", "watchlist_changes", mode="before")
    @classmethod
    def _none_to_empty(cls, v):
        return [] if v is None else v


# JSON schema sent as `response_format`. Strict structured-output mode requires every
# property to be listed in `required`, so the arrays are required here (the model sends
# `[]` when it has no actions) while the parser above treats them as optional.
RESPONSE_JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "message": {"type": "string", "description": "Conversational reply shown to the user"},
        "trades": {
            "type": "array",
            "description": "Market orders to execute immediately; [] if none",
            "items": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string"},
                    "side": {"type": "string", "enum": ["buy", "sell"]},
                    "quantity": {"type": "number"},
                },
                "required": ["ticker", "side", "quantity"],
                "additionalProperties": False,
            },
        },
        "watchlist_changes": {
            "type": "array",
            "description": "Watchlist modifications, applied before trades; [] if none",
            "items": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string"},
                    "action": {"type": "string", "enum": ["add", "remove"]},
                },
                "required": ["ticker", "action"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["message", "trades", "watchlist_changes"],
    "additionalProperties": False,
}

RESPONSE_FORMAT: dict = {
    "type": "json_schema",
    "json_schema": {"name": "finally_response", "strict": True, "schema": RESPONSE_JSON_SCHEMA},
}
