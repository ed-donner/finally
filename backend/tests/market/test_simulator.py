"""Tests for GBMSimulator."""

import numpy as np
import pytest

from app.market.seed_prices import DEFAULT_TICKERS, SEED_PRICES, seed_price_for
from app.market.simulator import GBMSimulator


class TestGBMSimulator:
    """Unit tests for the GBM price simulator."""

    def test_step_returns_all_tickers(self):
        """Test that step() returns prices for all tickers."""
        sim = GBMSimulator(tickers=["AAPL", "GOOGL"])
        result = sim.step()
        assert set(result.keys()) == {"AAPL", "GOOGL"}

    def test_prices_are_positive(self):
        """GBM prices can never go negative (exp() is always positive)."""
        sim = GBMSimulator(tickers=["AAPL"])
        for _ in range(10_000):
            prices = sim.step()
            assert prices["AAPL"] > 0

    def test_initial_prices_match_seeds(self):
        """Test that initial prices match seed prices."""
        sim = GBMSimulator(tickers=["AAPL"])
        # Before any step, price should be the seed price
        assert sim.get_price("AAPL") == SEED_PRICES["AAPL"]

    def test_add_ticker(self):
        """Test adding a ticker dynamically."""
        sim = GBMSimulator(tickers=["AAPL"])
        sim.add_ticker("TSLA")
        result = sim.step()
        assert "TSLA" in result

    def test_remove_ticker(self):
        """Test removing a ticker."""
        sim = GBMSimulator(tickers=["AAPL", "GOOGL"])
        sim.remove_ticker("GOOGL")
        result = sim.step()
        assert "GOOGL" not in result
        assert "AAPL" in result

    def test_add_duplicate_is_noop(self):
        """Test that adding a duplicate ticker is a no-op."""
        sim = GBMSimulator(tickers=["AAPL"])
        sim.add_ticker("AAPL")
        assert len(sim._tickers) == 1

    def test_remove_nonexistent_is_noop(self):
        """Test that removing a non-existent ticker is a no-op."""
        sim = GBMSimulator(tickers=["AAPL"])
        sim.remove_ticker("NOPE")  # Should not raise

    def test_unknown_ticker_gets_random_seed_price(self):
        """Test that unknown tickers get random seed prices."""
        sim = GBMSimulator(tickers=["ZZZZ"])
        price = sim.get_price("ZZZZ")
        assert price is not None
        assert 50.0 <= price <= 300.0

    def test_empty_step(self):
        """Test stepping with no tickers."""
        sim = GBMSimulator(tickers=[])
        result = sim.step()
        assert result == {}

    def test_prices_change_over_time(self):
        """After many steps, prices should have drifted from their seeds."""
        sim = GBMSimulator(tickers=["AAPL"])
        initial_price = sim.get_price("AAPL")

        for _ in range(1000):
            sim.step()

        final_price = sim.get_price("AAPL")
        # Price should have changed (extremely unlikely to be exactly the seed)
        assert final_price != initial_price

    def test_cholesky_rebuilds_on_add(self):
        """Test that Cholesky matrix is rebuilt when tickers are added."""
        sim = GBMSimulator(tickers=["AAPL"])
        assert sim._cholesky is None  # Only 1 ticker, no correlation matrix
        sim.add_ticker("GOOGL")
        assert sim._cholesky is not None  # Now 2 tickers, matrix exists

    def test_cholesky_none_with_one_ticker(self):
        """Test that Cholesky is None with only one ticker."""
        sim = GBMSimulator(tickers=["AAPL"])
        assert sim._cholesky is None

    def test_get_price_returns_none_for_unknown(self):
        """Test that get_price returns None for unknown ticker."""
        sim = GBMSimulator(tickers=["AAPL"])
        assert sim.get_price("UNKNOWN") is None

    def test_pairwise_correlation_tech_stocks(self):
        """Test that tech stocks have high correlation."""
        corr = GBMSimulator._pairwise_correlation("AAPL", "GOOGL")
        assert corr == 0.6

    def test_pairwise_correlation_finance_stocks(self):
        """Test that finance stocks have moderate correlation."""
        corr = GBMSimulator._pairwise_correlation("JPM", "V")
        assert corr == 0.5

    def test_pairwise_correlation_tsla(self):
        """Test that TSLA has lower correlation with everything."""
        corr = GBMSimulator._pairwise_correlation("TSLA", "AAPL")
        assert corr == 0.3
        corr = GBMSimulator._pairwise_correlation("TSLA", "JPM")
        assert corr == 0.3

    def test_pairwise_correlation_cross_sector(self):
        """Test cross-sector correlation."""
        corr = GBMSimulator._pairwise_correlation("AAPL", "JPM")
        assert corr == 0.3

    def test_default_dt_is_reasonable(self):
        """Test that default dt is a reasonable small value."""
        assert 0 < GBMSimulator.DEFAULT_DT < 0.0001

    def test_prices_rounded_to_two_decimals(self):
        """Test that prices are rounded to 2 decimal places."""
        sim = GBMSimulator(tickers=["AAPL"])
        result = sim.step()
        price_str = str(result["AAPL"])
        # Check that we have at most 2 decimal places
        if '.' in price_str:
            decimal_part = price_str.split('.')[1]
            assert len(decimal_part) <= 2


class TestGBMSimulatorV2:
    """Seeded RNG, full default set, shocks, Cholesky fallback."""

    def test_seeded_runs_are_identical(self):
        a = GBMSimulator(DEFAULT_TICKERS, rng=np.random.default_rng(7))
        b = GBMSimulator(DEFAULT_TICKERS, rng=np.random.default_rng(7))
        assert [a.step() for _ in range(100)] == [b.step() for _ in range(100)]

    def test_full_default_set_has_cholesky_and_stays_positive(self):
        sim = GBMSimulator(DEFAULT_TICKERS, rng=np.random.default_rng(0), event_probability=0.05)
        assert sim._cholesky is not None
        for _ in range(10_000):
            assert all(p > 0 for p in sim.step().values())

    def test_shock_size_is_two_to_five_percent(self):
        for seed in range(20):
            sim = GBMSimulator(
                ["AAPL"], dt=1e-12, event_probability=1.0, rng=np.random.default_rng(seed)
            )
            move = abs(sim.step()["AAPL"] / 190.0 - 1)
            assert 0.0199 <= move <= 0.0501

    def test_unknown_ticker_seed_is_deterministic(self):
        sim = GBMSimulator(["PYPL"])
        assert sim.get_price("PYPL") == seed_price_for("PYPL")

    def test_cholesky_failure_falls_back(self, monkeypatch):
        def broken(*args, **kwargs):
            raise np.linalg.LinAlgError("not positive definite")

        monkeypatch.setattr(np.linalg, "cholesky", broken)
        sim = GBMSimulator(["AAPL", "MSFT"])
        assert sim._cholesky is None
        assert set(sim.step()) == {"AAPL", "MSFT"}

    def test_correlated_tech_moves(self):
        sim = GBMSimulator(["AAPL", "MSFT", "JPM"], event_probability=0.0,
                           rng=np.random.default_rng(3))
        series = np.array([[sim._prices[t] for t in ("AAPL", "MSFT", "JPM")]
                           for _ in range(5000) if sim.step()])
        returns = np.diff(np.log(series), axis=0)
        corr = np.corrcoef(returns.T)
        assert corr[0, 1] == pytest.approx(0.6, abs=0.05)  # tech-tech
        assert corr[0, 2] == pytest.approx(0.3, abs=0.05)  # cross-sector
