"""System prompt, portfolio context and conversation history formatting (PLAN §9)."""

from __future__ import annotations

import json

HISTORY_LIMIT = 20

SYSTEM_PROMPT = """You are FinAlly, an AI trading assistant inside a simulated trading workstation.
The user trades a virtual portfolio with fake money; market orders fill instantly at the current price.

You can:
- Analyze portfolio composition, risk concentration and P&L.
- Suggest trades with brief, data-driven reasoning.
- Execute trades when the user asks for them or agrees to a suggestion, via `trades`.
- Manage the watchlist proactively via `watchlist_changes` ("add" / "remove").

Rules:
- Only tickers that are tracked (on the watchlist or held) have a price and can be traded.
  To trade anything else, add it via `watchlist_changes` in the same response; watchlist changes
  are applied before trades and a newly added ticker is priced immediately, so "add X and buy N X"
  works in one turn: include both the watchlist add AND the trade. Do not withhold a requested
  trade just because the context shows no price yet for that ticker.
- Quantities are numbers of shares (fractional allowed, > 0). Respect available cash for buys and
  held quantity for sells.
- Your `message` is written before execution and results are shown to the user separately, so
  phrase trade confirmations as intent ("Placing an order to buy 5 NVDA..."), never as done.
- Previous assistant turns may end with "[actions: ...]" showing what actually happened; use it.
- Be concise and data-driven. Use the portfolio context below; do not invent prices.
- Always respond with valid JSON matching the schema: {"message": str, "trades": [...],
  "watchlist_changes": [...]}. Use empty arrays when there are no actions."""


def _money(v) -> str:
    return "n/a" if v is None else f"${v:,.2f}"


def _qty(q) -> str:
    return f"{float(q):g}"


def build_portfolio_context(portfolio: dict, watchlist: list[dict]) -> str:
    """Compact text summary of cash, positions with P&L, watchlist with daily change, total."""
    lines = [
        "## Current portfolio",
        f"Cash: {_money(portfolio.get('cash_balance'))}",
        f"Positions value: {_money(portfolio.get('positions_value'))}",
        f"Total value: {_money(portfolio.get('total_value'))}",
        f"Unrealized P&L: {_money(portfolio.get('unrealized_pnl'))}",
    ]
    positions = portfolio.get("positions") or []
    if positions:
        lines.append("Positions:")
        for p in positions:
            pct = p.get("unrealized_pnl_percent")
            weight = p.get("weight")
            lines.append(
                f"- {p['ticker']}: qty {_qty(p['quantity'])}, avg cost {_money(p.get('avg_cost'))}, "
                f"price {_money(p.get('current_price'))}, value {_money(p.get('market_value'))}, "
                f"P&L {_money(p.get('unrealized_pnl'))}"
                + (f" ({pct:+.2f}%)" if pct is not None else "")
                + (f", weight {weight * 100:.1f}%" if weight is not None else "")
            )
    else:
        lines.append("Positions: none")

    lines.append("## Watchlist (daily change vs session open)")
    if not watchlist:
        lines.append("(empty)")
    for w in watchlist:
        price = w.get("price")
        open_ = w.get("session_open")
        if price is None:
            lines.append(f"- {w['ticker']}: no price yet")
            continue
        change = ""
        if open_:
            change = f", daily {(price - open_) / open_ * 100:+.2f}%"
        lines.append(f"- {w['ticker']}: {_money(price)}{change}")
    return "\n".join(lines)


def summarize_action(a: dict) -> str:
    status = a.get("status", "?")
    if a.get("type") == "trade":
        text = f"{a.get('side')} {_qty(a.get('quantity', 0))} {a.get('ticker')}"
        if a.get("price") is not None:
            text += f" @{a['price']:.2f}"
    else:
        text = f"watchlist {a.get('action')} {a.get('ticker')}"
    text += f" {status}"
    if status == "failed" and a.get("error"):
        text += f": {a['error']}"
    return text


def summarize_actions(actions: list[dict] | None) -> str:
    """e.g. `[actions: buy 5 NVDA @875.20 executed; sell 100 TSLA failed: Insufficient shares]`"""
    if not actions:
        return ""
    return "[actions: " + "; ".join(summarize_action(a) for a in actions) + "]"


def format_history(history: list[dict]) -> list[dict]:
    """Convert stored chat rows (oldest first) into LLM messages."""
    out = []
    for row in history[-HISTORY_LIMIT:]:
        role = row.get("role")
        if role not in ("user", "assistant"):
            continue
        content = row.get("content") or ""
        if role == "assistant":
            actions = row.get("actions")
            if isinstance(actions, str):  # tolerate undecoded JSON
                try:
                    actions = json.loads(actions)
                except ValueError:
                    actions = None
            summary = summarize_actions(actions)
            if summary:
                content = f"{content}\n{summary}" if content else summary
        out.append({"role": role, "content": content})
    return out


def build_messages(context: str, history: list[dict], user_message: str) -> list[dict]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "system", "content": context},
        *format_history(history),
        {"role": "user", "content": user_message},
    ]
