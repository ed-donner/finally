"""Deterministic mock LLM (PLAN §9, LLM_MOCK=true). E2E tests rely on these exact strings."""

from __future__ import annotations

import re

from .schema import LLMResponse, TradeRequest, WatchlistChange

BUY_RE = re.compile(r"\bbuy\s+(\d+(?:\.\d+)?)\s+([A-Za-z.]{1,6})\b", re.IGNORECASE)
SELL_RE = re.compile(r"\bsell\s+(\d+(?:\.\d+)?)\s+([A-Za-z.]{1,6})\b", re.IGNORECASE)
ADD_RE = re.compile(r"\badd\s+([A-Za-z.]{1,6})\b", re.IGNORECASE)
REMOVE_RE = re.compile(r"\bremove\s+([A-Za-z.]{1,6})\b", re.IGNORECASE)

MOCK_ACTIONS_MESSAGE = "Mock response: processing {n} action(s)."
MOCK_DEFAULT_MESSAGE = "Mock response: I'm FinAlly, your AI trading assistant."


def mock_response(user_message: str) -> LLMResponse:
    """Apply the keyword rules; actions keep the order in which they appear in the message."""
    trades: list[tuple[int, TradeRequest]] = []
    for side, pattern in (("buy", BUY_RE), ("sell", SELL_RE)):
        for m in pattern.finditer(user_message):
            trades.append(
                (m.start(), TradeRequest(ticker=m.group(2), side=side, quantity=float(m.group(1))))
            )

    changes: list[tuple[int, WatchlistChange]] = []
    for action, pattern in (("add", ADD_RE), ("remove", REMOVE_RE)):
        for m in pattern.finditer(user_message):
            changes.append((m.start(), WatchlistChange(ticker=m.group(1), action=action)))

    trades.sort(key=lambda x: x[0])
    changes.sort(key=lambda x: x[0])
    n = len(trades) + len(changes)
    message = MOCK_ACTIONS_MESSAGE.format(n=n) if n else MOCK_DEFAULT_MESSAGE
    return LLMResponse(
        message=message,
        trades=[t for _, t in trades],
        watchlist_changes=[c for _, c in changes],
    )
