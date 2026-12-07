"""API test fixtures: the real app (with lifespan) wired to a fake market source and temp DB."""

import pytest
from fastapi.testclient import TestClient

import app.main as main
from tests.services.conftest import FakeSource


@pytest.fixture
def static_dir(tmp_path, monkeypatch):
    d = tmp_path / "static"
    (d / "_next").mkdir(parents=True)
    (d / "index.html").write_text("<html>home</html>")
    (d / "_next" / "app.js").write_text("console.log(1)")
    monkeypatch.setattr(main, "STATIC_DIR", d)
    return d


@pytest.fixture
def client(tmp_path, monkeypatch, static_dir):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "api.db"))
    monkeypatch.setenv("LLM_MOCK", "true")
    sources = []

    def fake_factory(cache):
        sources.append(FakeSource(cache))
        return sources[0]

    monkeypatch.setattr(main, "create_market_data_source", fake_factory)
    with TestClient(main.app) as c:
        c.source = sources[0]
        yield c
