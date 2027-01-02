"""Tests for application wiring."""

import asyncio

from starlette.routing import Mount

import app.main as main


def _paths(app) -> list[str]:
    return [route.path for route in app.routes]


async def test_lifespan_starts_and_stops_market_data(monkeypatch):
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    app = main.create_app()
    cache, source = app.state.price_cache, app.state.market_source
    assert len(cache) == 0

    async with app.router.lifespan_context(app):
        assert set(cache.get_all()) == set(main.load_tracked_tickers())
        assert source.get_tickers() == main.load_tracked_tickers()

    version = cache.version
    await asyncio.sleep(0.6)  # Longer than one simulator tick
    assert cache.version == version


def test_static_mount_comes_after_api_routes(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "STATIC_DIR", tmp_path)
    app = main.create_app()
    assert isinstance(app.routes[-1], Mount)
    assert "/api/stream/prices" in _paths(app)[:-1]


def test_app_works_without_a_frontend_build(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "STATIC_DIR", tmp_path / "missing")
    app = main.create_app()
    assert not any(isinstance(route, Mount) for route in app.routes)
    assert "/api/stream/prices" in _paths(app)
