"""AI chat: parsing, mock mode, the LLM path (with a stand-in model) and failures.

Seed prices are frozen (AAPL 190, MSFT 420), so amounts are exact.
"""

import json

import pytest

from app.services import chat
from app.services.chat import LLMReply, parse_reply


@pytest.fixture(autouse=True)
def clean_llm_env(monkeypatch):
    monkeypatch.delenv("LLM_MOCK", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)


@pytest.fixture
def mock_mode(monkeypatch):
    monkeypatch.setenv("LLM_MOCK", "true")


def reply_json(message="ok", trades=(), watchlist_changes=()):
    return json.dumps(
        {"message": message, "trades": list(trades), "watchlist_changes": list(watchlist_changes)}
    )


@pytest.fixture
def fake_llm(monkeypatch):
    """Replace the LLM call; records the prompts it receives."""

    class Fake:
        replies: list[str] = []
        prompts: list[list[dict]] = []

        def __call__(self, messages):
            self.prompts.append(messages)
            return self.replies.pop(0)

    fake = Fake()
    fake.replies, fake.prompts = [], []
    monkeypatch.setattr(chat, "call_llm", fake)
    return fake


def send(client, message):
    r = client.post("/api/chat", json={"message": message})
    assert r.status_code == 200, r.text
    return r.json()


# --- parse_reply ---


class TestParseReply:
    def test_valid(self):
        r = parse_reply(reply_json("hi", [{"ticker": "AAPL", "side": "buy", "quantity": 2}]))
        assert r.message == "hi" and r.trades[0].ticker == "AAPL" and r.rejected == []

    def test_markdown_fenced_json(self):
        assert parse_reply("```json\n" + reply_json("fenced") + "\n```").message == "fenced"

    def test_json_embedded_in_text(self):
        assert parse_reply("Sure! " + reply_json("embedded") + " Done.").message == "embedded"

    def test_plain_text_becomes_message(self):
        r = parse_reply("Just some prose, no JSON.")
        assert r.message == "Just some prose, no JSON." and r.trades == []

    def test_missing_lists_are_empty(self):
        r = parse_reply('{"message": "hello"}')
        assert r.trades == [] and r.watchlist_changes == []

    def test_bad_item_rejected_good_items_kept(self):
        r = parse_reply(
            reply_json(
                trades=[
                    {"ticker": "AAPL", "side": "buy", "quantity": 1},
                    {"ticker": "MSFT", "side": "hold", "quantity": 1},
                    {"ticker": "NVDA"},
                ],
                watchlist_changes=[{"ticker": "PYPL", "action": "follow"}],
            )
        )
        assert [t.ticker for t in r.trades] == ["AAPL"]
        assert len(r.rejected) == 3

    def test_single_object_instead_of_list(self):
        raw = json.dumps({"message": "m", "trades": {"ticker": "AAPL", "side": "buy", "quantity": 1}})
        assert len(parse_reply(raw).trades) == 1

    def test_action_cap(self):
        trades = [{"ticker": "AAPL", "side": "buy", "quantity": 1}] * (chat.MAX_ACTIONS + 3)
        r = parse_reply(reply_json(trades=trades))
        assert len(r.trades) == chat.MAX_ACTIONS and len(r.rejected) == 3

    def test_empty_output(self):
        assert parse_reply("   ").message.startswith("Sorry")

    def test_schema_is_strict(self):
        schema = LLMReply.model_json_schema()
        assert set(schema["required"]) == {"message", "trades", "watchlist_changes"}


# --- Mock mode (LLM_MOCK=true), as used by the E2E tests ---


class TestMockMode:
    def test_buy(self, client, mock_mode):
        body = send(client, "Please buy 5 AAPL")
        [trade] = body["actions"]["trades"]
        assert trade["status"] == "executed" and trade["quantity"] == 5 and trade["price"] == 190.0
        assert body["portfolio"]["cash_balance"] == 10_000 - 950
        assert "buy 5 AAPL" in body["message"]
        assert body["error"] is None

    def test_sell_shares_of_phrase(self, client, mock_mode):
        send(client, "buy 3 MSFT")
        trade = send(client, "sell 2 shares of MSFT")["actions"]["trades"][0]
        assert trade["status"] == "executed" and trade["side"] == "sell" and trade["position_quantity"] == 1

    def test_failed_trade_reported_inline(self, client, mock_mode):
        trade = send(client, "sell 100 MSFT")["actions"]["trades"][0]
        assert trade["status"] == "failed" and "Insufficient shares" in trade["error"]

    def test_watchlist_add_and_remove(self, client, mock_mode, source):
        changes = send(client, "add PYPL and remove GOOGL")["actions"]["watchlist_changes"]
        assert changes == [
            {"ticker": "PYPL", "action": "add", "status": "added"},
            {"ticker": "GOOGL", "action": "remove", "status": "removed"},
        ]
        tickers = [w["ticker"] for w in client.get("/api/watchlist").json()]
        assert "PYPL" in tickers and "GOOGL" not in tickers
        assert "GOOGL" not in source.get_tickers()

    def test_plain_question(self, client, mock_mode):
        body = send(client, "How am I doing?")
        assert body["actions"] == {"trades": [], "watchlist_changes": []}
        assert "$10,000.00 in cash" in body["message"]

    def test_deterministic(self, client, mock_mode):
        assert send(client, "hello")["message"] == send(client, "hello")["message"]


# --- History ---


def test_history_stores_both_turns_with_actions(client, mock_mode):
    send(client, "buy 1 AAPL")
    send(client, "thanks")
    history = client.get("/api/chat/history").json()
    assert [(m["role"], m["content"][:9]) for m in history] == [
        ("user", "buy 1 AAP"),
        ("assistant", "Mock mode"),
        ("user", "thanks"),
        ("assistant", "Mock mode"),
    ]
    assert history[0]["actions"] is None
    assert history[1]["actions"]["trades"][0]["status"] == "executed"
    assert history[3]["actions"] is None  # no actions on a plain reply
    assert len(client.get("/api/chat/history?limit=2").json()) == 2


def test_empty_message_is_422(client):
    assert client.post("/api/chat", json={"message": ""}).status_code == 422


# --- LLM path with a stand-in model ---


class TestLLMPath:
    def test_prompt_has_system_context_and_message(self, client, fake_llm):
        client.post("/api/portfolio/trade", json={"ticker": "AAPL", "quantity": 10, "side": "buy"})
        fake_llm.replies.append(reply_json("Looking good."))
        body = send(client, "How concentrated am I?")
        assert body["message"] == "Looking good."

        [prompt] = fake_llm.prompts
        assert prompt[0]["role"] == "system" and "FinAlly" in prompt[0]["content"]
        context = json.loads(prompt[1]["content"].split("\n", 1)[1])
        assert context["cash"] == 8100.0
        assert context["positions"][0]["ticker"] == "AAPL"
        assert context["positions"][0]["weight"] == 100.0
        assert {"ticker": "MSFT", "price": 420.0, "day_change_percent": 0.0} in context["watchlist"]
        assert prompt[-1] == {"role": "user", "content": "How concentrated am I?"}

    def test_trades_and_watchlist_executed(self, client, fake_llm):
        fake_llm.replies.append(
            reply_json(
                "Bought and watching.",
                trades=[{"ticker": "nvda", "side": "buy", "quantity": 2.5}],
                watchlist_changes=[{"ticker": "AAPL", "action": "add"}],
            )
        )
        body = send(client, "buy 2.5 nvidia")
        assert body["actions"]["trades"][0]["ticker"] == "NVDA"
        assert body["actions"]["trades"][0]["total"] == 2000.0
        assert body["actions"]["watchlist_changes"] == [
            {"ticker": "AAPL", "action": "add", "status": "unchanged", "note": "Already on the watchlist"}
        ]
        assert body["portfolio"]["cash_balance"] == 8000.0

    def test_history_feeds_back_executed_actions(self, client, fake_llm):
        fake_llm.replies += [
            reply_json("Done.", trades=[{"ticker": "AAPL", "side": "buy", "quantity": 1}]),
            reply_json("Too expensive.", trades=[{"ticker": "NVDA", "side": "buy", "quantity": 1000}]),
            reply_json("Noted."),
        ]
        send(client, "buy one apple")
        send(client, "buy 1000 nvidia")
        send(client, "what happened?")
        prompt = fake_llm.prompts[-1]
        convo = [m for m in prompt if m["role"] != "system"]
        assert convo[0] == {"role": "user", "content": "buy one apple"}
        assert "[Executed actions: buy 1 AAPL @ $190.00 OK]" in convo[1]["content"]
        assert "FAILED: Insufficient cash" in convo[3]["content"]
        assert convo[-1]["content"] == "what happened?"

    def test_invalid_actions_reported_not_executed(self, client, fake_llm):
        fake_llm.replies.append(
            reply_json(
                "Trying.",
                trades=[
                    {"ticker": "AAPL", "side": "buy", "quantity": -5},
                    {"ticker": "AAPL", "side": "short", "quantity": 1},
                ],
                watchlist_changes=[{"ticker": "$$$", "action": "add"}],
            )
        )
        actions = send(client, "do something odd")["actions"]
        assert [t["status"] for t in actions["trades"]] == ["failed", "failed"]
        assert "positive" in actions["trades"][0]["error"]
        assert actions["watchlist_changes"][0]["status"] == "failed"
        assert client.get("/api/portfolio").json()["positions"] == []

    def test_malformed_output_shown_as_text(self, client, fake_llm):
        fake_llm.replies.append("I think you should diversify.")
        body = send(client, "advice?")
        assert body["message"] == "I think you should diversify."
        assert body["actions"] == {"trades": [], "watchlist_changes": []}


# --- The real call_llm: arguments and failure handling ---


class TestCallLLM:
    def test_no_api_key_is_graceful(self, client):
        body = send(client, "buy 5 AAPL")
        assert "OPENROUTER_API_KEY" in body["error"]
        assert body["message"].startswith("Sorry")
        assert body["actions"]["trades"] == []
        assert client.get("/api/portfolio").json()["cash_balance"] == 10_000.0
        assert [m["role"] for m in client.get("/api/chat/history").json()] == ["user", "assistant"]

    def test_completion_called_per_cerebras_skill(self, monkeypatch):
        import litellm

        captured = {}

        class Msg:
            content = reply_json("hi")

        class Choice:
            message = Msg()

        class Resp:
            choices = [Choice()]

        def fake_completion(**kwargs):
            captured.update(kwargs)
            return Resp()

        monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
        monkeypatch.setattr(litellm, "completion", fake_completion)
        assert chat.call_llm([{"role": "user", "content": "x"}]) == reply_json("hi")
        assert captured["model"] == "openrouter/openai/gpt-oss-120b"
        assert captured["extra_body"] == {"provider": {"order": ["cerebras"]}}
        assert captured["response_format"] is LLMReply
        assert captured["reasoning_effort"] == "low"

    def test_provider_error_is_graceful(self, client, monkeypatch):
        import litellm

        def boom(**kwargs):
            raise RuntimeError("upstream 503")

        monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
        monkeypatch.setattr(litellm, "completion", boom)
        body = send(client, "hello")
        assert "unavailable" in body["error"] and body["message"].startswith("Sorry")
