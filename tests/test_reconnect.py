"""
test_reconnect.py - Unit tests for reconnect.py
================================================
Tests backoff computation, subscription tracking, and
state management without requiring a live IBKR connection.
"""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

# conftest.py stubs ib_async + adds data_client to sys.path before this runs
from reconnect import (
    ConnectionState,
    ReconnectConfig,
    ReconnectManager,
    SubscriptionRecord,
    _is_ibkr_maintenance_window,
    compute_backoff_delay,
)


# ---------------------------------------------------------------------------
# compute_backoff_delay
# ---------------------------------------------------------------------------

class TestComputeBackoffDelay(unittest.TestCase):

    def test_first_attempt_equals_base_delay_no_jitter(self):
        delay = compute_backoff_delay(1, base_delay=5.0, jitter_factor=0.0)
        self.assertAlmostEqual(delay, 5.0)

    def test_exponential_growth(self):
        d1 = compute_backoff_delay(1, base_delay=5.0, backoff_factor=2.0, jitter_factor=0.0)
        d2 = compute_backoff_delay(2, base_delay=5.0, backoff_factor=2.0, jitter_factor=0.0)
        d3 = compute_backoff_delay(3, base_delay=5.0, backoff_factor=2.0, jitter_factor=0.0)
        self.assertAlmostEqual(d1, 5.0)
        self.assertAlmostEqual(d2, 10.0)
        self.assertAlmostEqual(d3, 20.0)

    def test_delay_capped_at_max(self):
        delay = compute_backoff_delay(10, base_delay=5.0, max_delay=60.0, jitter_factor=0.0)
        self.assertLessEqual(delay, 60.0)

    def test_jitter_adds_non_negative_amount(self):
        no_jitter = compute_backoff_delay(2, base_delay=5.0, jitter_factor=0.0)
        for _ in range(20):
            with_jitter = compute_backoff_delay(2, base_delay=5.0, jitter_factor=0.3)
            self.assertGreaterEqual(with_jitter, no_jitter)

    def test_jitter_stays_within_expected_range(self):
        # max jitter for attempt 2 = 10 * 0.5 = 5 => delay in [10, 15]
        for _ in range(20):
            delay = compute_backoff_delay(
                2, base_delay=5.0, backoff_factor=2.0, max_delay=60.0, jitter_factor=0.5
            )
            self.assertGreaterEqual(delay, 10.0)
            self.assertLessEqual(delay, 15.0)

    def test_large_attempt_capped(self):
        delay = compute_backoff_delay(100, base_delay=5.0, max_delay=60.0, jitter_factor=0.0)
        self.assertAlmostEqual(delay, 60.0)


# ---------------------------------------------------------------------------
# _is_ibkr_maintenance_window
# ---------------------------------------------------------------------------

class TestMaintenanceWindow(unittest.TestCase):

    def test_returns_bool(self):
        result = _is_ibkr_maintenance_window()
        self.assertIsInstance(result, bool)

    def test_outside_window_noon_et(self):
        import datetime
        # ET 12:00 = UTC 17:00 (UTC-5 approximation)
        with patch("reconnect._HAS_PYTZ", False), \
             patch("reconnect.datetime") as mock_dt:
            mock_dt.datetime.utcnow.return_value = datetime.datetime(2024, 1, 1, 17, 0, 0)
            mock_dt.timedelta = datetime.timedelta
            mock_dt.time = datetime.time
            result = _is_ibkr_maintenance_window()
        self.assertFalse(result)

    def test_inside_window_midnight_et(self):
        import datetime
        # ET 00:10 = UTC 05:10 (UTC-5)
        with patch("reconnect._HAS_PYTZ", False), \
             patch("reconnect.datetime") as mock_dt:
            mock_dt.datetime.utcnow.return_value = datetime.datetime(2024, 1, 1, 5, 10, 0)
            mock_dt.timedelta = datetime.timedelta
            mock_dt.time = datetime.time
            result = _is_ibkr_maintenance_window()
        self.assertTrue(result)

    def test_inside_window_23_50_et(self):
        import datetime
        # ET 23:50 = UTC 04:50 (next day, UTC-5)
        # For the no-pytz path: UTC=04:50, ET_approx = 04:50 - 5h = 23:50 (prev day)
        # Actually UTC 04:50 - 5h = -0:10 which wraps, so let's use UTC 28:50 equiv:
        # Simpler: ET 23:50 using UTC-5 approx means UTC = 23:50+5 = 04:50 next day.
        # datetime.datetime(2024,1,2,4,50) - 5h = datetime(2024,1,2,23,50) => .time() = 23:50
        with patch("reconnect._HAS_PYTZ", False), \
             patch("reconnect.datetime") as mock_dt:
            mock_dt.datetime.utcnow.return_value = datetime.datetime(2024, 1, 2, 4, 50, 0)
            mock_dt.timedelta = datetime.timedelta
            mock_dt.time = datetime.time
            result = _is_ibkr_maintenance_window()
        self.assertTrue(result)

    def test_boundary_23_44_outside(self):
        import datetime
        # ET 23:44 = UTC 04:44 → outside window (window starts at 23:45)
        with patch("reconnect._HAS_PYTZ", False), \
             patch("reconnect.datetime") as mock_dt:
            mock_dt.datetime.utcnow.return_value = datetime.datetime(2024, 1, 2, 4, 44, 0)
            mock_dt.timedelta = datetime.timedelta
            mock_dt.time = datetime.time
            result = _is_ibkr_maintenance_window()
        self.assertFalse(result)


# ---------------------------------------------------------------------------
# ReconnectConfig
# ---------------------------------------------------------------------------

class TestReconnectConfig(unittest.TestCase):
    def test_defaults(self):
        cfg = ReconnectConfig()
        self.assertEqual(cfg.base_delay, 5.0)
        self.assertEqual(cfg.max_delay, 60.0)
        self.assertEqual(cfg.backoff_factor, 2.0)
        self.assertEqual(cfg.jitter_factor, 0.3)
        self.assertEqual(cfg.max_attempts, 0)
        self.assertEqual(cfg.connect_timeout, 30.0)

    def test_custom_values(self):
        cfg = ReconnectConfig(base_delay=1.0, max_delay=10.0, max_attempts=5)
        self.assertEqual(cfg.base_delay, 1.0)
        self.assertEqual(cfg.max_delay, 10.0)
        self.assertEqual(cfg.max_attempts, 5)


# ---------------------------------------------------------------------------
# SubscriptionRecord
# ---------------------------------------------------------------------------

class TestSubscriptionRecord(unittest.TestCase):
    def test_creation(self):
        contract = MagicMock()
        contract.symbol = "AAPL"
        rec = SubscriptionRecord(req_id=1, contract=contract)
        self.assertEqual(rec.req_id, 1)
        self.assertEqual(rec.contract.symbol, "AAPL")
        self.assertEqual(rec.generic_tick_list, "")
        self.assertFalse(rec.snapshot)

    def test_subscribed_at_set(self):
        import time
        contract = MagicMock()
        rec = SubscriptionRecord(req_id=2, contract=contract)
        self.assertAlmostEqual(rec.subscribed_at, time.time(), delta=2.0)


# ---------------------------------------------------------------------------
# ReconnectManager - subscription tracking
# ---------------------------------------------------------------------------

def _make_manager(config=None):
    ib = MagicMock()
    ib.disconnectedEvent = MagicMock()
    ib.disconnectedEvent.__iadd__ = MagicMock(return_value=None)
    manager = ReconnectManager(ib, host="127.0.0.1", port=4002, client_id=1,
                               config=config or ReconnectConfig())
    return manager, ib


def _make_record(req_id, symbol="AAPL"):
    contract = MagicMock()
    contract.symbol = symbol
    return SubscriptionRecord(req_id=req_id, contract=contract)


class TestReconnectManagerSubscriptions(unittest.TestCase):

    def test_track_subscription(self):
        manager, _ = _make_manager()
        manager.track_subscription(_make_record(1))
        self.assertEqual(manager.tracked_subscription_count, 1)

    def test_track_multiple(self):
        manager, _ = _make_manager()
        for i in range(5):
            manager.track_subscription(_make_record(i, f"SYM{i}"))
        self.assertEqual(manager.tracked_subscription_count, 5)

    def test_untrack_subscription(self):
        manager, _ = _make_manager()
        manager.track_subscription(_make_record(1))
        manager.track_subscription(_make_record(2))
        manager.untrack_subscription(1)
        self.assertEqual(manager.tracked_subscription_count, 1)

    def test_untrack_nonexistent_is_noop(self):
        manager, _ = _make_manager()
        manager.untrack_subscription(999)  # should not raise
        self.assertEqual(manager.tracked_subscription_count, 0)

    def test_clear_subscriptions(self):
        manager, _ = _make_manager()
        for i in range(3):
            manager.track_subscription(_make_record(i))
        manager.clear_subscriptions()
        self.assertEqual(manager.tracked_subscription_count, 0)

    def test_initial_state_is_disconnected(self):
        manager, _ = _make_manager()
        self.assertEqual(manager.state, ConnectionState.DISCONNECTED)

    def test_is_connected_false_initially(self):
        manager, _ = _make_manager()
        self.assertFalse(manager.is_connected)

    def test_on_connect_registration(self):
        manager, _ = _make_manager()
        cb = AsyncMock()
        manager.on_connect(cb)
        self.assertIn(cb, manager._on_connect_callbacks)

    def test_on_disconnect_registration(self):
        manager, _ = _make_manager()
        cb = AsyncMock()
        manager.on_disconnect(cb)
        self.assertIn(cb, manager._on_disconnect_callbacks)

    def test_on_reconnect_registration(self):
        manager, _ = _make_manager()
        cb = AsyncMock()
        manager.on_reconnect(cb)
        self.assertIn(cb, manager._on_reconnect_callbacks)


# ---------------------------------------------------------------------------
# ReconnectManager - async behaviour
# ---------------------------------------------------------------------------

class TestReconnectManagerAsync(unittest.IsolatedAsyncioTestCase):

    def _make(self, config=None):
        ib = MagicMock()
        ib.disconnectedEvent = MagicMock()
        ib.disconnectedEvent.__iadd__ = MagicMock(return_value=None)
        ib.isConnected = MagicMock(return_value=True)
        ib.connectAsync = AsyncMock()
        ib.cancelMktData = MagicMock()
        ib.reqMktData = MagicMock()
        ib.disconnect = MagicMock()
        manager = ReconnectManager(ib, host="127.0.0.1", port=4002, client_id=1,
                                   config=config or ReconnectConfig())
        return manager, ib

    async def test_fire_async_callbacks(self):
        manager, _ = self._make()
        called = []
        async def cb(): called.append(True)
        await manager._fire_callbacks([cb])
        self.assertEqual(len(called), 1)

    async def test_fire_sync_callbacks(self):
        manager, _ = self._make()
        called = []
        def cb(): called.append(True)
        await manager._fire_callbacks([cb])
        self.assertEqual(len(called), 1)

    async def test_fire_callbacks_handles_exception(self):
        manager, _ = self._make()
        async def bad_cb(): raise ValueError("boom")
        await manager._fire_callbacks([bad_cb])  # should not raise

    async def test_connect_sets_state_connected(self):
        manager, ib = self._make()
        ib.connectAsync = AsyncMock()
        await manager._connect()
        self.assertEqual(manager.state, ConnectionState.CONNECTED)

    async def test_connect_timeout_raises(self):
        manager, ib = self._make(config=ReconnectConfig(connect_timeout=0.001))
        ib.connectAsync = AsyncMock(side_effect=asyncio.TimeoutError())
        with self.assertRaises(ConnectionError):
            await manager._connect()
        self.assertEqual(manager.state, ConnectionState.DISCONNECTED)

    async def test_connect_exception_raises(self):
        manager, ib = self._make()
        ib.connectAsync = AsyncMock(side_effect=OSError("refused"))
        with self.assertRaises(ConnectionError):
            await manager._connect()
        self.assertEqual(manager.state, ConnectionState.DISCONNECTED)

    async def test_resubscribe_calls_reqMktData(self):
        manager, ib = self._make()
        contract = MagicMock()
        contract.symbol = "AAPL"
        manager.track_subscription(SubscriptionRecord(req_id=10, contract=contract))
        await manager._resubscribe_all()
        ib.reqMktData.assert_called_once()

    async def test_resubscribe_empty_is_noop(self):
        manager, ib = self._make()
        await manager._resubscribe_all()
        ib.reqMktData.assert_not_called()

    async def test_stop_disconnects(self):
        manager, ib = self._make()
        manager._state = ConnectionState.CONNECTED
        await manager.stop()
        ib.disconnect.assert_called_once()
        self.assertEqual(manager.state, ConnectionState.DISCONNECTED)

    async def test_reconnect_loop_gives_up_at_max_attempts(self):
        manager, ib = self._make(
            config=ReconnectConfig(base_delay=0.001, max_attempts=2, jitter_factor=0.0)
        )
        manager._state = ConnectionState.RECONNECTING
        ib.connectAsync = AsyncMock(side_effect=OSError("no gateway"))

        with patch("reconnect._is_ibkr_maintenance_window", return_value=False), \
             patch("reconnect.asyncio.sleep", new=AsyncMock()):
            await manager._reconnect_loop()

        self.assertEqual(manager.state, ConnectionState.DISCONNECTED)

    async def test_reconnect_loop_succeeds_on_retry(self):
        manager, ib = self._make(
            config=ReconnectConfig(base_delay=0.001, jitter_factor=0.0)
        )
        manager._state = ConnectionState.RECONNECTING

        call_count = [0]

        async def flaky_connect(*args, **kwargs):
            call_count[0] += 1
            if call_count[0] < 2:
                raise OSError("first fail")
            manager._state = ConnectionState.CONNECTED
            manager._attempt_count = 0

        ib.connectAsync = AsyncMock(side_effect=flaky_connect)
        reconnect_cb = AsyncMock()
        manager.on_reconnect(reconnect_cb)

        with patch("reconnect._is_ibkr_maintenance_window", return_value=False), \
             patch("reconnect.asyncio.sleep", new=AsyncMock()):
            await manager._reconnect_loop()

        reconnect_cb.assert_called_once()
        self.assertEqual(call_count[0], 2)


if __name__ == "__main__":
    unittest.main()
