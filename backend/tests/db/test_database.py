"""Tests for app.db.Database."""

import re
import sqlite3
import threading

import pytest

from app.db import DEFAULT_TICKERS, Database, now_iso

ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


@pytest.fixture
def db(tmp_path):
    d = Database(str(tmp_path / "sub" / "finally.db"))
    d.init()
    yield d
    d.close()


def _columns(db, table):
    return {r["name"]: r for r in db._conn.execute(f"PRAGMA table_info({table})").fetchall()}


class TestSchema:
    def test_creates_parent_dir_and_file(self, tmp_path):
        path = tmp_path / "a" / "b" / "x.db"
        d = Database(str(path))
        d.init()
        assert path.exists()
        d.close()

    def test_tables_exist(self, db):
        names = {
            r[0]
            for r in db._conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {
            "users_profile",
            "watchlist",
            "positions",
            "trades",
            "portfolio_snapshots",
            "chat_messages",
        } <= names

    def test_composite_primary_keys(self, db):
        for table in ("watchlist", "positions"):
            cols = _columns(db, table)
            assert cols["user_id"]["pk"] == 1
            assert cols["ticker"]["pk"] == 2
            assert "id" not in cols

    def test_user_id_defaults(self, db):
        for table in ("watchlist", "positions", "trades", "portfolio_snapshots", "chat_messages"):
            assert _columns(db, table)["user_id"]["dflt_value"] == "'default'"

    def test_wal_mode(self, db):
        assert db._conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"

    def test_now_iso_format(self):
        assert ISO_RE.match(now_iso())


class TestSeed:
    def test_seed_values(self, db):
        assert db.get_cash() == 10000.0
        assert [w["ticker"] for w in db.get_watchlist()] == DEFAULT_TICKERS
        snaps = db.get_snapshots()
        assert len(snaps) == 1 and snaps[0]["total_value"] == 10000.0
        assert ISO_RE.match(snaps[0]["recorded_at"])

    def test_added_at_strictly_increasing(self, db):
        stamps = [w["added_at"] for w in db.get_watchlist()]
        assert stamps == sorted(stamps) and len(set(stamps)) == len(stamps)

    def test_init_idempotent(self, db):
        db.set_cash(5.0)
        db.remove_watchlist("AAPL")
        db.init()
        db.init()
        assert db.get_cash() == 5.0
        assert db.watchlist_count() == 9
        assert len(db.get_snapshots()) == 1

    def test_reopen_existing_file(self, tmp_path):
        path = str(tmp_path / "f.db")
        d1 = Database(path)
        d1.init()
        d1.add_watchlist("PYPL")
        d1.close()
        d2 = Database(path)
        d2.init()
        assert d2.watchlist_count() == 11
        assert len(d2.get_snapshots()) == 1
        d2.close()


class TestProfile:
    def test_set_get_cash(self, db):
        db.set_cash(1234.56)
        assert db.get_cash() == 1234.56

    def test_unknown_user_cash_zero(self, db):
        assert db.get_cash("nobody") == 0.0


class TestWatchlist:
    def test_add_and_order(self, db):
        assert db.add_watchlist("PYPL") is True
        assert db.add_watchlist("AMD") is True
        tickers = [w["ticker"] for w in db.get_watchlist()]
        assert tickers[-2:] == ["PYPL", "AMD"]
        assert ISO_RE.match(db.get_watchlist()[-1]["added_at"])

    def test_add_duplicate_returns_false(self, db):
        assert db.add_watchlist("AAPL") is False
        assert db.watchlist_count() == 10

    def test_remove(self, db):
        assert db.remove_watchlist("AAPL") is True
        assert db.remove_watchlist("AAPL") is False
        assert "AAPL" not in [w["ticker"] for w in db.get_watchlist()]

    def test_entry_shape(self, db):
        assert set(db.get_watchlist()[0]) == {"ticker", "added_at"}

    def test_users_isolated(self, db):
        db.add_watchlist("PYPL", user_id="other")
        assert db.watchlist_count("other") == 1
        assert db.watchlist_count() == 10


class TestPositions:
    def test_upsert_insert_and_update(self, db):
        assert db.get_position("AAPL") is None
        db.upsert_position("AAPL", 10, 190.5)
        p = db.get_position("AAPL")
        assert p["quantity"] == 10.0 and p["avg_cost"] == 190.5
        assert ISO_RE.match(p["updated_at"])
        db.upsert_position("AAPL", 15, 191.0)
        p = db.get_position("AAPL")
        assert p["quantity"] == 15.0 and p["avg_cost"] == 191.0
        assert len(db.get_positions()) == 1

    def test_get_positions_shape(self, db):
        db.upsert_position("NVDA", 1.5, 800)
        db.upsert_position("AAPL", 2, 190)
        positions = db.get_positions()
        assert [p["ticker"] for p in positions] == ["AAPL", "NVDA"]
        assert set(positions[0]) == {"ticker", "quantity", "avg_cost", "updated_at"}

    def test_delete(self, db):
        db.upsert_position("AAPL", 1, 1)
        db.delete_position("AAPL")
        assert db.get_position("AAPL") is None
        db.delete_position("AAPL")  # no error when absent


class TestTrades:
    def test_insert_trade(self, db):
        t = db.insert_trade("AAPL", "buy", 10, 190.5)
        assert set(t) == {"id", "ticker", "side", "quantity", "price", "executed_at"}
        assert t["quantity"] == 10.0 and isinstance(t["quantity"], float)
        assert ISO_RE.match(t["executed_at"])
        row = db._conn.execute("SELECT * FROM trades WHERE id = ?", (t["id"],)).fetchone()
        assert row["user_id"] == "default" and row["side"] == "buy"

    def test_invalid_side_rejected(self, db):
        with pytest.raises(sqlite3.IntegrityError):
            db.insert_trade("AAPL", "hold", 1, 1)


class TestSnapshots:
    def test_order_oldest_first(self, db):
        for v in (1.0, 2.0, 3.0):
            db.insert_snapshot(v)
        values = [s["total_value"] for s in db.get_snapshots()]
        assert values == [10000.0, 1.0, 2.0, 3.0]

    def test_limit_returns_most_recent(self, db):
        for v in range(10):
            db.insert_snapshot(float(v))
        snaps = db.get_snapshots(limit=3)
        assert [s["total_value"] for s in snaps] == [7.0, 8.0, 9.0]
        assert set(snaps[0]) == {"total_value", "recorded_at"}

    def test_default_limit_500(self, db):
        with db.transaction() as conn:
            for v in range(600):
                db.insert_snapshot(float(v), conn=conn)
        snaps = db.get_snapshots()
        assert len(snaps) == 500
        assert snaps[-1]["total_value"] == 599.0


class TestChat:
    def test_round_trip_actions(self, db):
        actions = [
            {"type": "trade", "ticker": "NVDA", "side": "buy", "quantity": 5.0,
             "price": 875.2, "status": "executed", "error": None},
            {"type": "watchlist", "ticker": "PYPL", "action": "add",
             "status": "failed", "error": "x"},
        ]
        db.insert_chat_message("user", "Buy 5 NVDA", None)
        m = db.insert_chat_message("assistant", "Placing an order", actions)
        assert set(m) == {"id", "role", "content", "actions", "created_at"}
        msgs = db.get_chat_messages(50)
        assert [x["role"] for x in msgs] == ["user", "assistant"]
        assert msgs[0]["actions"] is None
        assert msgs[1]["actions"] == actions
        assert msgs[1]["id"] == m["id"]

    def test_empty_actions_list_preserved(self, db):
        db.insert_chat_message("assistant", "hi", [])
        assert db.get_chat_messages(1)[0]["actions"] == []

    def test_limit_last_n_oldest_first(self, db):
        for i in range(30):
            db.insert_chat_message("user", f"m{i}", None)
        msgs = db.get_chat_messages(20)
        assert [m["content"] for m in msgs] == [f"m{i}" for i in range(10, 30)]

    def test_invalid_role_rejected(self, db):
        with pytest.raises(sqlite3.IntegrityError):
            db.insert_chat_message("system", "x", None)


class TestTransactions:
    def test_commit(self, db):
        with db.transaction() as conn:
            db.set_cash(500.0, conn=conn)
            db.upsert_position("AAPL", 1, 100, conn=conn)
            db.insert_trade("AAPL", "buy", 1, 100, conn=conn)
            db.insert_snapshot(600.0, conn=conn)
        assert db.get_cash() == 500.0
        assert db.get_position("AAPL") is not None

    def test_rollback_on_error(self, db):
        with pytest.raises(RuntimeError):
            with db.transaction() as conn:
                db.set_cash(1.0, conn=conn)
                db.upsert_position("AAPL", 1, 100, conn=conn)
                db.insert_trade("AAPL", "buy", 1, 100, conn=conn)
                db.insert_snapshot(1.0, conn=conn)
                raise RuntimeError("boom")
        assert db.get_cash() == 10000.0
        assert db.get_position("AAPL") is None
        assert db._conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 0
        assert len(db.get_snapshots()) == 1
        assert not db._conn.in_transaction

    def test_reads_inside_transaction_see_writes(self, db):
        with db.transaction() as conn:
            db.set_cash(42.0, conn=conn)
            assert db.get_cash(conn=conn) == 42.0
            assert db.get_cash() == 42.0  # same thread, re-entrant lock

    def test_nested_transaction_joins_outer(self, db):
        with pytest.raises(ValueError):
            with db.transaction() as outer:
                db.set_cash(1.0, conn=outer)
                with db.transaction() as inner:
                    assert inner is outer
                    db.add_watchlist("PYPL", conn=inner)
                raise ValueError
        assert db.get_cash() == 10000.0
        assert db.watchlist_count() == 10

    def test_usable_after_rollback(self, db):
        with pytest.raises(RuntimeError):
            with db.transaction():
                raise RuntimeError
        with db.transaction() as conn:
            db.set_cash(7.0, conn=conn)
        assert db.get_cash() == 7.0


class TestThreadSafety:
    def test_concurrent_writes(self, db):
        errors = []

        def worker(n):
            try:
                for i in range(50):
                    db.insert_snapshot(float(n * 1000 + i))
                    db.get_snapshots(limit=5)
            except Exception as e:  # pragma: no cover
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
        assert len(db.get_snapshots(limit=1000)) == 201
