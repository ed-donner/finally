"""Tests for MassiveDataSource.

Snapshots are built with the real massive model (TickerSnapshot.from_dict) rather
than MagicMock: a mock accepts any attribute name, which previously hid the fact
that LastTrade has no `timestamp` field (it is `sip_timestamp`, in nanoseconds).
"""

from unittest.mock import MagicMock, patch

import pytest
from massive.rest.models import TickerSnapshot

from app.market.cache import PriceCache
from app.market.massive_client import MassiveDataSource, parse_snapshot

TS_NS = 1707580800_000_000_000  # 2024-02-10T16:00:00Z in nanoseconds
TS_S = 1707580800.0


def _make_snapshot(ticker: str, price: float, timestamp_ns: int = TS_NS) -> TickerSnapshot:
    """Build a real TickerSnapshot from an API-shaped payload."""
    return TickerSnapshot.from_dict(
        {
            "ticker": ticker,
            "updated": timestamp_ns,
            "day": {"o": price - 1, "c": price},
            "prevDay": {"c": price - 2},
            "lastTrade": {"p": price, "s": 100, "t": timestamp_ns, "x": 4},
        }
    )


class TestParseSnapshot:
    """parse_snapshot against real massive model objects."""

    def test_reads_last_trade_price_and_ns_timestamp(self):
        q = parse_snapshot(_make_snapshot("AAPL", 190.55))
        assert (q.ticker, q.price, q.timestamp) == ("AAPL", 190.55, TS_S)

    def test_session_open_is_previous_close(self):
        assert parse_snapshot(_make_snapshot("AAPL", 190.55)).session_open == 188.55

    def test_falls_back_to_day_close_without_last_trade(self):
        snap = TickerSnapshot.from_dict(
            {"ticker": "AAPL", "updated": TS_NS, "day": {"c": 190.5}, "prevDay": {"c": 189.3}}
        )
        q = parse_snapshot(snap)
        assert (q.price, q.timestamp, q.session_open) == (190.5, TS_S, 189.3)

    def test_falls_back_to_prev_close_when_day_is_zero(self):
        # Snapshot data resets overnight; zero fields mean "missing"
        snap = TickerSnapshot.from_dict(
            {"ticker": "AAPL", "day": {"c": 0}, "prevDay": {"c": 189.3}}
        )
        assert parse_snapshot(snap).price == 189.3

    def test_no_price_returns_none(self):
        assert parse_snapshot(TickerSnapshot.from_dict({"ticker": "ZZZZ"})) is None

    def test_no_ticker_returns_none(self):
        assert parse_snapshot(TickerSnapshot.from_dict({"lastTrade": {"p": 1.0}})) is None

    def test_lowercase_ticker_uppercased(self):
        assert parse_snapshot(_make_snapshot("aapl", 190.0)).ticker == "AAPL"

    def test_millisecond_timestamp_also_handled(self):
        snap = TickerSnapshot.from_dict(
            {"ticker": "AAPL", "lastTrade": {"p": 190.0, "t": 1707580800000}}
        )
        assert parse_snapshot(snap).timestamp == TS_S


class FakeClient:
    """Stands in for massive.RESTClient; returns real TickerSnapshot objects."""

    def __init__(self, payloads=None, error=None):
        self.payloads = payloads or []
        self.error = error
        self.calls: list[list[str]] = []
        self.before_return = None  # optional hook, simulates work during the HTTP call

    def get_snapshot_all(self, market_type, tickers):
        self.calls.append(list(tickers))
        if self.before_return:
            self.before_return()
        if self.error:
            raise self.error
        return [_make_snapshot(t, p) for t, p in self.payloads]


@pytest.mark.asyncio
class TestMassivePolling:
    """Polling behavior with an injected fake client."""

    async def test_start_sets_daily_change(self):
        cache = PriceCache()
        src = MassiveDataSource("k", cache, poll_interval=60, client=FakeClient([("AAPL", 190.55)]))
        await src.start(["AAPL"])
        update = cache.get("AAPL")
        assert update.session_open == 188.55
        assert update.day_change_percent == round((190.55 - 188.55) / 188.55 * 100, 4)
        await src.stop()

    async def test_double_start_raises(self):
        src = MassiveDataSource("k", PriceCache(), poll_interval=60, client=FakeClient())
        await src.start(["AAPL"])
        with pytest.raises(RuntimeError):
            await src.start(["AAPL"])
        await src.stop()

    async def test_unchanged_snapshot_does_not_bump_version(self):
        cache = PriceCache()
        src = MassiveDataSource("k", cache, poll_interval=60, client=FakeClient([("AAPL", 190.0)]))
        src._tickers = ["AAPL"]
        await src._poll_once()
        version = cache.version
        await src._poll_once()  # identical price and timestamp (e.g. market closed)
        assert cache.version == version

    async def test_ticker_removed_mid_poll_not_resurrected(self):
        cache = PriceCache()
        client = FakeClient([("AAPL", 190.0)])
        src = MassiveDataSource("k", cache, poll_interval=60, client=client)
        src._tickers = ["AAPL"]
        client.before_return = lambda: src._tickers.remove("AAPL")
        await src._poll_once()
        assert "AAPL" not in cache

    async def test_failures_increment_and_reset(self):
        client = FakeClient([("AAPL", 190.0)], error=RuntimeError("429"))
        src = MassiveDataSource("k", PriceCache(), poll_interval=60, client=client)
        src._tickers = ["AAPL"]
        await src._poll_once()
        await src._poll_once()
        assert src._failures == 2
        client.error = None
        await src._poll_once()
        assert src._failures == 0

    async def test_missing_symbol_warned_once(self, caplog):
        client = FakeClient([("AAPL", 190.0)])
        src = MassiveDataSource("k", PriceCache(), poll_interval=60, client=client)
        src._tickers = ["AAPL", "NOPE"]
        await src._poll_once()
        await src._poll_once()
        assert sum("NOPE" in r.getMessage() for r in caplog.records) == 1

    async def test_poll_sends_copy_of_tickers(self):
        client = FakeClient()
        src = MassiveDataSource("k", PriceCache(), poll_interval=60, client=client)
        src._tickers = ["AAPL"]
        await src._poll_once()
        assert client.calls == [["AAPL"]]
        assert client.calls[0] is not src._tickers


@pytest.mark.asyncio
class TestMassiveDataSource:
    """Unit tests for MassiveDataSource with mocked API."""

    async def test_poll_updates_cache(self):
        """Test that polling updates the cache."""
        cache = PriceCache()
        source = MassiveDataSource(
            api_key="test-key",
            price_cache=cache,
            poll_interval=60.0,  # Long interval so the loop doesn't auto-poll
        )
        source._tickers = ["AAPL", "GOOGL"]
        source._client = MagicMock()  # Satisfy the _poll_once guard

        mock_snapshots = [
            _make_snapshot("AAPL", 190.50),
            _make_snapshot("GOOGL", 175.25),
        ]

        with patch.object(source, "_fetch_snapshots", return_value=mock_snapshots):
            await source._poll_once()

        assert cache.get_price("AAPL") == 190.50
        assert cache.get_price("GOOGL") == 175.25

    async def test_malformed_snapshot_skipped(self):
        """Test that malformed snapshots are skipped gracefully."""
        cache = PriceCache()
        source = MassiveDataSource(
            api_key="test-key",
            price_cache=cache,
            poll_interval=60.0,
        )
        source._tickers = ["AAPL", "BAD"]
        source._client = MagicMock()  # Satisfy the _poll_once guard

        good_snap = _make_snapshot("AAPL", 190.50)
        bad_snap = TickerSnapshot.from_dict({"ticker": "BAD"})  # No price anywhere

        with patch.object(source, "_fetch_snapshots", return_value=[good_snap, bad_snap]):
            await source._poll_once()

        # Good ticker processed, bad one skipped
        assert cache.get_price("AAPL") == 190.50
        assert cache.get_price("BAD") is None

    async def test_api_error_does_not_crash(self):
        """Test that API errors don't crash the poller."""
        cache = PriceCache()
        source = MassiveDataSource(
            api_key="test-key",
            price_cache=cache,
            poll_interval=60.0,
        )
        source._tickers = ["AAPL"]
        source._client = MagicMock()  # Satisfy the _poll_once guard

        with patch.object(source, "_fetch_snapshots", side_effect=Exception("network error")):
            await source._poll_once()  # Should not raise

        assert cache.get_price("AAPL") is None  # No update happened

    async def test_timestamp_conversion(self):
        """Test that snapshot timestamps are converted from nanoseconds to seconds."""
        cache = PriceCache()
        source = MassiveDataSource(
            api_key="test-key",
            price_cache=cache,
            poll_interval=60.0,
        )
        source._tickers = ["AAPL"]
        source._client = MagicMock()  # Satisfy the _poll_once guard

        mock_snapshots = [_make_snapshot("AAPL", 190.50)]

        with patch.object(source, "_fetch_snapshots", return_value=mock_snapshots):
            await source._poll_once()

        update = cache.get("AAPL")
        assert update is not None
        assert update.timestamp == TS_S  # Converted to seconds

    async def test_add_ticker(self):
        """Test adding a ticker."""
        cache = PriceCache()
        source = MassiveDataSource(api_key="test-key", price_cache=cache)

        await source.add_ticker("AAPL")
        assert "AAPL" in source.get_tickers()

    async def test_add_ticker_uppercase_normalization(self):
        """Test that tickers are normalized to uppercase."""
        cache = PriceCache()
        source = MassiveDataSource(api_key="test-key", price_cache=cache)

        await source.add_ticker("aapl")
        assert "AAPL" in source.get_tickers()

    async def test_add_ticker_strips_whitespace(self):
        """Test that ticker whitespace is stripped."""
        cache = PriceCache()
        source = MassiveDataSource(api_key="test-key", price_cache=cache)

        await source.add_ticker("  AAPL  ")
        assert "AAPL" in source.get_tickers()

    async def test_remove_ticker(self):
        """Test removing a ticker."""
        cache = PriceCache()
        source = MassiveDataSource(api_key="test-key", price_cache=cache)
        source._tickers = ["AAPL", "GOOGL"]
        cache.update("AAPL", 190.00)

        await source.remove_ticker("AAPL")
        assert "AAPL" not in source.get_tickers()
        assert cache.get("AAPL") is None

    async def test_get_tickers(self):
        """Test getting the list of active tickers."""
        cache = PriceCache()
        source = MassiveDataSource(api_key="test-key", price_cache=cache)
        source._tickers = ["AAPL", "GOOGL"]

        tickers = source.get_tickers()
        assert tickers == ["AAPL", "GOOGL"]

    async def test_empty_tickers_skips_poll(self):
        """Test that polling is skipped when there are no tickers."""
        cache = PriceCache()
        source = MassiveDataSource(api_key="test-key", price_cache=cache)
        source._tickers = []

        # Should not call _fetch_snapshots
        with patch.object(source, "_fetch_snapshots") as mock_fetch:
            await source._poll_once()
            mock_fetch.assert_not_called()

    async def test_stop_is_idempotent(self):
        """Test that stop() can be called multiple times."""
        cache = PriceCache()
        source = MassiveDataSource(api_key="test-key", price_cache=cache)

        await source.stop()
        await source.stop()  # Should not raise

    async def test_stop_cancels_task(self):
        """Test that stop() cancels the polling task."""
        cache = PriceCache()
        source = MassiveDataSource(api_key="test-key", price_cache=cache, poll_interval=10.0)

        # Mock the client and start
        with patch("app.market.massive_client.RESTClient"):
            with patch.object(source, "_fetch_snapshots", return_value=[]):
                await source.start(["AAPL"])

        # Verify task is running
        assert source._task is not None
        assert not source._task.done()

        # Stop and verify task is cancelled
        await source.stop()
        assert source._task is None

    async def test_start_immediate_poll(self):
        """Test that start() does an immediate poll before starting the loop."""
        cache = PriceCache()
        source = MassiveDataSource(api_key="test-key", price_cache=cache, poll_interval=60.0)

        mock_snapshots = [_make_snapshot("AAPL", 190.50)]

        with patch("app.market.massive_client.RESTClient"):
            with patch.object(source, "_fetch_snapshots", return_value=mock_snapshots):
                await source.start(["AAPL"])

        # Cache should have data immediately from the first poll
        assert cache.get_price("AAPL") == 190.50

        await source.stop()
