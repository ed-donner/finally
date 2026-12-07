"""Chat flow: build context, one LLM call (or mock), execute actions, persist messages."""

import logging
import os

from app import db
from app.services import TradeError, WatchlistError, portfolio, watchlist

from .prompt import build_context, build_messages
from .schema import LLMResponse, parse_llm_response

logger = logging.getLogger(__name__)

MODEL = "openrouter/openai/gpt-oss-120b"
EXTRA_BODY = {"provider": {"order": ["cerebras"]}}
HISTORY_LIMIT = 20
ERROR_MESSAGE = "Sorry, I couldn't process that — please try again."


def is_mock_mode() -> bool:
    return os.environ.get("LLM_MOCK", "").strip().lower() == "true"


def mock_response(message: str) -> LLMResponse:
    """Deterministic responses for tests (PLAN §9)."""
    text = message.lower()
    if "buy" in text:
        return LLMResponse(
            message="Buying 1 share of AAPL.",
            trades=[{"ticker": "AAPL", "side": "buy", "quantity": 1}],
        )
    if "sell" in text:
        return LLMResponse(
            message="Selling 1 share of AAPL.",
            trades=[{"ticker": "AAPL", "side": "sell", "quantity": 1}],
        )
    return LLMResponse(message="This is a mock response from FinAlly.")


async def call_llm(messages: list[dict]) -> LLMResponse | None:
    """Single structured-output call via LiteLLM -> OpenRouter -> Cerebras. None on any failure."""
    from litellm import acompletion

    try:
        response = await acompletion(
            model=MODEL,
            messages=messages,
            response_format=LLMResponse,
            reasoning_effort="low",
            extra_body=EXTRA_BODY,
        )
        content = response.choices[0].message.content
    except Exception:
        logger.exception("LLM call failed")
        return None
    parsed = parse_llm_response(content)
    if parsed is None:
        logger.warning("LLM response did not match schema: %r", content)
    return parsed


async def execute_actions(reply: LLMResponse) -> dict:
    """Run trades then watchlist changes, in order, each independently."""
    trades = []
    for t in reply.trades:
        result = {"ticker": t.ticker.upper(), "side": t.side, "quantity": t.quantity}
        try:
            trade = portfolio.execute_trade(t.ticker, t.side, t.quantity)
            result.update(quantity=trade["quantity"], status="executed", price=trade["price"])
        except TradeError as e:
            result.update(status="failed", error=e.detail)
        except Exception as e:  # never let one action break the reply
            logger.exception("Unexpected trade failure")
            result.update(status="failed", error=str(e) or "Trade failed")
        trades.append(result)

    changes = []
    for c in reply.watchlist_changes:
        result = {"ticker": c.ticker.upper(), "action": c.action}
        try:
            if c.action == "add":
                result["ticker"] = await watchlist.add_to_watchlist(c.ticker)
            else:
                await watchlist.remove_from_watchlist(c.ticker)
            result["status"] = "executed"
        except WatchlistError as e:
            result.update(status="failed", error=e.detail)
        except Exception as e:
            logger.exception("Unexpected watchlist failure")
            result.update(status="failed", error=str(e) or "Watchlist change failed")
        changes.append(result)

    return {"trades": trades, "watchlist_changes": changes}


async def handle_chat(message: str) -> dict:
    """Process one user message and return {"message", "actions"} per PLAN §8."""
    history = db.get_chat_messages(HISTORY_LIMIT)
    db.insert_chat_message("user", message, None)

    if is_mock_mode():
        reply = mock_response(message)
    else:
        context = build_context(portfolio.get_portfolio(), watchlist.get_watchlist_with_prices())
        reply = await call_llm(build_messages(context, history, message))

    if reply is None:
        result = {"message": ERROR_MESSAGE, "actions": {"trades": [], "watchlist_changes": []}}
    else:
        result = {"message": reply.message, "actions": await execute_actions(reply)}

    db.insert_chat_message("assistant", result["message"], result["actions"])
    return result
