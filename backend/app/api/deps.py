"""FastAPI dependencies."""

from fastapi import Request

from app.services import AppState


def get_state(request: Request) -> AppState:
    """The AppState built in the lifespan hook."""
    return request.app.state.services
