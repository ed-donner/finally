"""Structured output parsing."""

import json

import pytest

from app.llm import LLMError, LLMResponse, parse_llm_content
from app.llm.schema import RESPONSE_FORMAT, RESPONSE_JSON_SCHEMA


def test_full_response():
    r = parse_llm_content(json.dumps({
        "message": "Placing orders.",
        "trades": [{"ticker": "aapl", "side": "BUY", "quantity": 10}],
        "watchlist_changes": [{"ticker": "pypl", "action": "Add"}],
    }))
    assert r.message == "Placing orders."
    assert r.trades[0].ticker == "AAPL" and r.trades[0].side == "buy"
    assert r.trades[0].quantity == 10.0
    assert r.watchlist_changes[0].ticker == "PYPL" and r.watchlist_changes[0].action == "add"


def test_message_only():
    r = parse_llm_content('{"message": "Hello"}')
    assert r == LLMResponse(message="Hello")
    assert r.trades == [] and r.watchlist_changes == []


def test_null_arrays_and_empty_arrays():
    r = parse_llm_content('{"message": "x", "trades": null, "watchlist_changes": []}')
    assert r.trades == [] and r.watchlist_changes == []


def test_fractional_quantity_and_multiple_trades():
    r = parse_llm_content(json.dumps({"message": "m", "trades": [
        {"ticker": "A", "side": "buy", "quantity": 0.5},
        {"ticker": "B", "side": "sell", "quantity": "2"},
    ]}))
    assert [t.quantity for t in r.trades] == [0.5, 2.0]


def test_code_fenced_json():
    r = parse_llm_content('```json\n{"message": "fenced"}\n```')
    assert r.message == "fenced"


def test_json_embedded_in_prose():
    r = parse_llm_content('Sure! {"message": "inner", "trades": []} hope that helps')
    assert r.message == "inner"


@pytest.mark.parametrize("bad", [
    None, "", "   ", "not json at all", "{broken", "[1, 2]", '"just a string"',
    '{"trades": []}',                                              # missing message
    '{"message": "x", "trades": [{"ticker": "A", "side": "hold", "quantity": 1}]}',
    '{"message": "x", "trades": [{"ticker": "A", "side": "buy"}]}',  # missing quantity
    '{"message": "x", "watchlist_changes": [{"ticker": "A", "action": "toggle"}]}',
    '{"message": "x", "trades": "AAPL"}',
])
def test_malformed_raises(bad):
    with pytest.raises(LLMError):
        parse_llm_content(bad)


def test_response_format_is_strict_and_all_required():
    assert RESPONSE_FORMAT["type"] == "json_schema"
    assert RESPONSE_FORMAT["json_schema"]["strict"] is True
    assert set(RESPONSE_JSON_SCHEMA["required"]) == set(RESPONSE_JSON_SCHEMA["properties"])
