"""SQLite connection management with lazy schema creation and seeding."""

from __future__ import annotations

import os
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from app.market import DEFAULT_TICKERS

DEFAULT_USER = "default"
DEFAULT_CASH = 10_000.0

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
PROJECT_ROOT = Path(__file__).resolve().parents[3]  # backend/app/db/database.py -> repo root


def default_db_path() -> Path:
    """FINALLY_DB_PATH if set (the Docker image sets /app/db/finally.db), else <repo>/db/finally.db."""
    override = os.environ.get("FINALLY_DB_PATH", "").strip()
    return Path(override) if override else PROJECT_ROOT / "db" / "finally.db"


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def new_id() -> str:
    return str(uuid.uuid4())


class Database:
    """Opens a short-lived connection per unit of work.

    The schema is created and seeded lazily on first use, so a fresh volume
    starts with a working database and no separate migration step.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_db_path()
        self._initialized = False
        self._init_lock = threading.Lock()

    def init(self) -> None:
        """Create tables and seed default data if missing. Idempotent."""
        if self._initialized:
            return
        with self._init_lock:
            if self._initialized:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = self._connect()
            try:
                conn.executescript(SCHEMA_PATH.read_text())
                conn.execute("BEGIN IMMEDIATE")
                _seed(conn)
                conn.execute("COMMIT")
            finally:
                conn.close()
            self._initialized = True

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Read-write unit of work. BEGIN IMMEDIATE takes the write lock up front,
        so check-then-update logic (e.g. "enough cash?") can't interleave."""
        self.init()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """Read-only unit of work (one consistent snapshot)."""
        self.init()
        conn = self._connect()
        try:
            conn.execute("BEGIN")
            yield conn
            conn.execute("COMMIT")
        finally:
            conn.close()

    def ping(self) -> bool:
        try:
            with self.read() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False

    def _connect(self) -> sqlite3.Connection:
        # isolation_level=None: we issue BEGIN/COMMIT ourselves.
        conn = sqlite3.connect(self.path, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn


def _seed(conn: sqlite3.Connection) -> None:
    """Seed the default user, and their watchlist only when the user is first created
    (so a user who empties their watchlist doesn't get the defaults back on restart)."""
    exists = conn.execute(
        "SELECT 1 FROM users_profile WHERE id = ?", (DEFAULT_USER,)
    ).fetchone()
    if exists:
        return
    ts = now_iso()
    conn.execute(
        "INSERT INTO users_profile (id, cash_balance, created_at) VALUES (?, ?, ?)",
        (DEFAULT_USER, DEFAULT_CASH, ts),
    )
    conn.executemany(
        "INSERT OR IGNORE INTO watchlist (id, user_id, ticker, added_at) VALUES (?, ?, ?, ?)",
        [(new_id(), DEFAULT_USER, t, ts) for t in DEFAULT_TICKERS],
    )
