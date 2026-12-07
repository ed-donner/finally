"""Tests for the LLM chat flow (no real LLM, DB or market data)."""

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import chat as chat_api
from app.llm import chat
from app.llm.prompt import build_context, build_messages
from app.llm.schema import LLMResponse, parse_llm_response

# --- schema parsing ---------------------------------------------------------


class TestParse:
    def test_full_response(self):
        r = parse_llm_response(json.dumps({
            "message": "ok",
            "trades": [{"ticker": "AAPL", "side": "buy", "quantity": 2.5}],
            "watchlist_changes": [{"ticker": "PYPL", "action": "add"}],
        }))
        assert r.message == "ok"
        assert r.trades[0].quantity == 2.5 and r.trades[0].side == "buy"
        assert r.watchlist_changes[0].action == "add"

    def test_message_only_defaults_to_empty_lists(self):
        r = parse_llm_response('{"message": "hi"}')
        assert r.trades == [] and r.watchlist_changes == []

    @pytest.mark.parametrize("content", [
        None, "", "not json", '{"trades": []}',
        '{"message": "x", "trades": [{"ticker": "AAPL", "side": "hold", "quantity": 1}]}',
        '{"message": "x", "trades": [{"ticker": "AAPL", "side": "buy", "quantity": 0}]}',
        '{"message": "x", "trades": [{"ticker": "AAPL", "side": "buy", "quantity": -3}]}',
        '{"message": "x", "watchlist_changes": [{"ticker": "AAPL", "action": "delete"}]}',
    ])
    def test_malformed_returns_none(self, content):
        assert parse_llm_response(content) is None


# --- prompt -----------------------------------------------------------------


class TestPrompt:
    def test_context_includes_portfolio_watchlist_and_tickers(self, fakes):
        _, port, watch = fakes
        ctx = build_context(port.get_portfolio(), watch.get_watchlist_with_prices())
        assert "$8,095.00" in ctx and "$10,120.50" in ctx
        assert "AAPL: 10 sh" in ctx and "1.34%" in ctx
        assert "PYPL: no price yet" in ctx
        assert "Supported tickers" in ctx and "NFLX" in ctx

    def test_no_ticker_list_in_massive_mode(self, fakes, monkeypatch):
        _, port, watch = fakes
        monkeypatch.setenv("MASSIVE_API_KEY", "x")
        ctx = build_context(port.get_portfolio(), watch.get_watchlist_with_prices())
        assert "Supported tickers" not in ctx

    def test_messages_order(self):
        history = [{"role": "user", "content": "hi", "actions": None},
                   {"role": "assistant", "content": "yo", "actions": {"trades": []}}]
        msgs = build_messages("CTX", history, "buy 1 AAPL")
        assert msgs[0]["role"] == "system" and "FinAlly" in msgs[0]["content"]
        assert "CTX" in msgs[0]["content"]
        assert [m["role"] for m in msgs[1:]] == ["user", "assistant", "user"]
        assert msgs[-1]["content"] == "buy 1 AAPL"


# --- mock mode --------------------------------------------------------------


class TestMock:
    @pytest.mark.parametrize("text,side", [("Please BUY something", "buy"),
                                           ("sell it all", "sell")])
    def test_trade_mocks(self, text, side):
        r = chat.mock_response(text)
        assert r.trades[0].model_dump() == {"ticker": "AAPL", "side": side, "quantity": 1}

    def test_default_mock(self):
        r = chat.mock_response("hello")
        assert r.message == "This is a mock response from FinAlly."
        assert r.trades == [] and r.watchlist_changes == []

    async def test_mock_goes_through_execution(self, fakes, monkeypatch):
        fdb, port, _ = fakes
        monkeypatch.setenv("LLM_MOCK", "true")
        result = await chat.handle_chat("buy please")
        assert result == {
            "message": "Buying 1 share of AAPL.",
            "actions": {"trades": [{"ticker": "AAPL", "side": "buy", "quantity": 1,
                                    "status": "executed", "price": 190.5}],
                        "watchlist_changes": []},
        }
        assert port.calls == [("AAPL", "buy", 1)]
        assert [m["role"] for m in fdb.messages] == ["user", "assistant"]
        assert fdb.messages[1]["actions"] == result["actions"]


# --- handle_chat with stubbed LLM ------------------------------------------


def stub_llm(monkeypatch, reply, seen=None):
    async def fake(messages):
        if seen is not None:
            seen.append(messages)
        return reply
    monkeypatch.setattr(chat, "call_llm", fake)


class TestHandleChat:
    async def test_actions_in_order_with_independent_failures(self, fakes, monkeypatch):
        fdb, port, watch = fakes
        port.fail["TSLA"] = "Insufficient cash"
        watch.fail["APPL"] = "Unknown ticker: APPL"
        stub_llm(monkeypatch, LLMResponse(
            message="Done",
            trades=[{"ticker": "nvda", "side": "buy", "quantity": 5},
                    {"ticker": "TSLA", "side": "buy", "quantity": 100}],
            watchlist_changes=[{"ticker": "APPL", "action": "add"},
                               {"ticker": "pypl", "action": "add"},
                               {"ticker": "V", "action": "remove"}],
        ))
        result = await chat.handle_chat("go")
        assert result["message"] == "Done"
        assert result["actions"]["trades"] == [
            {"ticker": "NVDA", "side": "buy", "quantity": 5, "status": "executed", "price": 190.5},
            {"ticker": "TSLA", "side": "buy", "quantity": 100, "status": "failed",
             "error": "Insufficient cash"},
        ]
        assert result["actions"]["watchlist_changes"] == [
            {"ticker": "APPL", "action": "add", "status": "failed", "error": "Unknown ticker: APPL"},
            {"ticker": "PYPL", "action": "add", "status": "executed"},
            {"ticker": "V", "action": "remove", "status": "executed"},
        ]
        assert watch.calls == [("add", "APPL"), ("add", "pypl"), ("remove", "V")]
        assert fdb.messages[-1]["actions"] == result["actions"]

    async def test_unparseable_reply_executes_nothing(self, fakes, monkeypatch):
        fdb, port, watch = fakes
        stub_llm(monkeypatch, None)
        result = await chat.handle_chat("buy 5 AAPL")
        assert result == {"message": chat.ERROR_MESSAGE,
                          "actions": {"trades": [], "watchlist_changes": []}}
        assert port.calls == [] and watch.calls == []
        assert [m["role"] for m in fdb.messages] == ["user", "assistant"]

    async def test_history_is_last_20_before_new_message(self, fakes, monkeypatch):
        fdb, _, _ = fakes
        for i in range(30):
            fdb.insert_chat_message("user" if i % 2 == 0 else "assistant", f"m{i}", None)
        seen = []
        stub_llm(monkeypatch, LLMResponse(message="hi"), seen)
        await chat.handle_chat("new")
        msgs = seen[0]
        assert len(msgs) == 1 + 20 + 1
        assert msgs[1]["content"] == "m10" and msgs[-2]["content"] == "m29"
        assert msgs[-1] == {"role": "user", "content": "new"}


class TestCallLLM:
    async def test_uses_structured_output_and_parses(self, monkeypatch):
        import litellm

        captured = {}

        async def fake_acompletion(**kwargs):
            captured.update(kwargs)
            msg = SimpleNamespace(content='{"message": "hi", "trades": [], "watchlist_changes": []}')
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

        monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
        r = await chat.call_llm([{"role": "user", "content": "x"}])
        assert r.message == "hi"
        assert captured["model"] == "openrouter/openai/gpt-oss-120b"
        assert captured["response_format"] is LLMResponse
        assert captured["extra_body"] == {"provider": {"order": ["cerebras"]}}

    async def test_exception_returns_none(self, monkeypatch):
        import litellm

        async def boom(**kwargs):
            raise RuntimeError("network down")

        monkeypatch.setattr(litellm, "acompletion", boom)
        assert await chat.call_llm([]) is None


# --- routes -----------------------------------------------------------------


@pytest.fixture
def client(fakes, monkeypatch):
    monkeypatch.setattr(chat_api, "db", fakes[0])
    app = FastAPI()
    app.include_router(chat_api.router)
    return TestClient(app)


class TestRoutes:
    def test_post_chat_mock(self, client, monkeypatch):
        monkeypatch.setenv("LLM_MOCK", "true")
        r = client.post("/api/chat", json={"message": "hello"})
        assert r.status_code == 200
        assert r.json() == {"message": "This is a mock response from FinAlly.",
                            "actions": {"trades": [], "watchlist_changes": []}}

    def test_post_chat_malformed_body(self, client):
        assert client.post("/api/chat", json={"msg": "x"}).status_code == 422

    def test_history_shape(self, client, monkeypatch):
        monkeypatch.setenv("LLM_MOCK", "true")
        client.post("/api/chat", json={"message": "sell"})
        r = client.get("/api/chat/history")
        assert r.status_code == 200
        msgs = r.json()["messages"]
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[0] == {"role": "user", "content": "sell", "actions": None,
                           "created_at": msgs[0]["created_at"]}
        assert msgs[1]["actions"]["trades"][0]["side"] == "sell"
        assert set(msgs[1]) == {"role", "content", "actions", "created_at"}
