"""SQLite persistence for FinAlly.

Synchronous stdlib sqlite3, one connection per call. Single-user: user_id is always "default".
Timestamps are ISO-8601 UTC with a "Z" suffix; ids are UUID4 strings.
"""

import json
import os
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

USER_ID = "default"
DEFAULT_CASH = 10000.0
DEFAULT_WATCHLIST = ["AAPL", "GOOGL", "MSFT", "AMZN", "TSLA", "NVDA", "META", "JPM", "V", "NFLX"]
ZERO_QUANTITY = 1e-6  # remaining quantity within this of zero deletes the position

_SCHEMA_PATH = Path(__file__).with_name("schema.sql")
# app/db/__init__.py -> parents: db, app, backend, <repo root>
_DEFAULT_DB_PATH = Path(__file__).resolve().parents[3] / "db" / "finally.db"

_db_path: str | None = None  # set by init_db()


def get_db_path() -> str:
    """DB_PATH env var if set and non-empty, else <repo root>/db/finally.db."""
    return os.environ.get("DB_PATH") or str(_DEFAULT_DB_PATH)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _new_id() -> str:
    return str(uuid.uuid4())


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    """Open a connection; commit on success, roll back on error, always close."""
    conn = sqlite3.connect(_db_path or get_db_path())
    conn.row_factory = sqlite3.Row
    try:
        with conn:  # transaction: commit or rollback
            yield conn
    finally:
        conn.close()


def init_db(db_path: str | None = None) -> None:
    """Create the schema and seed default data if missing. Safe to call repeatedly."""
    global _db_path
    _db_path = db_path or get_db_path()
    Path(_db_path).parent.mkdir(parents=True, exist_ok=True)

    with _connect() as conn:
        conn.executescript(_SCHEMA_PATH.read_text())
        has_profile = conn.execute(
            "SELECT 1 FROM users_profile WHERE id = ?", (USER_ID,)
        ).fetchone()
        if has_profile:
            return
        now = _now()
        conn.execute(
            "INSERT INTO users_profile (id, cash_balance, created_at) VALUES (?, ?, ?)",
            (USER_ID, DEFAULT_CASH, now),
        )
        conn.executemany(
            "INSERT OR IGNORE INTO watchlist (id, user_id, ticker, added_at) VALUES (?, ?, ?, ?)",
            [(_new_id(), USER_ID, ticker, now) for ticker in DEFAULT_WATCHLIST],
        )


# --- Cash ---------------------------------------------------------------------


def get_cash_balance() -> float:
    with _connect() as conn:
        row = conn.execute(
            "SELECT cash_balance FROM users_profile WHERE id = ?", (USER_ID,)
        ).fetchone()
    return row["cash_balance"]


def _set_cash(conn: sqlite3.Connection, value: float) -> None:
    conn.execute("UPDATE users_profile SET cash_balance = ? WHERE id = ?", (value, USER_ID))


def set_cash_balance(value: float) -> None:
    with _connect() as conn:
        _set_cash(conn, value)


# --- Watchlist ----------------------------------------------------------------


def get_watchlist() -> list[str]:
    """Watched tickers in the order they were added."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT ticker FROM watchlist WHERE user_id = ? ORDER BY rowid", (USER_ID,)
        ).fetchall()
    return [r["ticker"] for r in rows]


def add_watchlist_ticker(ticker: str) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO watchlist (id, user_id, ticker, added_at) VALUES (?, ?, ?, ?)",
            (_new_id(), USER_ID, ticker, _now()),
        )


def remove_watchlist_ticker(ticker: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM watchlist WHERE user_id = ? AND ticker = ?", (USER_ID, ticker))


# --- Positions ----------------------------------------------------------------

_POSITION_COLUMNS = "ticker, quantity, avg_cost, updated_at"


def get_positions() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT {_POSITION_COLUMNS} FROM positions WHERE user_id = ? ORDER BY rowid",
            (USER_ID,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_position(ticker: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            f"SELECT {_POSITION_COLUMNS} FROM positions WHERE user_id = ? AND ticker = ?",
            (USER_ID, ticker),
        ).fetchone()
    return dict(row) if row else None


def _upsert_position(conn: sqlite3.Connection, ticker: str, quantity: float, avg_cost: float):
    conn.execute(
        """
        INSERT INTO positions (id, user_id, ticker, quantity, avg_cost, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (user_id, ticker) DO UPDATE SET
            quantity = excluded.quantity,
            avg_cost = excluded.avg_cost,
            updated_at = excluded.updated_at
        """,
        (_new_id(), USER_ID, ticker, quantity, avg_cost, _now()),
    )


def _delete_position(conn: sqlite3.Connection, ticker: str) -> None:
    conn.execute("DELETE FROM positions WHERE user_id = ? AND ticker = ?", (USER_ID, ticker))


def _write_position(conn: sqlite3.Connection, ticker: str, quantity: float, avg_cost: float):
    """Upsert the position, or delete it if the quantity is (effectively) zero."""
    if abs(quantity) < ZERO_QUANTITY:
        _delete_position(conn, ticker)
    else:
        _upsert_position(conn, ticker, quantity, avg_cost)


def upsert_position(ticker: str, quantity: float, avg_cost: float) -> None:
    with _connect() as conn:
        _upsert_position(conn, ticker, quantity, avg_cost)


def delete_position(ticker: str) -> None:
    with _connect() as conn:
        _delete_position(conn, ticker)


# --- Trades -------------------------------------------------------------------


def _insert_trade(conn: sqlite3.Connection, ticker, side, quantity, price) -> dict:
    trade = {
        "ticker": ticker,
        "side": side,
        "quantity": quantity,
        "price": price,
        "executed_at": _now(),
    }
    conn.execute(
        "INSERT INTO trades (id, user_id, ticker, side, quantity, price, executed_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (_new_id(), USER_ID, ticker, side, quantity, price, trade["executed_at"]),
    )
    return trade


def insert_trade(ticker: str, side: str, quantity: float, price: float) -> dict:
    with _connect() as conn:
        return _insert_trade(conn, ticker, side, quantity, price)


def apply_trade(
    ticker: str,
    side: str,
    quantity: float,
    price: float,
    new_cash: float,
    new_quantity: float,
    new_avg_cost: float,
) -> dict:
    """In one transaction: log the trade, set cash, upsert/delete the position."""
    with _connect() as conn:
        trade = _insert_trade(conn, ticker, side, quantity, price)
        _set_cash(conn, new_cash)
        _write_position(conn, ticker, new_quantity, new_avg_cost)
    return trade


# --- Portfolio snapshots --------------------------------------------------------


def insert_snapshot(total_value: float) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO portfolio_snapshots (id, user_id, total_value, recorded_at)"
            " VALUES (?, ?, ?, ?)",
            (_new_id(), USER_ID, total_value, _now()),
        )


def get_snapshots(limit: int = 500) -> list[dict]:
    """The most recent `limit` snapshots, oldest first."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT total_value, recorded_at FROM portfolio_snapshots WHERE user_id = ?"
            " ORDER BY rowid DESC LIMIT ?",
            (USER_ID, limit),
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


# --- Chat -----------------------------------------------------------------------


def insert_chat_message(role: str, content: str, actions: dict | None) -> dict:
    message = {"role": role, "content": content, "actions": actions, "created_at": _now()}
    with _connect() as conn:
        conn.execute(
            "INSERT INTO chat_messages (id, user_id, role, content, actions, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                _new_id(),
                USER_ID,
                role,
                content,
                json.dumps(actions) if actions is not None else None,
                message["created_at"],
            ),
        )
    return message


def get_chat_messages(limit: int) -> list[dict]:
    """The most recent `limit` messages, oldest first, with `actions` parsed from JSON."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT role, content, actions, created_at FROM chat_messages WHERE user_id = ?"
            " ORDER BY rowid DESC LIMIT ?",
            (USER_ID, limit),
        ).fetchall()
    return [
        {**dict(r), "actions": json.loads(r["actions"]) if r["actions"] else None}
        for r in reversed(rows)
    ]
