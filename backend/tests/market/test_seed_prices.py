"""Tests for seed data helpers."""

from app.market.seed_prices import DEFAULT_TICKERS, SEED_PRICES, seed_price_for


def test_default_tickers_match_plan():
    assert DEFAULT_TICKERS == [
        "AAPL", "GOOGL", "MSFT", "AMZN", "TSLA", "NVDA", "META", "JPM", "V", "NFLX",
    ]
    assert set(DEFAULT_TICKERS) == set(SEED_PRICES)


def test_known_ticker_uses_seed_price():
    assert seed_price_for("AAPL") == 190.0


def test_unknown_ticker_is_deterministic_and_in_range():
    prices = [seed_price_for(t) for t in ("PYPL", "UBER", "SHOP", "ZZZZ", "A")]
    assert prices == [seed_price_for(t) for t in ("PYPL", "UBER", "SHOP", "ZZZZ", "A")]
    assert all(50.0 <= p < 300.0 for p in prices)
    assert len(set(prices)) > 1
