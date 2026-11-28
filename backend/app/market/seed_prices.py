"""Seed prices and per-ticker parameters for the market simulator."""

from __future__ import annotations

import zlib

# The default watchlist (PLAN.md §7), in display order.
DEFAULT_TICKERS: list[str] = [
    "AAPL", "GOOGL", "MSFT", "AMZN", "TSLA", "NVDA", "META", "JPM", "V", "NFLX",
]

# Realistic starting prices for the default watchlist.
SEED_PRICES: dict[str, float] = {
    "AAPL": 190.00,
    "GOOGL": 175.00,
    "MSFT": 420.00,
    "AMZN": 185.00,
    "TSLA": 250.00,
    "NVDA": 800.00,
    "META": 500.00,
    "JPM": 195.00,
    "V": 280.00,
    "NFLX": 600.00,
}

# Per-ticker GBM parameters.
#   sigma: annualized volatility (higher = more movement)
#   mu:    annualized drift (expected return)
TICKER_PARAMS: dict[str, dict[str, float]] = {
    "AAPL": {"sigma": 0.22, "mu": 0.05},
    "GOOGL": {"sigma": 0.25, "mu": 0.05},
    "MSFT": {"sigma": 0.20, "mu": 0.05},
    "AMZN": {"sigma": 0.28, "mu": 0.05},
    "TSLA": {"sigma": 0.50, "mu": 0.03},  # High volatility
    "NVDA": {"sigma": 0.40, "mu": 0.08},  # High volatility, strong drift
    "META": {"sigma": 0.30, "mu": 0.05},
    "JPM": {"sigma": 0.18, "mu": 0.04},  # Low volatility (bank)
    "V": {"sigma": 0.17, "mu": 0.04},  # Low volatility (payments)
    "NFLX": {"sigma": 0.35, "mu": 0.05},
}

# Parameters for tickers not listed above (added dynamically).
DEFAULT_PARAMS: dict[str, float] = {"sigma": 0.25, "mu": 0.05}

# Sector groups for correlated moves.
CORRELATION_GROUPS: dict[str, set[str]] = {
    "tech": {"AAPL", "GOOGL", "MSFT", "AMZN", "META", "NVDA", "NFLX"},
    "finance": {"JPM", "V"},
}

INTRA_TECH_CORR = 0.6  # Tech stocks move together
INTRA_FINANCE_CORR = 0.5  # Finance stocks move together
CROSS_GROUP_CORR = 0.3  # Between sectors / unknown tickers
TSLA_CORR = 0.3  # TSLA does its own thing

# Range for synthesized seed prices of unknown tickers.
_UNKNOWN_MIN, _UNKNOWN_MAX = 50.0, 300.0


def seed_price_for(ticker: str) -> float:
    """Starting price for a ticker.

    Known tickers use SEED_PRICES. Unknown tickers get a deterministic
    pseudo-random price in [$50, $300), derived from a hash of the symbol,
    so "PYPL" always starts at the same price, even across restarts.
    """
    if ticker in SEED_PRICES:
        return SEED_PRICES[ticker]
    span_cents = int((_UNKNOWN_MAX - _UNKNOWN_MIN) * 100)
    return _UNKNOWN_MIN + (zlib.crc32(ticker.encode()) % span_cents) / 100.0
