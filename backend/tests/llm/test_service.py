"""Chat service: modes, action ordering, independent failure, storage. LiteLLM is mocked."""

import json
from types import SimpleNamespace

import pytest

from app.llm import ERROR_MESSAGE, NOT_CONFIGURED_MESSAGE, handle_chat
from app.llm import client as llm_client
from app.llm.client import EXTRA_BODY, MODEL


def _fake_completion(payload, captured=None):
    async def acompletion(**kwargs):
        if captured is not None:
            captured.update(kwargs)
        content = payload if isinstance(payload, str) else json.dumps(payload)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])
    return acompletion


@pytest.fixture
def patch_litellm(monkeypatch):
    def _patch(payload=None, exc=None, captured=None):
        import litellm

        if exc is not None:
            async def boom(**kwargs):
                raise exc
            monkeypatch.setattr(litellm, "acompletion", boom)
        else:
            monkeypatch.setattr(litellm, "acompletion", _fake_completion(payload, captured))
    return _patch


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Fail loudly if any test reaches litellm unpatched."""
    import litellm

    async def forbidden(**kwargs):
        raise AssertionError("network call attempted")
    monkeypatch.setattr(litellm, "acompletion", forbidden)


async def test_mock_add_and_buy(mock_env, fake_services, state):
    result = await handle_chat(state, "add PYPL and buy 5 PYPL")
    assert result["message"] == "Mock response: processing 2 action(s)."
    assert result["actions"] == [
        {"type": "watchlist", "ticker": "PYPL", "action": "add", "status": "executed",
         "error": None},
        {"type": "trade", "ticker": "PYPL", "side": "buy", "quantity": 5.0, "price": 100.0,
         "status": "executed", "error": None},
    ]
    assert fake_services.calls == [("add", "PYPL"), ("trade", "buy", "PYPL", 5.0)]


async def test_mock_failed_sell(mock_env, fake_services, state):
    result = await handle_chat(state, "sell 1000 AAPL")
    assert result["actions"] == [
        {"type": "trade", "ticker": "AAPL", "side": "sell", "quantity": 1000.0, "price": None,
         "status": "failed", "error": "Insufficient shares: hold 0, tried to sell 1000"},
    ]


async def test_mock_mode_ignores_missing_key(monkeypatch, mock_env, fake_services, state):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    result = await handle_chat(state, "hi")
    assert result == {"message": "Mock response: I'm FinAlly, your AI trading assistant.",
                      "actions": []}


async def test_not_configured(monkeypatch, fake_services, state):
    monkeypatch.setenv("LLM_MOCK", "false")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    result = await handle_chat(state, "buy 5 NVDA")
    assert result == {"message": NOT_CONFIGURED_MESSAGE, "actions": []}
    assert NOT_CONFIGURED_MESSAGE == (
        "The AI assistant is not configured. Set OPENROUTER_API_KEY to enable chat.")
    assert fake_services.calls == []


async def test_watchlist_first_then_trades_in_order(real_env, fake_services, state,
                                                    patch_litellm):
    patch_litellm({
        "message": "Doing it.",
        "trades": [{"ticker": "PYPL", "side": "buy", "quantity": 1},
                   {"ticker": "AAPL", "side": "buy", "quantity": 2}],
        "watchlist_changes": [{"ticker": "PYPL", "action": "add"},
                              {"ticker": "NVDA", "action": "remove"}],
    })
    result = await handle_chat(state, "go")
    assert fake_services.calls == [
        ("add", "PYPL"), ("remove", "NVDA"),
        ("trade", "buy", "PYPL", 1.0), ("trade", "buy", "AAPL", 2.0)]
    assert [a["status"] for a in result["actions"]] == ["executed"] * 4
    assert result["message"] == "Doing it."


async def test_failures_are_independent(real_env, fake_services, state, patch_litellm):
    patch_litellm({
        "message": "m",
        "trades": [{"ticker": "XYZ", "side": "buy", "quantity": 1},
                   {"ticker": "BOOM", "side": "buy", "quantity": 1},
                   {"ticker": "AAPL", "side": "buy", "quantity": 1}],
        "watchlist_changes": [{"ticker": "BAD!", "action": "add"},
                              {"ticker": "ZZZ", "action": "remove"},
                              {"ticker": "MSFT", "action": "add"}],
    })
    actions = (await handle_chat(state, "go"))["actions"]
    assert [(a["ticker"], a["status"]) for a in actions] == [
        ("BAD!", "failed"), ("ZZZ", "failed"), ("MSFT", "executed"),
        ("XYZ", "failed"), ("BOOM", "failed"), ("AAPL", "executed")]
    assert actions[1]["error"] == "ZZZ is not on the watchlist"
    assert actions[3]["error"] == "No price available for XYZ. Add it to the watchlist first."
    assert actions[3]["price"] is None
    assert actions[4]["error"] == "kaboom"
    assert actions[5]["price"] == 190.0 and actions[5]["error"] is None


async def test_llm_call_arguments(real_env, fake_services, state, patch_litellm):
    captured = {}
    patch_litellm({"message": "hi", "trades": [], "watchlist_changes": []}, captured=captured)
    await handle_chat(state, "hello")
    assert captured["model"] == MODEL == "openrouter/openai/gpt-oss-120b"
    assert captured["extra_body"] == EXTRA_BODY == {"provider": {"order": ["cerebras"]}}
    assert captured["response_format"]["type"] == "json_schema"
    assert captured["api_key"] == "test-key"
    msgs = captured["messages"]
    assert msgs[0]["role"] == "system" and "FinAlly" in msgs[0]["content"]
    assert "Cash: $10,000.00" in msgs[1]["content"]
    assert msgs[-1] == {"role": "user", "content": "hello"}


async def test_history_fed_back_with_action_summary(real_env, fake_services, state,
                                                    patch_litellm):
    state.db.insert_chat_message("user", "sell 100 TSLA", None)
    state.db.insert_chat_message("assistant", "Placing order.", [
        {"type": "trade", "ticker": "TSLA", "side": "sell", "quantity": 100.0, "price": None,
         "status": "failed", "error": "Insufficient shares"}])
    captured = {}
    patch_litellm({"message": "ok", "trades": [], "watchlist_changes": []}, captured=captured)
    await handle_chat(state, "what happened?")
    contents = [m["content"] for m in captured["messages"]]
    assert "sell 100 TSLA" in contents
    assert ("Placing order.\n[actions: sell 100 TSLA failed: Insufficient shares]"
            in contents)


@pytest.mark.parametrize("payload", ["not json", '{"no_message": 1}', "", '{"message": "x", '
                                     '"trades": [{"ticker": "A", "side": "short", "quantity": 1}]}'])
async def test_malformed_llm_output_is_apologetic(real_env, fake_services, state, patch_litellm,
                                                  payload, caplog):
    patch_litellm(payload)
    result = await handle_chat(state, "hi")
    assert result == {"message": ERROR_MESSAGE, "actions": []}
    assert fake_services.calls == []
    assert any("Chat LLM request failed" in r.message for r in caplog.records)


async def test_llm_exception_is_apologetic(real_env, fake_services, state, patch_litellm):
    patch_litellm(exc=RuntimeError("503 upstream"))
    result = await handle_chat(state, "hi")
    assert result == {"message": ERROR_MESSAGE, "actions": []}


async def test_messages_are_stored(mock_env, fake_services, state):
    await handle_chat(state, "add PYPL")
    rows = state.db.get_chat_messages(50)
    assert [(r["role"], r["content"]) for r in rows] == [
        ("user", "add PYPL"), ("assistant", "Mock response: processing 1 action(s).")]
    assert rows[0]["actions"] is None
    assert rows[1]["actions"][0]["ticker"] == "PYPL"


def test_env_read_at_call_time(monkeypatch):
    monkeypatch.setenv("LLM_MOCK", "TRUE")
    assert llm_client.is_mock_mode()
    monkeypatch.setenv("LLM_MOCK", "false")
    assert not llm_client.is_mock_mode()
    monkeypatch.setenv("OPENROUTER_API_KEY", "  ")
    assert llm_client.get_api_key() is None
