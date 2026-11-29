"""Business logic shared by REST routes and the LLM chat flow (TEAM.md Contract 2)."""

from .errors import NotFoundError, TradeError
from .portfolio import (
    compute_total_value,
    get_history,
    get_portfolio,
    record_snapshot,
    run_snapshot_loop,
)
from .state import AppState, compute_tracked_tickers
from .trading import execute_trade
from .watchlist import MAX_WATCHLIST, add_to_watchlist, get_watchlist, remove_from_watchlist

__all__ = [
    "MAX_WATCHLIST",
    "AppState",
    "NotFoundError",
    "TradeError",
    "add_to_watchlist",
    "compute_total_value",
    "compute_tracked_tickers",
    "execute_trade",
    "get_history",
    "get_portfolio",
    "get_watchlist",
    "record_snapshot",
    "remove_from_watchlist",
    "run_snapshot_loop",
]
