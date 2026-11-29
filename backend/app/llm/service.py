"""Chat orchestration: context → LLM (or mock) → execute actions → store → respond."""

from __future__ import annotations

import logging

from . import client
from .mock import mock_response
from .prompt import HISTORY_LIMIT, build_messages, build_portfolio_context
from .schema import LLMResponse, TradeRequest, WatchlistChange

logger = logging.getLogger(__name__)


def _services():
    """Indirection so tests can substitute a fake services module."""
    from app import services

    return services


def _expected_errors(svc) -> tuple[type[BaseException], ...]:
    return tuple(
        e for e in (getattr(svc, "TradeError", None), getattr(svc, "NotFoundError", None)) if e
    )


async def _run_watchlist_change(state, change: WatchlistChange, svc) -> dict:
    result = {
        "type": "watchlist",
        "ticker": change.ticker,
        "action": change.action,
        "status": "executed",
        "error": None,
    }
    try:
        if change.action == "add":
            await svc.add_to_watchlist(state, change.ticker)
        else:
            await svc.remove_from_watchlist(state, change.ticker)
    except _expected_errors(svc) as e:
        result.update(status="failed", error=str(e))
    except Exception as e:  # never let one action break the turn
        logger.exception("Unexpected error in watchlist action %s", change)
        result.update(status="failed", error=str(e) or "Unexpected error")
    return result


async def _run_trade(state, trade: TradeRequest, svc) -> dict:
    result = {
        "type": "trade",
        "ticker": trade.ticker,
        "side": trade.side,
        "quantity": float(trade.quantity),
        "price": None,
        "status": "executed",
        "error": None,
    }
    try:
        executed = await svc.execute_trade(state, trade.ticker, trade.side, trade.quantity)
        result.update(
            ticker=executed.get("ticker", trade.ticker),
            quantity=executed.get("quantity", result["quantity"]),
            price=executed.get("price"),
        )
    except _expected_errors(svc) as e:
        result.update(status="failed", error=str(e))
    except Exception as e:
        logger.exception("Unexpected error in trade action %s", trade)
        result.update(status="failed", error=str(e) or "Unexpected error")
    return result


async def execute_actions(state, parsed: LLMResponse) -> list[dict]:
    """Watchlist changes first, then trades, each in order and independent (no rollback)."""
    svc = _services()
    results = []
    for change in parsed.watchlist_changes:
        results.append(await _run_watchlist_change(state, change, svc))
    for trade in parsed.trades:
        results.append(await _run_trade(state, trade, svc))
    return results


async def _get_reply(state, user_message: str) -> LLMResponse | str:
    """Returns the parsed LLM response, or a plain message when no actions should run."""
    if client.is_mock_mode():
        return mock_response(user_message)
    api_key = client.get_api_key()
    if not api_key:
        return client.NOT_CONFIGURED_MESSAGE
    try:
        svc = _services()
        context = build_portfolio_context(svc.get_portfolio(state), svc.get_watchlist(state))
        history = state.db.get_chat_messages(HISTORY_LIMIT)
        messages = build_messages(context, history, user_message)
        return await client.call_llm(messages, api_key)
    except Exception:
        logger.exception("Chat LLM request failed")
        return client.ERROR_MESSAGE


async def handle_chat(state, user_message: str) -> dict:
    """Process one chat turn and return `{"message", "actions"}` (PLAN §8)."""
    reply = await _get_reply(state, user_message)
    if isinstance(reply, LLMResponse):
        message = reply.message
        actions = await execute_actions(state, reply)
    else:
        message, actions = reply, []

    state.db.insert_chat_message("user", user_message, None)
    state.db.insert_chat_message("assistant", message, actions)
    return {"message": message, "actions": actions}


def get_history(state, limit: int = 50) -> list[dict]:
    rows = state.db.get_chat_messages(limit)
    return [
        {
            "id": r["id"],
            "role": r["role"],
            "content": r["content"],
            "actions": r.get("actions"),
            "created_at": r["created_at"],
        }
        for r in rows
    ]
