"""AI chat: portfolio-aware LLM assistant that can trade and manage the watchlist.

Flow (PLAN.md §9):
  1. load portfolio + watchlist context      5. parse the structured JSON reply
  2. load recent conversation history         6. auto-execute trades / watchlist changes
  3. build the prompt                         7. store both messages (+ executed actions)
  4. call the LLM (LiteLLM → OpenRouter →     8. return the complete response
     Cerebras) with structured output
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.db import DEFAULT_USER, Database, repository
from app.market import MarketDataSource, PriceCache
from app.services import portfolio as portfolio_service
from app.services import watchlist as watchlist_service

logger = logging.getLogger(__name__)

# --- LLM settings (cerebras-inference skill) ---

MODEL = "openrouter/openai/gpt-oss-120b"
EXTRA_BODY = {"provider": {"order": ["cerebras"]}}
LLM_TIMEOUT_SECONDS = 30.0

HISTORY_MESSAGES = 20  # prior turns sent to the LLM
MAX_ACTIONS = 10  # per reply, for each of trades and watchlist changes
MAX_MESSAGE_CHARS = 4000

SYSTEM_PROMPT = """You are FinAlly, an AI trading assistant inside a simulated trading \
workstation. The money is virtual, so you may act decisively.

You can:
- Analyze the user's portfolio: composition, concentration risk, unrealized P&L.
- Suggest trades with brief, data-driven reasoning.
- Execute market-order trades when the user asks for them or agrees to your suggestion.
- Add or remove watchlist tickers, proactively when it helps.

Rules:
- Use only the portfolio and price data provided below; never invent prices.
- Trades fill instantly at the current price. Buys need enough cash; sells need enough shares.
  Fractional quantities are allowed. Check affordability before proposing a buy.
- Only put trades in "trades" that the user has asked for or agreed to. If you are just
  suggesting, describe the idea in "message" and leave "trades" empty.
- Results of previous actions appear in the conversation as [Executed actions: ...]. If a
  trade failed, explain why and what the user could do instead.
- Be concise: a few sentences or a short list. Use $ amounts and percentages.

Always reply with JSON matching the schema:
{"message": string, "trades": [{"ticker": string, "side": "buy"|"sell", "quantity": number}],
 "watchlist_changes": [{"ticker": string, "action": "add"|"remove"}]}
Use empty lists when there is nothing to do."""


# --- Structured output schema ---


class TradeAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticker: str = Field(description="Ticker symbol, e.g. AAPL")
    side: Literal["buy", "sell"]
    # No gt=0 here: some providers' strict mode rejects numeric keywords like
    # exclusiveMinimum. execute_trade() rejects non-positive quantities with a clear error.
    quantity: float = Field(description="Number of shares (positive); fractional allowed")


class WatchlistChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticker: str
    action: Literal["add", "remove"]


class LLMReply(BaseModel):
    """The schema the LLM must follow. Every field is required (strict structured
    outputs reject optional fields); the prompt asks for empty lists instead."""

    model_config = ConfigDict(extra="forbid")
    message: str = Field(description="Conversational reply shown to the user")
    trades: list[TradeAction]
    watchlist_changes: list[WatchlistChange]


class ParsedReply(BaseModel):
    """A reply after lenient parsing. Invalid action items become `rejected` entries."""

    message: str
    trades: list[TradeAction] = []
    watchlist_changes: list[WatchlistChange] = []
    rejected: list[dict] = []


class ChatUnavailableError(RuntimeError):
    """The LLM could not be called (no API key, network, provider error)."""


# --- Mode ---


def is_mock_mode() -> bool:
    return os.environ.get("LLM_MOCK", "").strip().lower() in ("1", "true", "yes", "on")


# --- Step 1-3: context and prompt ---


def build_context(db: Database, cache: PriceCache, user_id: str = DEFAULT_USER) -> dict:
    """Compact, LLM-friendly snapshot of the user's account and watchlist."""
    portfolio = portfolio_service.get_portfolio(db, cache, user_id)
    watchlist = watchlist_service.list_watchlist(db, cache, user_id)
    return {
        "cash": portfolio["cash_balance"],
        "total_value": portfolio["total_value"],
        "positions_value": portfolio["positions_value"],
        "unrealized_pnl": portfolio["unrealized_pnl"],
        "unrealized_pnl_percent": portfolio["unrealized_pnl_percent"],
        "positions": [
            {
                k: p[k]
                for k in (
                    "ticker", "quantity", "avg_cost", "current_price", "market_value",
                    "unrealized_pnl", "unrealized_pnl_percent", "weight",
                )
            }
            for p in portfolio["positions"]
        ],
        "watchlist": [
            {"ticker": w["ticker"], "price": w["price"], "day_change_percent": w["day_change_percent"]}
            for w in watchlist
        ],
    }


def _history_content(row) -> str:
    """Prior assistant turns carry a summary of what actually executed."""
    content = row["content"]
    if row["role"] == "assistant" and row["actions"]:
        try:
            summary = summarize_actions(json.loads(row["actions"]))
        except (ValueError, TypeError):
            summary = ""
        if summary:
            content = f"{content}\n[Executed actions: {summary}]"
    return content


def build_messages(context: dict, history: list, user_message: str) -> list[dict]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "system",
            "content": "Current account state (live prices):\n"
            + json.dumps(context, separators=(",", ":")),
        },
        *({"role": r["role"], "content": _history_content(r)} for r in history),
        {"role": "user", "content": user_message},
    ]


# --- Step 4: LLM call ---


def call_llm(messages: list[dict]) -> str:
    """Blocking LiteLLM call via OpenRouter with Cerebras as provider. Returns raw JSON text."""
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        raise ChatUnavailableError(
            "AI chat isn't configured: set OPENROUTER_API_KEY in .env "
            "(or LLM_MOCK=true for offline testing)."
        )
    from litellm import completion  # deferred: litellm is slow to import

    try:
        response = completion(
            model=MODEL,
            messages=messages,
            response_format=LLMReply,
            reasoning_effort="low",
            extra_body=EXTRA_BODY,
            timeout=LLM_TIMEOUT_SECONDS,
        )
        content = response.choices[0].message.content
    except Exception as exc:  # auth, rate limit, network, provider errors
        logger.exception("LLM call failed")
        raise ChatUnavailableError(f"The AI service is unavailable right now ({type(exc).__name__}).") from exc
    if not content:
        raise ChatUnavailableError("The AI service returned an empty response.")
    return content


_MOCK_TRADE_RE = re.compile(
    r"\b(buy|sell)\s+(\d+(?:\.\d+)?)\s+(?:shares?\s+(?:of\s+)?)?\$?([A-Za-z][A-Za-z.\-]{0,9})\b",
    re.IGNORECASE,
)
_MOCK_WATCH_RE = re.compile(
    r"\b(add|watch|remove|unwatch|drop)\s+\$?([A-Za-z][A-Za-z.\-]{0,9})\b", re.IGNORECASE
)
_MOCK_STOPWORDS = {"TO", "THE", "A", "AN", "IT", "FROM", "MY", "SOME", "MORE", "SHARES", "SHARE"}


def mock_llm(user_message: str, context: dict) -> str:
    """Deterministic stand-in for the LLM (LLM_MOCK=true), for E2E tests and offline dev.

    Understands "buy 5 AAPL", "sell 2 shares of MSFT", "add PYPL", "remove GOOGL".
    """
    trades = [
        {"ticker": t.upper(), "side": side.lower(), "quantity": float(q)}
        for side, q, t in _MOCK_TRADE_RE.findall(user_message)
    ]
    changes = [
        {"ticker": t.upper(), "action": "add" if verb.lower() in ("add", "watch") else "remove"}
        for verb, t in _MOCK_WATCH_RE.findall(user_message)
        if t.upper() not in _MOCK_STOPWORDS
    ]
    if trades or changes:
        parts = [f"{t['side']} {t['quantity']:g} {t['ticker']}" for t in trades]
        parts += [f"{c['action']} {c['ticker']}" for c in changes]
        message = "Mock mode: on it: " + ", ".join(parts) + "."
    else:
        message = (
            f"Mock mode: you have ${context['cash']:,.2f} in cash and "
            f"{len(context['positions'])} open position(s). "
            "Ask me to buy, sell, add or remove a ticker."
        )
    return json.dumps({"message": message, "trades": trades, "watchlist_changes": changes})


# --- Step 5: parsing ---


def _extract_json(raw: str) -> Any:
    text = raw.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if 0 <= start < end:
            return json.loads(text[start : end + 1])  # may raise ValueError
        raise


def parse_reply(raw: str) -> ParsedReply:
    """Lenient parsing of the LLM's output.

    - Valid JSON → message plus each action validated on its own; invalid action
      items are reported in `rejected` instead of discarding the whole reply.
    - Not JSON at all → the text becomes the message, with no actions.
    """
    try:
        data = _extract_json(raw)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("message"), str):
        text = raw.strip() if isinstance(raw, str) else ""
        logger.warning("LLM reply was not valid structured JSON; using it as plain text")
        return ParsedReply(message=text or "Sorry, I couldn't produce a response. Please try again.")

    reply = ParsedReply(message=data["message"].strip())
    for key, model, target in (
        ("trades", TradeAction, reply.trades),
        ("watchlist_changes", WatchlistChange, reply.watchlist_changes),
    ):
        items = data.get(key) or []
        if not isinstance(items, list):
            items = [items]
        for item in items:
            if len(target) >= MAX_ACTIONS:
                reply.rejected.append({"kind": key, "item": item, "error": "Too many actions"})
                continue
            try:
                target.append(model.model_validate(item))
            except ValidationError:
                reply.rejected.append(
                    {"kind": key, "item": item, "error": "Invalid instruction from the assistant"}
                )
    return reply


# --- Step 6: execution ---


async def execute_actions(
    reply: ParsedReply,
    db: Database,
    cache: PriceCache,
    source: MarketDataSource,
    user_id: str = DEFAULT_USER,
) -> dict:
    """Run watchlist changes, then trades, through the same services as manual actions.
    Failures don't stop later actions; each result records its own status."""
    watchlist_results = []
    for change in reply.watchlist_changes:
        result = {"ticker": change.ticker.strip().upper(), "action": change.action}
        try:
            if change.action == "add":
                entry, created = await watchlist_service.add_to_watchlist(
                    db, cache, source, change.ticker, user_id
                )
                result.update(ticker=entry["ticker"], status="added" if created else "unchanged")
                if not created:
                    result["note"] = "Already on the watchlist"
            else:
                removed = await watchlist_service.remove_from_watchlist(
                    db, source, change.ticker, user_id
                )
                result["status"] = "removed" if removed else "unchanged"
                if not removed:
                    result["note"] = "Was not on the watchlist"
        except watchlist_service.WatchlistError as exc:
            result.update(status="failed", error=str(exc))
        watchlist_results.append(result)

    trade_results = []
    for trade in reply.trades:
        try:
            executed = await portfolio_service.execute_trade(
                db, cache, source, trade.ticker, trade.side, trade.quantity, user_id
            )
            trade_results.append({"status": "executed", **executed.to_dict()})
        except portfolio_service.TradeError as exc:
            trade_results.append(
                {
                    "status": "failed",
                    "ticker": trade.ticker.strip().upper(),
                    "side": trade.side,
                    "quantity": trade.quantity,
                    "error": str(exc),
                }
            )

    for rejected in reply.rejected:
        bucket = trade_results if rejected["kind"] == "trades" else watchlist_results
        bucket.append({"status": "failed", "error": rejected["error"], "raw": rejected["item"]})

    return {"trades": trade_results, "watchlist_changes": watchlist_results}


def summarize_actions(actions: dict) -> str:
    """One-line summary for the conversation history fed back to the LLM."""
    parts = []
    for t in actions.get("trades", []):
        if t.get("status") == "executed":
            parts.append(f"{t['side']} {t['quantity']:g} {t['ticker']} @ ${t['price']:,.2f} OK")
        else:
            parts.append(f"trade {t.get('ticker', '?')} FAILED: {t.get('error')}")
    for w in actions.get("watchlist_changes", []):
        if w.get("status") == "failed":
            parts.append(f"watchlist {w.get('ticker', '?')} FAILED: {w.get('error')}")
        else:
            parts.append(f"watchlist {w['action']} {w['ticker']}: {w['status']}")
    return "; ".join(parts)


# --- Steps 1-8 together ---


async def handle_chat(
    db: Database,
    cache: PriceCache,
    source: MarketDataSource,
    user_message: str,
    user_id: str = DEFAULT_USER,
) -> dict:
    """Process one user message end to end and return the assistant's response."""
    user_message = user_message.strip()[:MAX_MESSAGE_CHARS]

    context = build_context(db, cache, user_id)
    with db.read() as conn:
        history = repository.list_chat_messages(conn, HISTORY_MESSAGES, user_id)
    with db.transaction() as conn:
        repository.insert_chat_message(conn, "user", user_message, None, user_id)

    error = None
    try:
        if is_mock_mode():
            raw = mock_llm(user_message, context)
        else:
            messages = build_messages(context, history, user_message)
            raw = await asyncio.to_thread(call_llm, messages)
        reply = parse_reply(raw)
        actions = await execute_actions(reply, db, cache, source, user_id)
    except ChatUnavailableError as exc:
        error = str(exc)
        reply = ParsedReply(message=f"Sorry, I can't respond right now. {exc}")
        actions = {"trades": [], "watchlist_changes": []}

    has_actions = bool(actions["trades"] or actions["watchlist_changes"])
    with db.transaction() as conn:
        message_id, created_at = repository.insert_chat_message(
            conn, "assistant", reply.message, json.dumps(actions) if has_actions else None, user_id
        )

    return {
        "id": message_id,
        "role": "assistant",
        "message": reply.message,
        "actions": actions,
        "error": error,
        "created_at": created_at,
        "portfolio": portfolio_service.get_portfolio(db, cache, user_id),
    }


def get_chat_history(db: Database, limit: int = 50, user_id: str = DEFAULT_USER) -> list[dict]:
    with db.read() as conn:
        rows = repository.list_chat_messages(conn, limit, user_id)
    return [
        {
            "id": r["id"],
            "role": r["role"],
            "content": r["content"],
            "actions": json.loads(r["actions"]) if r["actions"] else None,
            "created_at": r["created_at"],
        }
        for r in rows
    ]
