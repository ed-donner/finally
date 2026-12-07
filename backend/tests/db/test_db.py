"""Tests for app.db — schema, seed data and data-access functions."""

import sqlite3
from pathlib import Path

import pytest

from app import db

DEFAULT_TICKERS = ["AAPL", "GOOGL", "MSFT", "AMZN", "TSLA", "NVDA", "META", "JPM", "V", "NFLX"]


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    """Point app.db at a fresh temp database for every test."""
    path = tmp_path / "sub" / "finally.db"
    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db(str(path))
    return path


def _tables(path):
    with sqlite3.connect(path) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


class TestInit:
    def test_creates_parent_dir_and_all_tables(self, temp_db):
        assert temp_db.exists()
        assert {
            "users_profile",
            "watchlist",
            "positions",
            "trades",
            "portfolio_snapshots",
            "chat_messages",
        } <= _tables(temp_db)

    def test_seeds_default_data(self):
        assert db.get_cash_balance() == 10000.0
        assert db.get_watchlist() == DEFAULT_TICKERS

    def test_idempotent_does_not_reseed(self, temp_db):
        db.remove_watchlist_ticker("AAPL")
        db.set_cash_balance(5.0)
        db.init_db(str(temp_db))
        assert db.get_cash_balance() == 5.0
        assert "AAPL" not in db.get_watchlist()

    def test_user_id_defaults(self, temp_db):
        db.insert_snapshot(1.0)
        with sqlite3.connect(temp_db) as conn:
            assert conn.execute("SELECT user_id FROM portfolio_snapshots").fetchone()[0] == "default"
            assert conn.execute("SELECT id FROM users_profile").fetchone()[0] == "default"


class TestDbPath:
    def test_env_var(self, monkeypatch):
        monkeypatch.setenv("DB_PATH", "/some/where.db")
        assert db.get_db_path() == "/some/where.db"

    def test_default_is_repo_root_db(self, monkeypatch):
        monkeypatch.delenv("DB_PATH", raising=False)
        repo_root = Path(__file__).resolve().parents[3]
        assert Path(db.get_db_path()) == repo_root / "db" / "finally.db"

    def test_empty_env_uses_default(self, monkeypatch):
        monkeypatch.setenv("DB_PATH", "")
        assert db.get_db_path().endswith("finally.db")


class TestWatchlist:
    def test_add_appends_in_order(self):
        db.add_watchlist_ticker("PYPL")
        assert db.get_watchlist()[-1] == "PYPL"

    def test_add_is_idempotent(self):
        db.add_watchlist_ticker("AAPL")
        assert db.get_watchlist().count("AAPL") == 1

    def test_remove_is_idempotent(self):
        db.remove_watchlist_ticker("AAPL")
        db.remove_watchlist_ticker("AAPL")
        assert "AAPL" not in db.get_watchlist()


class TestPositions:
    def test_empty(self):
        assert db.get_positions() == []
        assert db.get_position("AAPL") is None

    def test_upsert_insert_then_update(self):
        db.upsert_position("AAPL", 10, 190.0)
        db.upsert_position("AAPL", 15, 191.0)
        pos = db.get_position("AAPL")
        assert pos["ticker"] == "AAPL"
        assert pos["quantity"] == 15
        assert pos["avg_cost"] == 191.0
        assert pos["updated_at"].endswith("Z")
        assert len(db.get_positions()) == 1

    def test_delete(self):
        db.upsert_position("AAPL", 10, 190.0)
        db.delete_position("AAPL")
        assert db.get_position("AAPL") is None


class TestTrades:
    def test_insert_trade_returns_dict(self):
        trade = db.insert_trade("AAPL", "buy", 2.5, 190.0)
        assert trade["ticker"] == "AAPL"
        assert trade["side"] == "buy"
        assert trade["quantity"] == 2.5
        assert trade["price"] == 190.0
        assert trade["executed_at"].endswith("Z")

    def test_apply_trade_buy(self, temp_db):
        trade = db.apply_trade("AAPL", "buy", 10, 190.0, 8100.0, 10, 190.0)
        assert trade["side"] == "buy"
        assert db.get_cash_balance() == 8100.0
        assert db.get_position("AAPL")["quantity"] == 10
        with sqlite3.connect(temp_db) as conn:
            assert conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 1

    def test_apply_trade_full_sell_deletes_position(self):
        db.apply_trade("AAPL", "buy", 10, 190.0, 8100.0, 10, 190.0)
        db.apply_trade("AAPL", "sell", 10, 200.0, 10100.0, 0, 190.0)
        assert db.get_position("AAPL") is None
        assert db.get_cash_balance() == 10100.0

    def test_apply_trade_is_atomic(self, temp_db, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("fail mid-transaction")

        monkeypatch.setattr(db, "_write_position", boom)
        with pytest.raises(RuntimeError):
            db.apply_trade("AAPL", "buy", 10, 190.0, 8100.0, 10, 190.0)
        assert db.get_cash_balance() == 10000.0
        with sqlite3.connect(temp_db) as conn:
            assert conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 0


class TestSnapshots:
    def test_oldest_first_and_limit(self):
        for v in [1.0, 2.0, 3.0]:
            db.insert_snapshot(v)
        assert [s["total_value"] for s in db.get_snapshots()] == [1.0, 2.0, 3.0]
        recent = db.get_snapshots(limit=2)
        assert [s["total_value"] for s in recent] == [2.0, 3.0]
        assert recent[0]["recorded_at"].endswith("Z")


class TestChat:
    def test_insert_and_get(self):
        db.insert_chat_message("user", "Buy 5 NVDA", None)
        actions = {"trades": [{"ticker": "NVDA", "status": "executed"}], "watchlist_changes": []}
        msg = db.insert_chat_message("assistant", "Done", actions)
        assert msg["role"] == "assistant"
        assert msg["actions"] == actions
        assert msg["created_at"].endswith("Z")

        messages = db.get_chat_messages(50)
        assert [m["role"] for m in messages] == ["user", "assistant"]
        assert messages[0]["actions"] is None
        assert messages[1]["actions"] == actions

    def test_limit_returns_most_recent_oldest_first(self):
        for i in range(5):
            db.insert_chat_message("user", f"m{i}", None)
        assert [m["content"] for m in db.get_chat_messages(2)] == ["m3", "m4"]
