"""SQL queries. Every function takes an open connection from Database.read/transaction."""

from __future__ import annotations

import sqlite3

from .database import DEFAULT_USER, new_id, now_iso

# --- Cash ---


def get_cash(conn: sqlite3.Connection, user_id: str = DEFAULT_USER) -> float:
    row = conn.execute("SELECT cash_balance FROM users_profile WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise LookupError(f"Unknown user {user_id!r}")
    return float(row["cash_balance"])


def set_cash(conn: sqlite3.Connection, cash: float, user_id: str = DEFAULT_USER) -> None:
    conn.execute("UPDATE users_profile SET cash_balance = ? WHERE id = ?", (cash, user_id))


# --- Watchlist ---


def list_watchlist(conn: sqlite3.Connection, user_id: str = DEFAULT_USER) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT ticker, added_at FROM watchlist WHERE user_id = ? ORDER BY added_at, rowid",
        (user_id,),
    ).fetchall()


def add_watchlist(conn: sqlite3.Connection, ticker: str, user_id: str = DEFAULT_USER) -> bool:
    """Returns True if added, False if it was already there."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO watchlist (id, user_id, ticker, added_at) VALUES (?, ?, ?, ?)",
        (new_id(), user_id, ticker, now_iso()),
    )
    return cur.rowcount == 1


def remove_watchlist(conn: sqlite3.Connection, ticker: str, user_id: str = DEFAULT_USER) -> bool:
    cur = conn.execute("DELETE FROM watchlist WHERE user_id = ? AND ticker = ?", (user_id, ticker))
    return cur.rowcount == 1


def in_watchlist(conn: sqlite3.Connection, ticker: str, user_id: str = DEFAULT_USER) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM watchlist WHERE user_id = ? AND ticker = ?", (user_id, ticker)
        ).fetchone()
        is not None
    )


# --- Positions ---


def list_positions(conn: sqlite3.Connection, user_id: str = DEFAULT_USER) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT ticker, quantity, avg_cost, updated_at FROM positions "
        "WHERE user_id = ? ORDER BY ticker",
        (user_id,),
    ).fetchall()


def get_position(
    conn: sqlite3.Connection, ticker: str, user_id: str = DEFAULT_USER
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT ticker, quantity, avg_cost, updated_at FROM positions "
        "WHERE user_id = ? AND ticker = ?",
        (user_id, ticker),
    ).fetchone()


def upsert_position(
    conn: sqlite3.Connection,
    ticker: str,
    quantity: float,
    avg_cost: float,
    user_id: str = DEFAULT_USER,
) -> None:
    conn.execute(
        "INSERT INTO positions (id, user_id, ticker, quantity, avg_cost, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (user_id, ticker) DO UPDATE SET "
        "quantity = excluded.quantity, avg_cost = excluded.avg_cost, "
        "updated_at = excluded.updated_at",
        (new_id(), user_id, ticker, quantity, avg_cost, now_iso()),
    )


def delete_position(conn: sqlite3.Connection, ticker: str, user_id: str = DEFAULT_USER) -> None:
    conn.execute("DELETE FROM positions WHERE user_id = ? AND ticker = ?", (user_id, ticker))


# --- Trades ---


def insert_trade(
    conn: sqlite3.Connection,
    ticker: str,
    side: str,
    quantity: float,
    price: float,
    user_id: str = DEFAULT_USER,
) -> tuple[str, str]:
    """Append to the trade log. Returns (trade_id, executed_at)."""
    trade_id, ts = new_id(), now_iso()
    conn.execute(
        "INSERT INTO trades (id, user_id, ticker, side, quantity, price, executed_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (trade_id, user_id, ticker, side, quantity, price, ts),
    )
    return trade_id, ts


def list_trades(
    conn: sqlite3.Connection, limit: int = 50, user_id: str = DEFAULT_USER
) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, ticker, side, quantity, price, executed_at FROM trades "
        "WHERE user_id = ? ORDER BY executed_at DESC, rowid DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()


# --- Portfolio snapshots ---


def insert_snapshot(
    conn: sqlite3.Connection, total_value: float, user_id: str = DEFAULT_USER
) -> str:
    ts = now_iso()
    conn.execute(
        "INSERT INTO portfolio_snapshots (id, user_id, total_value, recorded_at) "
        "VALUES (?, ?, ?, ?)",
        (new_id(), user_id, total_value, ts),
    )
    return ts


def list_snapshots(
    conn: sqlite3.Connection, limit: int | None = None, user_id: str = DEFAULT_USER
) -> list[sqlite3.Row]:
    """Oldest first. With `limit`, the most recent `limit` snapshots (still oldest first)."""
    if limit is None:
        return conn.execute(
            "SELECT total_value, recorded_at FROM portfolio_snapshots "
            "WHERE user_id = ? ORDER BY recorded_at, rowid",
            (user_id,),
        ).fetchall()
    rows = conn.execute(
        "SELECT total_value, recorded_at FROM portfolio_snapshots "
        "WHERE user_id = ? ORDER BY recorded_at DESC, rowid DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    return rows[::-1]


# --- Market data coordination ---


def tracked_tickers(conn: sqlite3.Connection, user_id: str = DEFAULT_USER) -> list[str]:
    """Watchlist ∪ open positions: every ticker the market data source must price."""
    tickers = [r["ticker"] for r in list_watchlist(conn, user_id)]
    for row in list_positions(conn, user_id):
        if row["ticker"] not in tickers:
            tickers.append(row["ticker"])
    return tickers


# --- Chat ---


def insert_chat_message(
    conn: sqlite3.Connection,
    role: str,
    content: str,
    actions: str | None = None,
    user_id: str = DEFAULT_USER,
) -> tuple[str, str]:
    """Store one chat turn. `actions` is a JSON string (null for user messages).
    Returns (message_id, created_at)."""
    message_id, ts = new_id(), now_iso()
    conn.execute(
        "INSERT INTO chat_messages (id, user_id, role, content, actions, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (message_id, user_id, role, content, actions, ts),
    )
    return message_id, ts


def list_chat_messages(
    conn: sqlite3.Connection, limit: int = 50, user_id: str = DEFAULT_USER
) -> list[sqlite3.Row]:
    """The most recent `limit` messages, oldest first."""
    rows = conn.execute(
        "SELECT id, role, content, actions, created_at FROM chat_messages "
        "WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    return rows[::-1]
