"""Service-layer exceptions. The route layer maps them to HTTP status codes."""


class TradeError(Exception):
    """Business-rule failure. str(e) is the human-readable `detail` (HTTP 400)."""


class NotFoundError(Exception):
    """Missing resource. str(e) is the `detail` (HTTP 404)."""
