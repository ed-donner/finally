"""Tests for app.services.portfolio."""

import pytest

from app import db
from app.services import TradeError, portfolio


def test_buy_reduces_cash_and_creates_position(market):
    trade = portfolio.execute_trade("aapl", "buy", 10)
    assert trade["ticker"] == "AAPL"
    assert trade["side"] == "buy"
    assert trade["quantity"] == 10
    assert trade["price"] == 190.0
    assert trade["executed_at"].endswith("Z")
    assert db.get_cash_balance() == pytest.approx(10000 - 1900)
    pos = db.get_position("AAPL")
    assert pos["quantity"] == 10
    assert pos["avg_cost"] == 190.0


def test_buy_twice_weighted_avg_cost(market):
    cache, _ = market
    portfolio.execute_trade("AAPL", "buy", 10)
    cache.update("AAPL", 200.0)
    portfolio.execute_trade("AAPL", "buy", 10)
    pos = db.get_position("AAPL")
    assert pos["quantity"] == 20
    assert pos["avg_cost"] == pytest.approx(195.0)


def test_quantity_rounded_to_4dp(market):
    trade = portfolio.execute_trade("AAPL", "buy", 1.234567)
    assert trade["quantity"] == 1.2346


@pytest.mark.parametrize("qty", [0, -1, 0.00001])
def test_invalid_quantity(market, qty):
    with pytest.raises(TradeError) as e:
        portfolio.execute_trade("AAPL", "buy", qty)
    assert "Quantity" in e.value.detail


def test_invalid_side(market):
    with pytest.raises(TradeError):
        portfolio.execute_trade("AAPL", "hold", 1)


def test_insufficient_cash(market):
    with pytest.raises(TradeError) as e:
        portfolio.execute_trade("NVDA", "buy", 100)
    assert e.value.detail == "Insufficient cash"
    assert db.get_cash_balance() == 10000.0


def test_untracked_ticker_rejected(market):
    with pytest.raises(TradeError) as e:
        portfolio.execute_trade("PYPL", "buy", 1)
    assert "PYPL" in e.value.detail
    assert "PYPL" not in db.get_watchlist()


def test_sell_more_than_owned(market):
    portfolio.execute_trade("AAPL", "buy", 5)
    with pytest.raises(TradeError) as e:
        portfolio.execute_trade("AAPL", "sell", 6)
    assert e.value.detail == "Insufficient shares"


def test_sell_without_position(market):
    with pytest.raises(TradeError) as e:
        portfolio.execute_trade("AAPL", "sell", 1)
    assert e.value.detail == "Insufficient shares"


def test_partial_sell_at_loss(market):
    cache, _ = market
    portfolio.execute_trade("AAPL", "buy", 10)
    cache.update("AAPL", 180.0)
    portfolio.execute_trade("AAPL", "sell", 4)
    pos = db.get_position("AAPL")
    assert pos["quantity"] == 6
    assert pos["avg_cost"] == 190.0
    assert db.get_cash_balance() == pytest.approx(10000 - 1900 + 720)


def test_full_sell_deletes_position(market):
    portfolio.execute_trade("AAPL", "buy", 1.5)
    portfolio.execute_trade("AAPL", "sell", 1.5)
    assert db.get_position("AAPL") is None
    assert db.get_cash_balance() == pytest.approx(10000.0)


def test_get_portfolio_shape_and_pnl(market):
    cache, _ = market
    portfolio.execute_trade("AAPL", "buy", 10)
    cache.update("AAPL", 193.05)
    p = portfolio.get_portfolio()
    assert p["cash_balance"] == pytest.approx(8100.0)
    assert p["total_value"] == pytest.approx(8100 + 1930.5)
    assert p["unrealized_pnl"] == pytest.approx(30.5)
    (pos,) = p["positions"]
    assert pos == {
        "ticker": "AAPL",
        "quantity": 10,
        "avg_cost": 190.0,
        "current_price": 193.05,
        "market_value": 1930.5,
        "unrealized_pnl": 30.5,
        "unrealized_pnl_percent": 1.6053,
    }


def test_get_portfolio_all_cash(market):
    p = portfolio.get_portfolio()
    assert p == {"cash_balance": 10000.0, "total_value": 10000.0, "unrealized_pnl": 0.0, "positions": []}
    assert portfolio.get_total_value() == 10000.0
