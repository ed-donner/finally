"""Synchronous SQLite repository shared by the whole backend (TEAM.md Contract 1)."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .schema import DEFAULT_CASH, DEFAULT_TICKERS, DEFAULT_USER_ID, SCHEMA_SQL


def _fmt(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def now_iso() -> str:
    """Current UTC time as ISO 8601 with milliseconds and 'Z' suffix."""
    return _fmt(datetime.now(UTC))


class Database:
    """One shared sqlite3 connection guarded by a re-entrant lock.

    Every query method accepts an optional ``conn``. Pass the connection yielded by
    :meth:`transaction` to compose several calls into a single atomic transaction.
    Without ``conn`` each call runs on its own (autocommit).
    """

    def __init__(self, path: str) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        # isolation_level=None -> autocommit; transactions are explicit BEGIN/COMMIT.
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._tx_depth = 0

    # ------------------------------------------------------------------ lifecycle

    def init(self) -> None:
        """Create tables if missing and seed default data if users_profile is empty."""
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            with self.transaction() as conn:
                row = conn.execute("SELECT COUNT(*) FROM users_profile").fetchone()
                if row[0] == 0:
                    self._seed(conn)

    def _seed(self, conn: sqlite3.Connection) -> None:
        base = datetime.now(UTC)
        conn.execute(
            "INSERT INTO users_profile (id, cash_balance, created_at) VALUES (?, ?, ?)",
            (DEFAULT_USER_ID, DEFAULT_CASH, _fmt(base)),
        )
        # Strictly increasing added_at (ending just before "now") preserves the default
        # ticker order and keeps later user additions after the seeded ones.
        n = len(DEFAULT_TICKERS)
        conn.executemany(
            "INSERT OR IGNORE INTO watchlist (user_id, ticker, added_at) VALUES (?, ?, ?)",
            [
                (DEFAULT_USER_ID, t, _fmt(base - timedelta(milliseconds=n - i)))
                for i, t in enumerate(DEFAULT_TICKERS)
            ],
        )
        conn.execute(
            "INSERT INTO portfolio_snapshots (id, user_id, total_value, recorded_at) "
            "VALUES (?, ?, ?, ?)",
            (str(uuid.uuid4()), DEFAULT_USER_ID, DEFAULT_CASH, _fmt(base)),
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """BEGIN ... COMMIT, or ROLLBACK on exception. Nested calls join the outer transaction."""
        with self._lock:
            if self._tx_depth > 0:
                self._tx_depth += 1
                try:
                    yield self._conn
                finally:
                    self._tx_depth -= 1
                return
            self._conn.execute("BEGIN IMMEDIATE")
            self._tx_depth = 1
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
            finally:
                self._tx_depth = 0

    @contextmanager
    def _use(self, conn: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
        if conn is not None:
            yield conn
            return
        with self._lock:
            yield self._conn

    # ------------------------------------------------------------------ profile

    def get_cash(self, user_id: str = DEFAULT_USER_ID, conn=None) -> float:
        with self._use(conn) as c:
            row = c.execute(
                "SELECT cash_balance FROM users_profile WHERE id = ?", (user_id,)
            ).fetchone()
        return float(row[0]) if row else 0.0

    def set_cash(self, amount: float, user_id: str = DEFAULT_USER_ID, conn=None) -> None:
        with self._use(conn) as c:
            c.execute(
                "INSERT INTO users_profile (id, cash_balance, created_at) VALUES (?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET cash_balance = excluded.cash_balance",
                (user_id, float(amount), now_iso()),
            )

    # ------------------------------------------------------------------ watchlist

    def get_watchlist(self, user_id: str = DEFAULT_USER_ID, conn=None) -> list[dict]:
        with self._use(conn) as c:
            rows = c.execute(
                "SELECT ticker, added_at FROM watchlist WHERE user_id = ? "
                "ORDER BY added_at, rowid",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_watchlist(self, ticker: str, user_id: str = DEFAULT_USER_ID, conn=None) -> bool:
        with self._use(conn) as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO watchlist (user_id, ticker, added_at) VALUES (?, ?, ?)",
                (user_id, ticker, now_iso()),
            )
        return cur.rowcount == 1

    def remove_watchlist(self, ticker: str, user_id: str = DEFAULT_USER_ID, conn=None) -> bool:
        with self._use(conn) as c:
            cur = c.execute(
                "DELETE FROM watchlist WHERE user_id = ? AND ticker = ?", (user_id, ticker)
            )
        return cur.rowcount > 0

    def watchlist_count(self, user_id: str = DEFAULT_USER_ID, conn=None) -> int:
        with self._use(conn) as c:
            row = c.execute(
                "SELECT COUNT(*) FROM watchlist WHERE user_id = ?", (user_id,)
            ).fetchone()
        return int(row[0])

    # ------------------------------------------------------------------ positions

    def get_positions(self, user_id: str = DEFAULT_USER_ID, conn=None) -> list[dict]:
        with self._use(conn) as c:
            rows = c.execute(
                "SELECT ticker, quantity, avg_cost, updated_at FROM positions "
                "WHERE user_id = ? ORDER BY ticker",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_position(self, ticker: str, user_id: str = DEFAULT_USER_ID, conn=None) -> dict | None:
        with self._use(conn) as c:
            row = c.execute(
                "SELECT ticker, quantity, avg_cost, updated_at FROM positions "
                "WHERE user_id = ? AND ticker = ?",
                (user_id, ticker),
            ).fetchone()
        return dict(row) if row else None

    def upsert_position(
        self,
        ticker: str,
        quantity: float,
        avg_cost: float,
        user_id: str = DEFAULT_USER_ID,
        conn=None,
    ) -> None:
        with self._use(conn) as c:
            c.execute(
                "INSERT INTO positions (user_id, ticker, quantity, avg_cost, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id, ticker) DO UPDATE SET "
                "quantity = excluded.quantity, avg_cost = excluded.avg_cost, "
                "updated_at = excluded.updated_at",
                (user_id, ticker, float(quantity), float(avg_cost), now_iso()),
            )

    def delete_position(self, ticker: str, user_id: str = DEFAULT_USER_ID, conn=None) -> None:
        with self._use(conn) as c:
            c.execute("DELETE FROM positions WHERE user_id = ? AND ticker = ?", (user_id, ticker))

    # ------------------------------------------------------------------ trades

    def insert_trade(
        self,
        ticker: str,
        side: str,
        quantity: float,
        price: float,
        user_id: str = DEFAULT_USER_ID,
        conn=None,
    ) -> dict:
        trade = {
            "id": str(uuid.uuid4()),
            "ticker": ticker,
            "side": side,
            "quantity": float(quantity),
            "price": float(price),
            "executed_at": now_iso(),
        }
        with self._use(conn) as c:
            c.execute(
                "INSERT INTO trades (id, user_id, ticker, side, quantity, price, executed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    trade["id"],
                    user_id,
                    ticker,
                    side,
                    trade["quantity"],
                    trade["price"],
                    trade["executed_at"],
                ),
            )
        return trade

    # ------------------------------------------------------------------ snapshots

    def insert_snapshot(self, total_value: float, user_id: str = DEFAULT_USER_ID, conn=None) -> None:
        with self._use(conn) as c:
            c.execute(
                "INSERT INTO portfolio_snapshots (id, user_id, total_value, recorded_at) "
                "VALUES (?, ?, ?, ?)",
                (str(uuid.uuid4()), user_id, float(total_value), now_iso()),
            )

    def get_snapshots(
        self, limit: int = 500, user_id: str = DEFAULT_USER_ID, conn=None
    ) -> list[dict]:
        with self._use(conn) as c:
            rows = c.execute(
                "SELECT total_value, recorded_at FROM ("
                "  SELECT total_value, recorded_at, rowid AS rid FROM portfolio_snapshots "
                "  WHERE user_id = ? ORDER BY recorded_at DESC, rowid DESC LIMIT ?"
                ") ORDER BY recorded_at, rid",
                (user_id, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ chat

    def insert_chat_message(
        self,
        role: str,
        content: str,
        actions: list | None,
        user_id: str = DEFAULT_USER_ID,
        conn=None,
    ) -> dict:
        msg = {
            "id": str(uuid.uuid4()),
            "role": role,
            "content": content,
            "actions": actions,
            "created_at": now_iso(),
        }
        with self._use(conn) as c:
            c.execute(
                "INSERT INTO chat_messages (id, user_id, role, content, actions, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    msg["id"],
                    user_id,
                    role,
                    content,
                    None if actions is None else json.dumps(actions),
                    msg["created_at"],
                ),
            )
        return msg

    def get_chat_messages(
        self, limit: int, user_id: str = DEFAULT_USER_ID, conn=None
    ) -> list[dict]:
        with self._use(conn) as c:
            rows = c.execute(
                "SELECT id, role, content, actions, created_at FROM ("
                "  SELECT *, rowid AS rid FROM chat_messages WHERE user_id = ? "
                "  ORDER BY created_at DESC, rowid DESC LIMIT ?"
                ") ORDER BY created_at, rid",
                (user_id, int(limit)),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["actions"] = None if d["actions"] is None else json.loads(d["actions"])
            out.append(d)
        return out
