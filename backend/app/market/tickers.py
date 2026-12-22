"""Ticker symbol normalization shared by every entry point."""

from __future__ import annotations

import re

_TICKER_RE = re.compile(r"[A-Z][A-Z0-9.\-]{0,9}")


def normalize_ticker(raw: str) -> str:
    """Return the canonical form ('  aapl ' -> 'AAPL'). Raises ValueError if invalid."""
    ticker = raw.strip().upper()
    if not _TICKER_RE.fullmatch(ticker):
        raise ValueError(f"Invalid ticker symbol: {raw!r}")
    return ticker
