"""Mock-mode keyword rules and exact strings (PLAN §9)."""

from app.llm import mock_response


def test_default_message_no_actions():
    r = mock_response("hello there")
    assert r.message == "Mock response: I'm FinAlly, your AI trading assistant."
    assert r.trades == [] and r.watchlist_changes == []


def test_add_and_buy():
    r = mock_response("add PYPL and buy 5 PYPL")
    assert r.message == "Mock response: processing 2 action(s)."
    assert [(c.ticker, c.action) for c in r.watchlist_changes] == [("PYPL", "add")]
    assert [(t.side, t.ticker, t.quantity) for t in r.trades] == [("buy", "PYPL", 5.0)]


def test_sell_case_insensitive_and_fractional():
    r = mock_response("SELL 1000 aapl")
    assert r.message == "Mock response: processing 1 action(s)."
    assert [(t.side, t.ticker, t.quantity) for t in r.trades] == [("sell", "AAPL", 1000.0)]
    r = mock_response("Buy 2.5 brk.b")
    assert [(t.ticker, t.quantity) for t in r.trades] == [("BRK.B", 2.5)]


def test_all_matches_collected_in_message_order():
    r = mock_response("sell 1 TSLA, buy 2 NVDA, remove META, add PYPL, buy 3 AAPL")
    assert r.message == "Mock response: processing 5 action(s)."
    assert [(t.side, t.ticker) for t in r.trades] == [
        ("sell", "TSLA"), ("buy", "NVDA"), ("buy", "AAPL")]
    assert [(c.action, c.ticker) for c in r.watchlist_changes] == [
        ("remove", "META"), ("add", "PYPL")]


def test_no_match_without_quantity():
    r = mock_response("should I buy NVDA?")
    assert r.trades == []
    assert r.message == "Mock response: I'm FinAlly, your AI trading assistant."
