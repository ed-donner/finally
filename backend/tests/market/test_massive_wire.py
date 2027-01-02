"""Tests MassiveDataSource through the real client against a local HTTP server."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import pytest
from massive import RESTClient
from massive.rest.models import TickerSnapshot

from app.market.cache import PriceCache
from app.market.massive_client import MassiveDataSource, extract_price

SNAPSHOT = {
    "ticker": "AAPL",
    "updated": 1605192894630916600,
    "day": {"o": 189.0, "h": 191.0, "l": 188.0, "c": 190.4, "v": 1000},
    "prevDay": {"o": 187.0, "h": 189.0, "l": 186.0, "c": 188.0, "v": 1000},
    "min": {"c": 190.45, "t": 1605192840000},
    "lastTrade": {"p": 190.5, "s": 5, "t": 1605192894630916600, "x": 4},
}


@pytest.fixture
def api():
    """Local stand-in for api.massive.com. Records paths; status is settable."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.paths.append(self.path)
            body = json.dumps({"status": "OK", "tickers": [SNAPSHOT]}).encode()
            self.send_response(self.server.status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.paths, server.status = [], 200
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"

    def client(**kwargs):
        return RESTClient(base=base, **kwargs)

    with patch("app.market.massive_client.RESTClient", client):
        yield server
    server.shutdown()
    server.server_close()


async def test_start_requests_correct_url_and_fills_cache(api):
    cache = PriceCache()
    source = MassiveDataSource("key", cache, poll_interval=60)
    await source.start(["aapl"])
    await source.stop()

    assert api.paths[0].startswith("/v2/snapshot/locale/us/markets/stocks/tickers?")
    assert "tickers=AAPL" in api.paths[0]
    update = cache.get("AAPL")
    assert update.price == 190.5
    assert update.timestamp == pytest.approx(1605192894.63)
    assert update.day_change_percent == pytest.approx(1.3298)


@pytest.mark.parametrize("status", [401, 403, 429, 500])
async def test_http_error_is_one_request_and_keeps_last_price(api, status):
    cache = PriceCache()
    source = MassiveDataSource("key", cache, poll_interval=60)
    await source.start(["AAPL"])
    api.paths.clear()
    api.status = status
    await source._poll_once()
    await source.stop()

    assert len(api.paths) == 1
    assert cache.get_price("AAPL") == 190.5


@pytest.mark.parametrize(
    ("missing", "expected"),
    [
        ([], (190.5, 1605192894.63)),
        (["lastTrade"], (190.45, 1605192840.0)),
        (["lastTrade", "min"], (190.4, 1605192894.63)),
        (["lastTrade", "min", "day"], (188.0, 1605192894.63)),
    ],
)
def test_price_fallback_order(missing, expected):
    data = {k: v for k, v in SNAPSHOT.items() if k not in missing}
    assert extract_price(TickerSnapshot.from_dict(data)) == pytest.approx(expected)


def test_zero_day_bar_is_not_a_price():
    snap = TickerSnapshot.from_dict({"ticker": "AAPL", "day": {"c": 0}, "prevDay": {"c": 188.0}})
    assert extract_price(snap) == (188.0, None)


def test_no_price_at_all():
    assert extract_price(TickerSnapshot.from_dict({"ticker": "AAPL"})) is None


async def test_ticker_removed_during_request_stays_removed():
    cache = PriceCache()
    source = MassiveDataSource("key", cache, poll_interval=60)
    source._tickers, source._client = ["AAPL"], object()

    def fetch(client, tickers):
        source._tickers = []  # As if remove_ticker() ran mid-request
        return [TickerSnapshot.from_dict(SNAPSHOT)]

    with patch.object(source, "_fetch_snapshots", fetch):
        await source._poll_once()
    assert cache.get("AAPL") is None
