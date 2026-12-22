"""MassiveDataSource against a local HTTP server, through the real SDK."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from massive.rest.models import TickerSnapshot

from app.market import PriceCache
from app.market.massive_client import MassiveDataSource, extract_price, to_unix_seconds

AAPL = {
    "ticker": "AAPL",
    "updated": 1707580800000000000,
    "lastTrade": {"p": 190.5, "s": 10, "t": 1707580800123456789},
    "min": {"c": 190.45, "t": 1707580740000},
    "day": {"c": 190.4},
    "prevDay": {"c": 189.0},
}


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            httpd.paths.append(self.path)
            self.send_response(httpd.status)
            self.end_headers()
            self.wfile.write(json.dumps({"tickers": httpd.tickers}).encode())

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    httpd.paths, httpd.status, httpd.tickers = [], 200, [AAPL]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def source(server, monkeypatch):
    src = MassiveDataSource("test-key", PriceCache(), poll_interval=60)
    create = src._create_client

    def create_local():
        client = create()
        client.BASE = f"http://127.0.0.1:{server.server_port}"
        return client

    monkeypatch.setattr(src, "_create_client", create_local)
    return src


async def test_start_requests_stocks_url_and_prices_cache(server, source):
    await source.start(["aapl"])
    await source.stop()
    assert server.paths[0].startswith("/v2/snapshot/locale/us/markets/stocks/tickers?tickers=AAPL")
    update = source._cache.get("AAPL")
    assert update.price == 190.5
    assert update.previous_close == 189.0
    assert update.timestamp == pytest.approx(1707580800.123, abs=0.001)


@pytest.mark.parametrize("status", [401, 403, 429, 500])
async def test_http_error_is_survived_with_one_request(server, source, status):
    server.status = status
    await source.start(["AAPL"])
    await source.stop()
    assert len(server.paths) == 1
    assert source._cache.get("AAPL") is None


async def test_ticker_removed_mid_poll_does_not_return(source):
    source._tickers = ["AAPL"]
    await source.remove_ticker("AAPL")
    source._publish([TickerSnapshot.from_dict(AAPL)])
    assert "AAPL" not in source._cache


@pytest.mark.parametrize(
    ("dropped", "expected"),
    [
        ([], 190.5),
        (["lastTrade"], 190.45),
        (["lastTrade", "min"], 190.4),
        (["lastTrade", "min", "day"], 189.0),
    ],
)
def test_price_fallback_order(dropped, expected):
    raw = {k: v for k, v in AAPL.items() if k not in dropped}
    price, timestamp = extract_price(TickerSnapshot.from_dict(raw))
    assert price == expected
    assert 1707580000 < timestamp < 1707581000


def test_zeroed_bars_are_not_prices():
    raw = {"ticker": "X", "min": {"c": 0, "t": 0}, "day": {"c": 0}, "prevDay": {"c": 12.5}}
    assert extract_price(TickerSnapshot.from_dict(raw)) == (12.5, None)


@pytest.mark.parametrize("ts", [1707580800, 1707580800e3, 1707580800e6, 1707580800e9])
def test_timestamp_units(ts):
    assert to_unix_seconds(ts) == 1707580800
