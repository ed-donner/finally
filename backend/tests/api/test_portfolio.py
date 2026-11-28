"""Portfolio API: trades, valuation, P&L and history. Seed prices: AAPL 190, MSFT 420."""

import threading

import pytest

from app.db import repository
from app.services.portfolio import TradeError, _apply_trade


def buy(client, ticker, qty):
    return client.post("/api/portfolio/trade", json={"ticker": ticker, "quantity": qty, "side": "buy"})


def sell(client, ticker, qty):
    return client.post(
        "/api/portfolio/trade", json={"ticker": ticker, "quantity": qty, "side": "sell"}
    )


def test_fresh_portfolio(client):
    body = client.get("/api/portfolio").json()
    assert body["cash_balance"] == 10_000.0
    assert body["positions"] == []
    assert body["total_value"] == 10_000.0
    assert body["unrealized_pnl"] == 0.0


def test_buy_creates_position_and_spends_cash(client):
    r = buy(client, "AAPL", 10)
    assert r.status_code == 200
    trade, portfolio = r.json()["trade"], r.json()["portfolio"]
    assert trade["side"] == "buy" and trade["price"] == 190.0 and trade["total"] == 1900.0
    assert trade["cash_balance"] == 8100.0 and trade["position_quantity"] == 10
    assert portfolio["cash_balance"] == 8100.0
    [pos] = portfolio["positions"]
    assert pos["ticker"] == "AAPL" and pos["quantity"] == 10 and pos["avg_cost"] == 190.0
    assert pos["market_value"] == 1900.0 and pos["weight"] == 100.0
    assert portfolio["total_value"] == 10_000.0


def test_repeated_buys_average_cost(client, cache):
    buy(client, "AAPL", 10)  # @190
    cache.update("AAPL", 210.0)
    body = buy(client, "AAPL", 10).json()["portfolio"]  # @210
    assert body["positions"][0]["avg_cost"] == 200.0
    assert body["cash_balance"] == 10_000 - 1900 - 2100


def test_unrealized_pnl_follows_live_price(client, cache):
    buy(client, "AAPL", 10)
    cache.update("AAPL", 209.0)
    body = client.get("/api/portfolio").json()
    pos = body["positions"][0]
    assert pos["current_price"] == 209.0
    assert pos["unrealized_pnl"] == 190.0
    assert pos["unrealized_pnl_percent"] == 10.0
    assert body["total_value"] == 8100 + 2090
    assert body["unrealized_pnl"] == 190.0


def test_selling_at_a_loss(client, cache):
    buy(client, "AAPL", 10)
    cache.update("AAPL", 171.0)
    body = sell(client, "AAPL", 10).json()["portfolio"]
    assert body["cash_balance"] == 10_000 - 1900 + 1710
    assert body["positions"] == []


def test_partial_sell_keeps_avg_cost(client):
    buy(client, "AAPL", 10)
    body = sell(client, "AAPL", 4).json()
    assert body["trade"]["position_quantity"] == 6
    assert body["portfolio"]["positions"][0]["avg_cost"] == 190.0
    assert body["portfolio"]["cash_balance"] == 8100 + 760


def test_fractional_shares(client):
    body = buy(client, "AAPL", 0.5).json()
    assert body["trade"]["total"] == 95.0
    assert sell(client, "AAPL", 0.5).json()["portfolio"]["positions"] == []


def test_insufficient_cash_rejected_and_nothing_changes(client):
    r = buy(client, "AAPL", 1000)  # $190,000
    assert r.status_code == 400
    assert "Insufficient cash" in r.json()["detail"]
    body = client.get("/api/portfolio").json()
    assert body["cash_balance"] == 10_000.0 and body["positions"] == []


def test_can_spend_exactly_all_cash(client, cache):
    cache.update("AAPL", 100.0)
    assert buy(client, "AAPL", 100).json()["trade"]["cash_balance"] == 0.0


def test_selling_more_than_held_rejected(client):
    buy(client, "AAPL", 5)
    r = sell(client, "AAPL", 6)
    assert r.status_code == 400 and "Insufficient shares" in r.json()["detail"]


def test_selling_unowned_rejected(client):
    r = sell(client, "MSFT", 1)
    assert r.status_code == 400 and "you hold 0" in r.json()["detail"]


@pytest.mark.parametrize(
    "payload",
    [
        {"ticker": "AAPL", "quantity": 1, "side": "hold"},
        {"ticker": "AAPL", "quantity": 0, "side": "buy"},
        {"ticker": "AAPL", "quantity": -1, "side": "buy"},
        {"ticker": "AAPL", "side": "buy"},
        {"ticker": "", "quantity": 1, "side": "buy"},
    ],
)
def test_invalid_payloads_are_422(client, payload):
    assert client.post("/api/portfolio/trade", json=payload).status_code == 422


def test_invalid_symbol_is_400(client):
    r = buy(client, "$$$", 1)
    assert r.status_code == 400 and "Invalid ticker" in r.json()["detail"]


def test_lowercase_ticker_normalized(client):
    assert buy(client, " aapl ", 1).json()["trade"]["ticker"] == "AAPL"


def test_trade_is_logged(client, db):
    buy(client, "AAPL", 2)
    sell(client, "AAPL", 1)
    with db.read() as conn:
        trades = repository.list_trades(conn)
    assert [(t["side"], t["quantity"]) for t in trades] == [("sell", 1.0), ("buy", 2.0)]


def test_buying_off_watchlist_ticker_tracks_it_until_sold(client, source):
    assert "PYPL" not in source.get_tickers()
    assert buy(client, "PYPL", 1).status_code == 200
    assert "PYPL" in source.get_tickers()
    sell(client, "PYPL", 1)
    assert "PYPL" not in source.get_tickers()


def test_failed_buy_of_new_ticker_does_not_leave_it_tracked(client, source):
    assert buy(client, "PYPL", 1_000_000).status_code == 400
    assert "PYPL" not in source.get_tickers()


def test_selling_out_of_watchlist_ticker_keeps_tracking(client, source):
    buy(client, "AAPL", 1)
    sell(client, "AAPL", 1)
    assert "AAPL" in source.get_tickers()


def test_price_unavailable(client, cache, source, monkeypatch):
    async def add_without_price(ticker):  # behaves like Massive before its next poll
        pass

    monkeypatch.setattr(source, "add_ticker", add_without_price)
    r = buy(client, "ZZZZ", 1)
    assert r.status_code == 400 and "No price available" in r.json()["detail"]


def test_history_has_startup_snapshot_and_one_per_trade(client):
    assert len(client.get("/api/portfolio/history").json()) == 1  # recorded at startup
    buy(client, "AAPL", 1)
    sell(client, "AAPL", 1)
    history = client.get("/api/portfolio/history").json()
    assert len(history) == 3
    assert all(h["total_value"] == 10_000.0 for h in history)
    assert history == sorted(history, key=lambda h: h["recorded_at"])
    assert len(client.get("/api/portfolio/history?limit=2").json()) == 2


def test_history_limit_validated(client):
    assert client.get("/api/portfolio/history?limit=0").status_code == 422


def test_concurrent_buys_never_overspend(db):
    """BEGIN IMMEDIATE serializes check-then-spend across threads."""
    db.init()
    results = []

    def attempt():
        try:
            _apply_trade(db, "AAPL", "buy", 10, 100.0, "default")  # $1,000 each
            results.append("ok")
        except TradeError:
            results.append("rejected")

    threads = [threading.Thread(target=attempt) for _ in range(15)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("ok") == 10
    with db.read() as conn:
        assert repository.get_cash(conn) == 0.0
        assert repository.get_position(conn, "AAPL")["quantity"] == 100
