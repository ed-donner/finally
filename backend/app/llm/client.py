"""LiteLLM → OpenRouter (Cerebras) call and robust response parsing."""

from __future__ import annotations

import json
import logging
import re

from app import config

from .schema import RESPONSE_FORMAT, LLMResponse

logger = logging.getLogger(__name__)

MODEL = "openrouter/openai/gpt-oss-120b"
EXTRA_BODY = {"provider": {"order": ["cerebras"]}}
TIMEOUT_SECONDS = 60

NOT_CONFIGURED_MESSAGE = (
    "The AI assistant is not configured. Set OPENROUTER_API_KEY to enable chat."
)
ERROR_MESSAGE = (
    "Sorry, I couldn't process that request right now. Please try again in a moment."
)


class LLMError(Exception):
    """The LLM call failed or returned something we could not parse."""


def is_mock_mode() -> bool:
    return config.llm_mock()


def get_api_key() -> str | None:
    return config.openrouter_api_key()


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_llm_content(content: str | None) -> LLMResponse:
    """Parse the model's JSON text. Raises LLMError on anything malformed."""
    if not content or not content.strip():
        raise LLMError("empty response")
    text = _FENCE_RE.sub("", content.strip())
    try:
        data = json.loads(text)
    except ValueError:
        # Fall back to the outermost {...} block if the model wrapped it in prose.
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise LLMError("response is not JSON") from None
        try:
            data = json.loads(text[start : end + 1])
        except ValueError as e:
            raise LLMError("response is not JSON") from e
    if not isinstance(data, dict):
        raise LLMError("response JSON is not an object")
    try:
        return LLMResponse.model_validate(data)
    except Exception as e:  # pydantic.ValidationError
        raise LLMError(f"response does not match schema: {e}") from e


async def call_llm(messages: list[dict], api_key: str) -> LLMResponse:
    """Call the model with structured output; never blocks the event loop."""
    from litellm import acompletion  # imported lazily: heavy import, and keeps tests offline

    try:
        response = await acompletion(
            model=MODEL,
            messages=messages,
            response_format=RESPONSE_FORMAT,
            reasoning_effort="low",
            extra_body=EXTRA_BODY,
            api_key=api_key,
            timeout=TIMEOUT_SECONDS,
        )
        content = response.choices[0].message.content
    except Exception as e:
        raise LLMError(f"LLM call failed: {e}") from e
    return parse_llm_content(content)
