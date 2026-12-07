"""REST API tests: status codes and response shapes (PLAN §8)."""

import pytest

from app import db
from app.main import _snapshot_once
from app.market.seed_prices import SEED_PRICES


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_lifespan_tracks_default_watchlist(client):
    assert set(client.source.get_tickers()) == set(db.DEFAULT_WATCHLIST)


def test_get_portfolio_initial(client):
    r = client.get("/api/portfolio")
    assert r.status_code == 200
    assert r.json() == {
        "cash_balance": 10000.0,
        "total_value": 10000.0,
        "unrealized_pnl": 0.0,
        "positions": [],
    }


def test_buy_trade(client):
    r = client.post("/api/portfolio/trade", json={"ticker": "aapl", "side": "buy", "quantity": 10})
    assert r.status_code == 200
    body = r.json()
    assert body["trade"]["ticker"] == "AAPL"
    assert body["trade"]["price"] == 190.0
    assert set(body["trade"]) == {"ticker", "side", "quantity", "price", "executed_at"}
    assert body["portfolio"]["cash_balance"] == 8100.0
    assert body["portfolio"]["positions"][0]["ticker"] == "AAPL"


@pytest.mark.parametrize(
    "payload,detail",
    [
        ({"ticker": "AAPL", "side": "buy", "quantity": 1000}, "Insufficient cash"),
        ({"ticker": "AAPL", "side": "sell", "quantity": 1}, "Insufficient shares"),
        ({"ticker": "AAPL", "side": "buy", "quantity": 0}, "Quantity must be greater than 0"),
        ({"ticker": "PYPL", "side": "buy", "quantity": 1}, "No live price for PYPL"),
    ],
)
def test_trade_business_errors_400(client, payload, detail):
    r = client.post("/api/portfolio/trade", json=payload)
    assert r.status_code == 400
    assert r.json() == {"detail": detail}


@pytest.mark.parametrize(
    "payload",
    [{"ticker": "AAPL"}, {"ticker": "AAPL", "side": "hold", "quantity": 1}, {"side": "buy", "quantity": 1}],
)
def test_trade_malformed_422(client, payload):
    assert client.post("/api/portfolio/trade", json=payload).status_code == 422


def test_history(client):
    _snapshot_once()
    r = client.get("/api/portfolio/history")
    assert r.status_code == 200
    snaps = r.json()["snapshots"]
    assert snaps[-1]["total_value"] == 10000.0
    assert set(snaps[-1]) == {"total_value", "recorded_at"}


def test_watchlist_get(client):
    r = client.get("/api/watchlist")
    assert r.status_code == 200
    tickers = r.json()["tickers"]
    assert [t["ticker"] for t in tickers] == db.DEFAULT_WATCHLIST
    assert tickers[0] == {"ticker": "AAPL", "price": 190.0, "session_change_percent": 0.0}


def test_watchlist_add_and_remove(client):
    r = client.post("/api/watchlist", json={"ticker": "pypl"})
    assert r.status_code == 200
    assert r.json() == {"ticker": "PYPL"}
    rows = {t["ticker"]: t for t in client.get("/api/watchlist").json()["tickers"]}
    assert rows["PYPL"]["price"] == SEED_PRICES["PYPL"]
    assert client.post("/api/watchlist", json={"ticker": "PYPL"}).status_code == 200

    assert client.delete("/api/watchlist/pypl").status_code == 204
    assert "PYPL" not in [t["ticker"] for t in client.get("/api/watchlist").json()["tickers"]]
    assert client.delete("/api/watchlist/PYPL").status_code == 204


def test_watchlist_unknown_ticker(client):
    r = client.post("/api/watchlist", json={"ticker": "APPL"})
    assert r.status_code == 400
    assert r.json() == {"detail": "Unknown ticker: APPL"}


def test_watchlist_malformed(client):
    assert client.post("/api/watchlist", json={}).status_code == 422


def test_chat_router_included(client):
    r = client.post("/api/chat", json={"message": "hello"})
    assert r.status_code == 200
    assert r.json()["message"] == "This is a mock response from FinAlly."
    assert client.get("/api/chat/history").status_code == 200


def test_static_and_spa_fallback(client):
    assert client.get("/").text == "<html>home</html>"
    assert client.get("/_next/app.js").text == "console.log(1)"
    assert client.get("/some/client/route").text == "<html>home</html>"


def test_unknown_api_route_is_404_json(client):
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")


def test_path_traversal_blocked(client, static_dir):
    (static_dir.parent / "secret.txt").write_text("secret")
    r = client.get("/..%2Fsecret.txt")
    assert "secret" not in r.text
