"""Business-rule errors, mapped to HTTP 400 {"detail": ...} by the API."""


class ServiceError(Exception):
    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class TradeError(ServiceError):
    """A trade violates the trade rules (PLAN §8)."""


class WatchlistError(ServiceError):
    """A watchlist change is invalid, e.g. "Unknown ticker: APPL"."""
