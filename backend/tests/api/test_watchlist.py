"""Watchlist API and its sync with the market data source."""

from app.market import DEFAULT_TICKERS


def test_default_watchlist_with_prices(client):
    body = client.get("/api/watchlist").json()
    assert [e["ticker"] for e in body] == DEFAULT_TICKERS
    aapl = body[0]
    assert aapl["price"] == 190.0
    assert aapl["session_open"] == 190.0
    assert aapl["day_change_percent"] == 0.0
    assert aapl["direction"] == "flat"
    assert aapl["added_at"]


def test_add_ticker_is_priced_immediately(client, source):
    r = client.post("/api/watchlist", json={"ticker": "pypl"})
    assert r.status_code == 201
    entry = r.json()
    assert entry["ticker"] == "PYPL" and entry["price"] > 0
    assert "PYPL" in source.get_tickers()
    assert client.get("/api/watchlist").json()[-1]["ticker"] == "PYPL"


def test_add_duplicate_is_409(client):
    r = client.post("/api/watchlist", json={"ticker": "AAPL"})
    assert r.status_code == 409 and "already" in r.json()["detail"]


def test_add_invalid_symbol_is_400(client):
    r = client.post("/api/watchlist", json={"ticker": "not a ticker"})
    assert r.status_code == 400


def test_add_empty_is_422(client):
    assert client.post("/api/watchlist", json={"ticker": ""}).status_code == 422


def test_remove_ticker_stops_pricing(client, source, cache):
    assert client.delete("/api/watchlist/GOOGL").status_code == 204
    assert "GOOGL" not in [e["ticker"] for e in client.get("/api/watchlist").json()]
    assert "GOOGL" not in source.get_tickers()
    assert "GOOGL" not in cache


def test_remove_is_case_insensitive(client):
    assert client.delete("/api/watchlist/googl").status_code == 204


def test_remove_missing_is_404(client):
    assert client.delete("/api/watchlist/PYPL").status_code == 404


def test_remove_held_ticker_keeps_pricing(client, source):
    client.post("/api/portfolio/trade", json={"ticker": "AAPL", "quantity": 1, "side": "buy"})
    assert client.delete("/api/watchlist/AAPL").status_code == 204
    assert "AAPL" in source.get_tickers()
    position = client.get("/api/portfolio").json()["positions"][0]
    assert position["price_available"] is True
    # Selling out now that it's off the watchlist stops pricing it
    client.post("/api/portfolio/trade", json={"ticker": "AAPL", "quantity": 1, "side": "sell"})
    assert "AAPL" not in source.get_tickers()
