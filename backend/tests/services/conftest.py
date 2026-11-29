import pytest

from app.db import Database
from app.market import PriceCache
from app.services import AppState, compute_tracked_tickers

from .fakes import FakeSource


@pytest.fixture
async def state(tmp_path):
    db = Database(str(tmp_path / "test.db"))
    db.init()
    cache = PriceCache()
    source = FakeSource(cache)
    await source.start(compute_tracked_tickers(db))
    yield AppState(db=db, cache=cache, source=source)
    db.close()
