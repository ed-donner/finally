"""App wiring: health, startup state, persistence, static files."""

from fastapi.testclient import TestClient

from app.db import Database
from app.main import create_app
from app.market import PriceCache

from .conftest import FrozenSimulator


def _app(db_path, static_dir):
    cache = PriceCache()
    source = FrozenSimulator(cache)
    return create_app(Database(db_path), cache, source, static_dir=static_dir)


def test_health(client):
    body = client.get("/api/health").json()
    assert body == {
        "status": "ok",
        "database": "ok",
        "market_source": "FrozenSimulator",
        "tickers_tracked": 10,
        "tickers_priced": 10,
    }


def test_source_started_with_watchlist_and_positions(tmp_path):
    db_path = tmp_path / "finally.db"
    with TestClient(_app(db_path, tmp_path / "none")) as c:
        c.post("/api/watchlist", json={"ticker": "PYPL"})
        c.post("/api/portfolio/trade", json={"ticker": "UBER", "quantity": 1, "side": "buy"})
        c.delete("/api/watchlist/AAPL")
    app = _app(db_path, tmp_path / "none")
    with TestClient(app) as c:  # restart on the same database file
        tickers = app.state.market_source.get_tickers()
        assert "PYPL" in tickers and "UBER" in tickers and "AAPL" not in tickers
        portfolio = c.get("/api/portfolio").json()
        assert [p["ticker"] for p in portfolio["positions"]] == ["UBER"]
        assert portfolio["cash_balance"] < 10_000


def test_static_frontend_served_and_api_still_wins(tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<h1>FinAlly</h1>")
    with TestClient(_app(tmp_path / "f.db", static)) as c:
        assert c.get("/").text == "<h1>FinAlly</h1>"
        assert c.get("/api/health").json()["status"] == "ok"


def test_unknown_api_route_is_404_json(client):
    r = client.get("/api/nope")
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}


def test_snapshot_loop_records_periodically(tmp_path):
    import time

    cache = PriceCache()
    source = FrozenSimulator(cache)
    app = create_app(
        Database(tmp_path / "f.db"), cache, source, snapshot_interval=0.05,
        static_dir=tmp_path / "none",
    )
    with TestClient(app) as c:
        time.sleep(0.3)
        assert len(c.get("/api/portfolio/history").json()) >= 3
