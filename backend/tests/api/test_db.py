"""Database initialization, seeding and queries."""

from app.db import DEFAULT_CASH, Database, repository
from app.market import DEFAULT_TICKERS


def test_lazy_init_creates_file_and_seeds(tmp_path):
    db = Database(tmp_path / "nested" / "dir" / "finally.db")
    assert not db.path.exists()
    with db.read() as conn:
        assert repository.get_cash(conn) == DEFAULT_CASH
        assert [r["ticker"] for r in repository.list_watchlist(conn)] == DEFAULT_TICKERS
    assert db.path.exists()


def test_init_is_idempotent(db):
    db.init()
    db.init()
    Database(db.path).init()  # a second process/restart on the same file
    with db.read() as conn:
        assert len(repository.list_watchlist(conn)) == 10
        assert conn.execute("SELECT COUNT(*) FROM users_profile").fetchone()[0] == 1


def test_emptied_watchlist_is_not_reseeded_on_restart(db):
    with db.transaction() as conn:
        for t in DEFAULT_TICKERS:
            repository.remove_watchlist(conn, t)
    restarted = Database(db.path)
    with restarted.read() as conn:
        assert repository.list_watchlist(conn) == []


def test_all_tables_exist(db):
    db.init()
    with db.read() as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert names >= {
        "users_profile", "watchlist", "positions", "trades", "portfolio_snapshots", "chat_messages",
    }


def test_tracked_tickers_is_watchlist_union_positions(db):
    with db.transaction() as conn:
        repository.upsert_position(conn, "PYPL", 1, 60.0)
        repository.upsert_position(conn, "AAPL", 1, 190.0)
    with db.read() as conn:
        assert repository.tracked_tickers(conn) == DEFAULT_TICKERS + ["PYPL"]


def test_failed_transaction_rolls_back(db):
    try:
        with db.transaction() as conn:
            repository.set_cash(conn, 1.0)
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    with db.read() as conn:
        assert repository.get_cash(conn) == DEFAULT_CASH


def test_snapshots_limit_returns_most_recent_oldest_first(db):
    with db.transaction() as conn:
        for v in (1.0, 2.0, 3.0):
            repository.insert_snapshot(conn, v)
    with db.read() as conn:
        assert [r["total_value"] for r in repository.list_snapshots(conn, limit=2)] == [2.0, 3.0]
