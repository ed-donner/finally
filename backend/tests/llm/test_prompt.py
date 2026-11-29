"""History summaries, context building and message assembly."""

from app.llm.prompt import (
    SYSTEM_PROMPT,
    build_messages,
    build_portfolio_context,
    format_history,
    summarize_actions,
)


def test_summarize_actions_example():
    actions = [
        {"type": "trade", "ticker": "NVDA", "side": "buy", "quantity": 5.0, "price": 875.2,
         "status": "executed", "error": None},
        {"type": "trade", "ticker": "TSLA", "side": "sell", "quantity": 100.0, "price": None,
         "status": "failed", "error": "Insufficient shares"},
    ]
    assert summarize_actions(actions) == (
        "[actions: buy 5 NVDA @875.20 executed; sell 100 TSLA failed: Insufficient shares]"
    )


def test_summarize_watchlist_and_empty():
    assert summarize_actions([]) == ""
    assert summarize_actions(None) == ""
    s = summarize_actions([{"type": "watchlist", "ticker": "PYPL", "action": "add",
                            "status": "executed", "error": None}])
    assert s == "[actions: watchlist add PYPL executed]"


def test_format_history_appends_summary_only_to_assistant():
    history = [
        {"role": "user", "content": "buy 5 NVDA", "actions": None},
        {"role": "assistant", "content": "Placing order.", "actions": [
            {"type": "trade", "ticker": "NVDA", "side": "buy", "quantity": 5.0,
             "price": 875.2, "status": "executed", "error": None}]},
        {"role": "assistant", "content": "Hi", "actions": []},
    ]
    out = format_history(history)
    assert out[0] == {"role": "user", "content": "buy 5 NVDA"}
    assert out[1]["content"] == "Placing order.\n[actions: buy 5 NVDA @875.20 executed]"
    assert out[2]["content"] == "Hi"


def test_format_history_keeps_last_20():
    history = [{"role": "user", "content": str(i), "actions": None} for i in range(30)]
    out = format_history(history)
    assert len(out) == 20 and out[0]["content"] == "10" and out[-1]["content"] == "29"


def test_portfolio_context_contents():
    portfolio = {"cash_balance": 8095.0, "positions_value": 1912.4, "total_value": 10007.4,
                 "unrealized_pnl": 7.4, "positions": [
                     {"ticker": "AAPL", "quantity": 10.0, "avg_cost": 190.5,
                      "current_price": 191.24, "market_value": 1912.4, "unrealized_pnl": 7.4,
                      "unrealized_pnl_percent": 0.39, "weight": 0.1911}]}
    watchlist = [
        {"ticker": "AAPL", "price": 191.24, "session_open": 190.0},
        {"ticker": "PYPL", "price": None, "session_open": None},
    ]
    ctx = build_portfolio_context(portfolio, watchlist)
    assert "Cash: $8,095.00" in ctx
    assert "Total value: $10,007.40" in ctx
    assert "AAPL: qty 10, avg cost $190.50" in ctx
    assert "(+0.39%)" in ctx and "weight 19.1%" in ctx
    assert "AAPL: $191.24, daily +0.65%" in ctx
    assert "PYPL: no price yet" in ctx


def test_portfolio_context_empty():
    ctx = build_portfolio_context({"cash_balance": 10000.0, "positions": []}, [])
    assert "Positions: none" in ctx and "(empty)" in ctx


def test_build_messages_order():
    msgs = build_messages("CTX", [{"role": "user", "content": "old", "actions": None}], "new")
    assert msgs[0] == {"role": "system", "content": SYSTEM_PROMPT}
    assert msgs[1] == {"role": "system", "content": "CTX"}
    assert msgs[2] == {"role": "user", "content": "old"}
    assert msgs[-1] == {"role": "user", "content": "new"}
    assert "FinAlly, an AI trading assistant" in SYSTEM_PROMPT
