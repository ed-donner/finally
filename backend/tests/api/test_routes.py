"""REST routes: status codes, response shapes (PLAN §8), error format."""

import asyncio
import json

from fastapi.testclient import TestClient

from app.main import create_app
from app.market.stream import _generate_events


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_lifespan_starts_and_stops_source(app):
    with TestClient(app):
        state = app.state.services
        assert state.source.started
        assert len(state.source.get_tickers()) == 10
    assert state.source.stopped


def test_get_portfolio_fresh(client):
    r = client.get("/api/portfolio")
    assert r.status_code == 200
    assert r.json() == {
        "cash_balance": 10000.0,
        "positions_value": 0.0,
        "total_value": 10000.0,
        "unrealized_pnl": 0.0,
        "positions": [],
    }


def test_trade_buy_then_sell(client):
    r = client.post("/api/portfolio/trade", json={"ticker": "aapl", "quantity": 10, "side": "buy"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"trade", "portfolio"}
    assert set(body["trade"]) == {"id", "ticker", "side", "quantity", "price", "executed_at"}
    assert body["trade"]["ticker"] == "AAPL"
    assert body["trade"]["price"] == 190.0
    assert body["portfolio"]["cash_balance"] == 8100.0
    pos = body["portfolio"]["positions"][0]
    assert set(pos) == {
        "ticker", "quantity", "avg_cost", "current_price", "market_value",
        "unrealized_pnl", "unrealized_pnl_percent", "weight",
    }
    assert pos["weight"] == 0.19

    r = client.post("/api/portfolio/trade", json={"ticker": "AAPL", "quantity": 10, "side": "sell"})
    assert r.status_code == 200
    assert r.json()["portfolio"]["positions"] == []
    assert r.json()["portfolio"]["cash_balance"] == 10000.0


def test_trade_errors_are_400_with_detail(client):
    cases = [
        ({"ticker": "XYZ", "quantity": 1, "side": "buy"},
         "No price available for XYZ. Add it to the watchlist first."),
        ({"ticker": "TSLA", "quantity": 100, "side": "sell"},
         "Insufficient shares: hold 0, tried to sell 100"),
        ({"ticker": "NVDA", "quantity": 100, "side": "buy"},
         "Insufficient cash: need $80,000.00, have $10,000.00"),
    ]
    for payload, detail in cases:
        r = client.post("/api/portfolio/trade", json=payload)
        assert r.status_code == 400, payload
        assert r.json() == {"detail": detail}

    r = client.post("/api/portfolio/trade", json={"ticker": "AAPL", "quantity": 0, "side": "buy"})
    assert r.status_code == 400
    assert "detail" in r.json()


def test_trade_validation_error_is_422(client):
    r = client.post("/api/portfolio/trade", json={"ticker": "AAPL"})
    assert r.status_code == 422


def test_history(client):
    r = client.get("/api/portfolio/history")
    assert r.status_code == 200
    snaps = r.json()["snapshots"]
    assert len(snaps) == 1
    assert snaps[0]["total_value"] == 10000.0
    assert set(snaps[0]) == {"total_value", "recorded_at"}
    client.post("/api/portfolio/trade", json={"ticker": "AAPL", "quantity": 1, "side": "buy"})
    assert len(client.get("/api/portfolio/history").json()["snapshots"]) == 2


def test_watchlist_get(client):
    r = client.get("/api/watchlist")
    assert r.status_code == 200
    tickers = r.json()["tickers"]
    assert [t["ticker"] for t in tickers] == [
        "AAPL", "GOOGL", "MSFT", "AMZN", "TSLA", "NVDA", "META", "JPM", "V", "NFLX",
    ]
    assert set(tickers[0]) == {
        "ticker", "price", "previous_price", "session_open", "direction", "added_at",
    }


def test_watchlist_add_and_remove(client):
    r = client.post("/api/watchlist", json={"ticker": "pypl"})
    assert r.status_code == 200
    assert r.json()["ticker"] == "PYPL"
    assert r.json()["price"] == 60.0
    assert client.post("/api/watchlist", json={"ticker": "PYPL"}).status_code == 200
    assert [t["ticker"] for t in client.get("/api/watchlist").json()["tickers"]].count("PYPL") == 1

    r = client.delete("/api/watchlist/pypl")
    assert r.status_code == 204
    assert r.content == b""
    r = client.delete("/api/watchlist/PYPL")
    assert r.status_code == 404
    assert "detail" in r.json()


def test_watchlist_add_unpriced_returns_nulls(client):
    r = client.post("/api/watchlist", json={"ticker": "ABC"})
    assert r.status_code == 200
    assert r.json()["price"] is None


def test_watchlist_add_invalid_and_full(client):
    r = client.post("/api/watchlist", json={"ticker": "123"})
    assert r.status_code == 400
    assert "detail" in r.json()
    for i in range(10):
        assert client.post("/api/watchlist", json={"ticker": "Q" + "ABCDEFGHIJ"[i]}).status_code == 200
    r = client.post("/api/watchlist", json={"ticker": "ZZZ"})
    assert r.status_code == 400
    assert "full" in r.json()["detail"]


def test_remove_held_ticker_keeps_price(client):
    client.post("/api/portfolio/trade", json={"ticker": "AAPL", "quantity": 1, "side": "buy"})
    assert client.delete("/api/watchlist/AAPL").status_code == 204
    pos = client.get("/api/portfolio").json()["positions"][0]
    assert pos["current_price"] == 190.0
    # still sellable because it's still priced
    r = client.post("/api/portfolio/trade", json={"ticker": "AAPL", "quantity": 1, "side": "sell"})
    assert r.status_code == 200


def test_chat_router_mounted(client, monkeypatch):
    monkeypatch.setenv("LLM_MOCK", "true")
    r = client.get("/api/chat/history")
    assert r.status_code == 200
    assert "messages" in r.json()


def test_static_mounted_after_api(tmp_path, cache):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<html>hi</html>")
    from ..services.fakes import FakeSource

    app = create_app(
        db_path=str(tmp_path / "s.db"), cache=cache,
        source_factory=lambda c: FakeSource(c), static_dir=str(static),
    )
    with TestClient(app) as c:
        assert c.get("/").text == "<html>hi</html>"
        assert c.get("/api/health").json() == {"status": "ok"}


class _FakeRequest:
    def __init__(self, polls: int):
        self.polls = polls
        self.client = None

    async def is_disconnected(self) -> bool:
        self.polls -= 1
        return self.polls < 0


def test_sse_event_payload(cache):
    cache.update("AAPL", 190.0)
    cache.update("AAPL", 190.52)

    async def collect():
        return [e async for e in _generate_events(cache, _FakeRequest(1), interval=0)]

    events = asyncio.run(collect())
    assert events[0] == "retry: 1000\n\n"
    assert events[1].startswith("data: ")
    data = json.loads(events[1][len("data: "):])
    assert set(data["AAPL"]) == {
        "ticker", "price", "previous_price", "session_open", "timestamp",
        "change", "change_percent", "direction",
    }
    assert data["AAPL"]["session_open"] == 190.0
    assert data["AAPL"]["direction"] == "up"


def test_sse_route_registered(app):
    paths = [getattr(r, "path", None) for r in app.routes]
    assert "/api/stream/prices" in paths
