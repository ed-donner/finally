"""Application configuration (PLAN §5).

`load_dotenv()` reads the project-root `.env` once at import (missing file is harmless;
real environment variables take precedence). All helpers read the environment at call
time so tests can monkeypatch variables.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent

load_dotenv(PROJECT_ROOT / ".env", override=False)


def db_path() -> str:
    """SQLite file location. Default: <project root>/db/finally.db."""
    return os.environ.get("DB_PATH", "").strip() or str(PROJECT_ROOT / "db" / "finally.db")


def static_dir() -> Path:
    """Directory of the exported Next.js frontend. Default: <backend>/static."""
    value = os.environ.get("STATIC_DIR", "").strip()
    return Path(value) if value else BACKEND_DIR / "static"


def llm_mock() -> bool:
    """True when LLM_MOCK=true (case-insensitive)."""
    return os.environ.get("LLM_MOCK", "").strip().lower() == "true"


def openrouter_api_key() -> str | None:
    """OpenRouter API key, or None if unset/empty."""
    return os.environ.get("OPENROUTER_API_KEY", "").strip() or None


def massive_api_key() -> str | None:
    """Massive API key, or None if unset/empty."""
    return os.environ.get("MASSIVE_API_KEY", "").strip() or None


SNAPSHOT_INTERVAL_SECONDS = 30.0
