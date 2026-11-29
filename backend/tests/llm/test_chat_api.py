"""Chat routes: status codes and response shapes (PLAN §8)."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.chat import router
from app.api.deps import get_state


@pytest.fixture
def client(state, fake_services, mock_env):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_state] = lambda: state
    with TestClient(app) as c:
        yield c


def test_post_chat_and_history(client):
    r = client.post("/api/chat", json={"message": "add PYPL and buy 5 PYPL"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"message", "actions"}
    assert body["message"] == "Mock response: processing 2 action(s)."
    assert [a["status"] for a in body["actions"]] == ["executed", "executed"]

    r = client.get("/api/chat/history")
    assert r.status_code == 200
    msgs = r.json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert set(msgs[0]) == {"id", "role", "content", "actions", "created_at"}
    assert msgs[0]["actions"] is None
    assert msgs[1]["actions"] == body["actions"]


def test_history_limit_50_oldest_first(client, state):
    for i in range(60):
        state.db.insert_chat_message("user", f"m{i}", None)
    msgs = client.get("/api/chat/history").json()["messages"]
    assert len(msgs) == 50
    assert msgs[0]["content"] == "m10" and msgs[-1]["content"] == "m59"


@pytest.mark.parametrize("body", [{}, {"message": ""}, {"message": 5}])
def test_invalid_body_422(client, body):
    assert client.post("/api/chat", json=body).status_code == 422
