"""Tests for session_open tracking and the stream router factory."""

from app.market import PriceCache, PriceUpdate, create_stream_router


class TestSessionOpen:
    def test_first_price_becomes_session_open(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        cache.update("AAPL", 191.5)
        update = cache.update("AAPL", 189.25)
        assert update.session_open == 190.0
        assert update.previous_price == 191.5

    def test_session_open_rounded(self):
        cache = PriceCache()
        update = cache.update("AAPL", 190.123)
        assert update.session_open == 190.12

    def test_session_open_per_ticker(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        cache.update("MSFT", 420.0)
        cache.update("AAPL", 200.0)
        assert cache.get("AAPL").session_open == 190.0
        assert cache.get("MSFT").session_open == 420.0

    def test_remove_clears_session_open(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        cache.remove("AAPL")
        update = cache.update("AAPL", 250.0)
        assert update.session_open == 250.0

    def test_remove_bumps_version(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        v = cache.version
        cache.remove("AAPL")
        assert cache.version == v + 1

    def test_to_dict_includes_session_open(self):
        cache = PriceCache()
        cache.update("AAPL", 190.0)
        d = cache.update("AAPL", 192.0).to_dict()
        assert d["session_open"] == 190.0
        assert d["change"] == 2.0

    def test_to_dict_session_open_fallback(self):
        update = PriceUpdate(ticker="AAPL", price=190.5, previous_price=190.0, timestamp=1.0)
        assert update.to_dict()["session_open"] == 190.5


class TestStreamRouterFactory:
    def test_each_call_creates_new_router(self):
        r1 = create_stream_router(PriceCache())
        r2 = create_stream_router(PriceCache())
        assert r1 is not r2
        assert len(r1.routes) == 1
        assert len(r2.routes) == 1
        assert r1.routes[0].path == "/api/stream/prices"
