"""Fixtures for LLM tests: a fake services module and a real temp Database. No network."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.llm import service


class FakeTradeError(Exception):
    pass


class FakeNotFoundError(Exception):
    pass


class FakeServices:
    """Records calls; behaviour configurable per ticker."""

    TradeError = FakeTradeError
    NotFoundError = FakeNotFoundError

    def __init__(self):
        self.calls: list[tuple] = []
        self.prices = {"AAPL": 190.0, "NVDA": 875.2}
        self.watchlist = ["AAPL", "NVDA"]
        self.held: dict[str, float] = {}
        self.cash = 10000.0

    async def add_to_watchlist(self, state, ticker):
        self.calls.append(("add", ticker))
        if ticker == "BAD!":
            raise FakeTradeError(f"Invalid ticker symbol: {ticker}")
        if ticker not in self.watchlist:
            self.watchlist.append(ticker)
            self.prices.setdefault(ticker, 100.0)
        return {"ticker": ticker}

    async def remove_from_watchlist(self, state, ticker):
        self.calls.append(("remove", ticker))
        if ticker not in self.watchlist:
            raise FakeNotFoundError(f"{ticker} is not on the watchlist")
        self.watchlist.remove(ticker)

    async def execute_trade(self, state, ticker, side, quantity):
        self.calls.append(("trade", side, ticker, quantity))
        if ticker == "BOOM":
            raise RuntimeError("kaboom")
        price = self.prices.get(ticker)
        if price is None:
            raise FakeTradeError(f"No price available for {ticker}. Add it to the watchlist first.")
        if side == "sell":
            held = self.held.get(ticker, 0)
            if held < quantity:
                raise FakeTradeError(f"Insufficient shares: hold {held:g}, tried to sell {quantity:g}")
            self.held[ticker] = held - quantity
        else:
            self.held[ticker] = self.held.get(ticker, 0) + quantity
        return {"id": "t1", "ticker": ticker, "side": side, "quantity": round(quantity, 4),
                "price": price, "executed_at": "2026-11-27T14:03:12.511Z"}

    def get_portfolio(self, state):
        return {"cash_balance": self.cash, "positions_value": 0.0, "total_value": self.cash,
                "unrealized_pnl": 0.0, "positions": []}

    def get_watchlist(self, state):
        return [{"ticker": t, "price": self.prices.get(t), "previous_price": None,
                 "session_open": self.prices.get(t), "direction": "flat", "added_at": ""}
                for t in self.watchlist]


@pytest.fixture
def fake_services(monkeypatch):
    fake = FakeServices()
    monkeypatch.setattr(service, "_services", lambda: fake)
    return fake


@pytest.fixture
def db(tmp_path):
    from app.db import Database

    database = Database(str(tmp_path / "test.db"))
    database.init()
    yield database
    database.close()


@pytest.fixture
def state(db):
    return SimpleNamespace(db=db)


@pytest.fixture
def mock_env(monkeypatch):
    monkeypatch.setenv("LLM_MOCK", "true")


@pytest.fixture
def real_env(monkeypatch):
    monkeypatch.setenv("LLM_MOCK", "false")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
