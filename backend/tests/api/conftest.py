import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.market import PriceCache

from ..services.fakes import FakeSource


@pytest.fixture
def cache():
    return PriceCache()


@pytest.fixture
def app(tmp_path, cache):
    return create_app(
        db_path=str(tmp_path / "api.db"),
        cache=cache,
        source_factory=lambda c: FakeSource(c),
        static_dir=str(tmp_path / "no-static"),
    )


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c
