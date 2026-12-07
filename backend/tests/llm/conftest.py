"""Fixtures for LLM tests: fake db + services so no real DB, market or LLM is touched."""

import pytest

from app.llm import chat


class FakeDB:
    def __init__(self):
        self.messages: list[dict] = []

    def get_chat_messages(self, limit):
        return [dict(m) for m in self.messages[-limit:]]

    def insert_chat_message(self, role, content, actions):
        msg = {"role": role, "content": content, "actions": actions,
               "created_at": f"2026-12-07T00:00:{len(self.messages):02d}Z"}
        self.messages.append(msg)
        return msg


class FakePortfolio:
    def __init__(self):
        self.calls: list[tuple] = []
        self.fail: dict[str, str] = {}  # ticker -> error detail

    def execute_trade(self, ticker, side, quantity):
        self.calls.append((ticker, side, quantity))
        if ticker.upper() in self.fail:
            raise chat.TradeError(self.fail[ticker.upper()])
        return {"ticker": ticker.upper(), "side": side, "quantity": round(quantity, 4),
                "price": 190.5, "executed_at": "2026-12-07T00:00:00Z"}

    def get_portfolio(self):
        return {
            "cash_balance": 8095.0, "total_value": 10120.5, "unrealized_pnl": 25.5,
            "positions": [{"ticker": "AAPL", "quantity": 10, "avg_cost": 190.5,
                           "current_price": 193.05, "market_value": 1930.5,
                           "unrealized_pnl": 25.5, "unrealized_pnl_percent": 1.3386}],
        }


class FakeWatchlist:
    def __init__(self):
        self.calls: list[tuple] = []
        self.fail: dict[str, str] = {}

    async def add_to_watchlist(self, ticker):
        self.calls.append(("add", ticker))
        if ticker.upper() in self.fail:
            raise chat.WatchlistError(self.fail[ticker.upper()])
        return ticker.upper()

    async def remove_from_watchlist(self, ticker):
        self.calls.append(("remove", ticker))

    def get_watchlist_with_prices(self):
        return [{"ticker": "AAPL", "price": 193.05, "session_change_percent": 1.6},
                {"ticker": "PYPL", "price": None, "session_change_percent": None}]


@pytest.fixture
def fakes(monkeypatch):
    fdb, fport, fwatch = FakeDB(), FakePortfolio(), FakeWatchlist()
    monkeypatch.setattr(chat, "db", fdb)
    monkeypatch.setattr(chat, "portfolio", fport)
    monkeypatch.setattr(chat, "watchlist", fwatch)
    monkeypatch.delenv("LLM_MOCK", raising=False)
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)

    async def no_real_llm(messages):
        raise AssertionError("real LLM must not be called in unit tests")

    monkeypatch.setattr(chat, "call_llm", no_real_llm)
    return fdb, fport, fwatch
