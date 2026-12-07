"""Prompt construction for the FinAlly chat assistant."""

import json
import os

SYSTEM_PROMPT = """You are FinAlly, an AI trading assistant inside a simulated trading workstation.
The user trades a virtual portfolio with fake money; market orders fill instantly at the current price.

Your job:
- Analyze portfolio composition, risk concentration and P&L.
- Suggest trades with brief reasoning.
- Execute trades when the user asks for them or agrees to your suggestion, by listing them in "trades".
- Manage the watchlist proactively via "watchlist_changes" (action "add" or "remove").
- Only trade tickers that are currently tracked (on the watchlist or held). To trade a ticker that is
  not tracked, add it to the watchlist first and tell the user to ask again once it has a price.
- Buys need enough cash and sells need enough shares; quantities must be > 0 (fractional allowed).
- Be concise and data-driven. Use the numbers in the portfolio context below.
- Write "message" as if the actions will succeed; never claim an action you did not list.

Always respond with valid JSON matching the schema: {"message": str, "trades": [{"ticker", "side", "quantity"}],
"watchlist_changes": [{"ticker", "action"}]}. Use empty lists when there are no actions."""


def supported_tickers() -> list[str] | None:
    """The simulator's ticker universe, or None in Massive mode (validated live there)."""
    if os.environ.get("MASSIVE_API_KEY", "").strip():
        return None
    from app.market.seed_prices import SEED_PRICES

    return sorted(SEED_PRICES)


def build_context(portfolio: dict, watchlist: list[dict]) -> str:
    """Render the user's current state as a compact text block for the model."""
    lines = [
        "## Current portfolio",
        f"Cash: ${portfolio['cash_balance']:,.2f}",
        f"Total value: ${portfolio['total_value']:,.2f}",
        f"Unrealized P&L: ${portfolio['unrealized_pnl']:,.2f}",
    ]
    positions = portfolio.get("positions") or []
    if positions:
        lines.append("Positions:")
        for p in positions:
            lines.append(
                f"- {p['ticker']}: {p['quantity']} sh @ avg ${p['avg_cost']:.2f}, "
                f"now ${p['current_price']:.2f}, value ${p['market_value']:,.2f}, "
                f"P&L ${p['unrealized_pnl']:,.2f} ({p['unrealized_pnl_percent']:.2f}%)"
            )
    else:
        lines.append("Positions: none (all cash)")

    lines.append("## Watchlist")
    for w in watchlist:
        price = "no price yet" if w.get("price") is None else f"${w['price']:.2f}"
        change = w.get("session_change_percent")
        change_str = "" if change is None else f" ({change:+.2f}% today)"
        lines.append(f"- {w['ticker']}: {price}{change_str}")

    tickers = supported_tickers()
    if tickers is not None:
        lines.append("## Supported tickers (only these can be added or traded)")
        lines.append(", ".join(tickers))
    return "\n".join(lines)


def build_messages(context: str, history: list[dict], user_message: str) -> list[dict]:
    """System prompt + context, prior conversation, then the new user message."""
    messages = [{"role": "system", "content": f"{SYSTEM_PROMPT}\n\n{context}"}]
    for m in history:
        content = m["content"]
        if m["role"] == "assistant" and m.get("actions"):
            content = f"{content}\n[actions taken: {json.dumps(m['actions'])}]"
        messages.append({"role": m["role"], "content": content})
    messages.append({"role": "user", "content": user_message})
    return messages
