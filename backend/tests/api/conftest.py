"""Fixtures: an app on a throwaway database with frozen simulator prices."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.db import Database
from app.main import create_app
from app.market import PriceCache
from app.market.simulator import SimulatorDataSource


class FrozenSimulator(SimulatorDataSource):
    """Simulator that prices tickers at their seed values and never moves them,
    so tests can assert exact amounts (AAPL = 190, MSFT = 420)."""

    async def _run_loop(self) -> None:
        await asyncio.Event().wait()


@pytest.fixture
def db(tmp_path) -> Database:
    return Database(tmp_path / "db" / "finally.db")


@pytest.fixture
def cache() -> PriceCache:
    return PriceCache()


@pytest.fixture
def source(cache) -> SimulatorDataSource:
    return FrozenSimulator(cache)


@pytest.fixture
def client(db, cache, source, tmp_path):
    app = create_app(
        db=db, price_cache=cache, market_source=source, static_dir=tmp_path / "no-static"
    )
    with TestClient(app) as c:  # runs the lifespan: init db, start source
        yield c
