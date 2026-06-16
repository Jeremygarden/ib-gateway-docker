"""
test_ibkr_client.py - Unit tests for ibkr_client.py
====================================================
Tests health check, connection state, error routing, and
factory helpers without a live IBKR connection.

We patch ibkr_client's internal reconnect references at the module level
so test_reconnect.py can still import the real reconnect module.
"""

import sys
import types
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

# conftest.py has already:
#   - stubbed ib_async
#   - added data_client/ to sys.path

# ---------------------------------------------------------------------------
# Install a minimal reconnect stub under a private key, then point
# the 'reconnect' name (used by ibkr_client) at it — but only if
# test_reconnect.py hasn't already imported the real module.
#
# Strategy: create our stub under a mangled name and temporarily install it
# as 'reconnect' only during ibkr_client import, then restore whatever was
# there before.
# ---------------------------------------------------------------------------

class _FakeReconnectConfig:
    def __init__(self, base_delay=5.0, max_attempts=0, **kwargs):
        self.base_delay = base_delay
        self.max_attempts = max_attempts
        for k, v in kwargs.items():
            setattr(self, k, v)


class _FakeSubscriptionRecord:
    def __init__(self, req_id, contract, generic_tick_list="", snapshot=False):
        self.req_id = req_id
        self.contract = contract
        self.generic_tick_list = generic_tick_list
        self.snapshot = snapshot


class _FakeReconnectManager:
    def __init__(self, ib, host, port, client_id, config=None):
        self._ib = ib
        self._subscriptions = {}
        self._on_reconnect_callbacks = []

    def on_reconnect(self, cb):
        self._on_reconnect_callbacks.append(cb)

    async def start(self): pass
    async def stop(self): pass

    @property
    def tracked_subscription_count(self):
        return len(self._subscriptions)

    def track_subscription(self, record):
        self._subscriptions[record.req_id] = record


def _make_reconnect_stub():
    stub = types.ModuleType("reconnect")
    stub.ReconnectConfig = _FakeReconnectConfig
    stub.ReconnectManager = _FakeReconnectManager
    stub.SubscriptionRecord = _FakeSubscriptionRecord
    return stub


# Save original, inject stub, import ibkr_client, restore original
_original_reconnect = sys.modules.get("reconnect")
sys.modules["reconnect"] = _make_reconnect_stub()
import ibkr_client as _ibkr_module  # noqa: E402  (import after stub)
if _original_reconnect is None:
    sys.modules.pop("reconnect", None)
else:
    sys.modules["reconnect"] = _original_reconnect

from ibkr_client import (
    ClientConfig,
    HealthStatus,
    IBKRClient,
    _CRITICAL_ERRORS,
    _DATA_ERRORS,
    _INFO_CODES,
    _SESSION_ERRORS,
    create_live_client,
    create_paper_client,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_client(connected=True, server_version=176):
    """Build an IBKRClient bypassing real IB connections."""
    client = IBKRClient.__new__(IBKRClient)
    client._config = ClientConfig(host="127.0.0.1", port=4002, client_id=1)
    client._connected_at = None
    client._reconnect_count = 0
    client._account = "DU123456"

    ib = MagicMock()
    ib.isConnected = MagicMock(return_value=connected)
    ib.errorEvent = MagicMock()
    ib.errorEvent.__iadd__ = MagicMock(return_value=None)
    ib.managedAccounts = MagicMock(return_value=["DU123456"])

    if server_version is not None:
        ib.client = MagicMock()
        ib.client.serverVersion = MagicMock(return_value=server_version)
    else:
        ib.client = MagicMock()
        ib.client.serverVersion = MagicMock(side_effect=Exception("no version"))

    client._ib = ib
    client._reconnect_mgr = _FakeReconnectManager(ib, "127.0.0.1", 4002, 1,
                                                    _FakeReconnectConfig())
    return client


# ---------------------------------------------------------------------------
# ClientConfig
# ---------------------------------------------------------------------------

class TestClientConfig(unittest.TestCase):
    def test_defaults(self):
        cfg = ClientConfig()
        self.assertEqual(cfg.host, "127.0.0.1")
        self.assertEqual(cfg.port, 4002)
        self.assertEqual(cfg.client_id, 1)
        self.assertTrue(cfg.readonly)
        self.assertEqual(cfg.account, "")

    def test_post_init_creates_reconnect(self):
        cfg = ClientConfig()
        self.assertIsNotNone(cfg.reconnect)

    def test_custom_port(self):
        cfg = ClientConfig(port=4001)
        self.assertEqual(cfg.port, 4001)


# ---------------------------------------------------------------------------
# HealthStatus
# ---------------------------------------------------------------------------

class TestHealthStatus(unittest.TestCase):
    def test_connected(self):
        s = HealthStatus(
            connected=True, host="127.0.0.1", port=4002, client_id=1,
            server_version=176, account="DU123", uptime_seconds=120.0,
            reconnect_count=0, timestamp=time.time(),
        )
        self.assertTrue(s.connected)
        self.assertEqual(s.port, 4002)

    def test_disconnected(self):
        s = HealthStatus(
            connected=False, host="127.0.0.1", port=4002, client_id=1,
            server_version=None, account=None, uptime_seconds=None,
            reconnect_count=2, timestamp=0.0,
        )
        self.assertFalse(s.connected)
        self.assertIsNone(s.uptime_seconds)
        self.assertEqual(s.reconnect_count, 2)


# ---------------------------------------------------------------------------
# health_check
# ---------------------------------------------------------------------------

class TestHealthCheck(unittest.IsolatedAsyncioTestCase):
    async def test_connected_health(self):
        client = _make_client(connected=True, server_version=176)
        client._connected_at = time.time() - 30.0
        s = await client.health_check()
        self.assertTrue(s.connected)
        self.assertEqual(s.host, "127.0.0.1")
        self.assertEqual(s.port, 4002)
        self.assertEqual(s.server_version, 176)
        self.assertEqual(s.account, "DU123456")
        self.assertAlmostEqual(s.uptime_seconds, 30.0, delta=2.0)
        self.assertEqual(s.reconnect_count, 0)

    async def test_disconnected_health(self):
        client = _make_client(connected=False)
        client._connected_at = None
        s = await client.health_check()
        self.assertFalse(s.connected)
        self.assertIsNone(s.uptime_seconds)

    async def test_server_version_exception(self):
        client = _make_client(connected=True, server_version=None)
        s = await client.health_check()
        self.assertIsNone(s.server_version)

    async def test_has_timestamp(self):
        client = _make_client()
        before = time.time()
        s = await client.health_check()
        after = time.time()
        self.assertGreaterEqual(s.timestamp, before)
        self.assertLessEqual(s.timestamp, after)

    async def test_uptime_calculated(self):
        client = _make_client(connected=True)
        client._connected_at = time.time() - 100
        s = await client.health_check()
        self.assertGreater(s.uptime_seconds, 90)

    async def test_uptime_none_when_not_connected(self):
        client = _make_client(connected=False)
        client._connected_at = None
        s = await client.health_check()
        self.assertIsNone(s.uptime_seconds)


# ---------------------------------------------------------------------------
# is_connected / _require_connected
# ---------------------------------------------------------------------------

class TestConnectionState(unittest.TestCase):
    def test_is_connected_true(self):
        self.assertTrue(_make_client(connected=True).is_connected)

    def test_is_connected_false(self):
        self.assertFalse(_make_client(connected=False).is_connected)

    def test_require_connected_raises_when_disconnected(self):
        with self.assertRaises(ConnectionError):
            _make_client(connected=False)._require_connected()

    def test_require_connected_ok(self):
        _make_client(connected=True)._require_connected()


# ---------------------------------------------------------------------------
# Error code constants
# ---------------------------------------------------------------------------

class TestErrorCodeRegistry(unittest.TestCase):
    def test_session_errors_in_critical(self):
        for code in _SESSION_ERRORS:
            self.assertIn(code, _CRITICAL_ERRORS)

    def test_data_errors_in_critical(self):
        for code in _DATA_ERRORS:
            self.assertIn(code, _CRITICAL_ERRORS)

    def test_info_codes_not_session(self):
        for code in _INFO_CODES:
            self.assertNotIn(code, _SESSION_ERRORS)

    def test_info_codes_not_data(self):
        for code in _INFO_CODES:
            self.assertNotIn(code, _DATA_ERRORS)

    def test_known_session_codes(self):
        self.assertIn(1100, _SESSION_ERRORS)
        self.assertIn(504, _SESSION_ERRORS)

    def test_known_data_codes(self):
        self.assertIn(354, _DATA_ERRORS)
        self.assertIn(10197, _DATA_ERRORS)

    def test_known_info_codes(self):
        self.assertIn(2104, _INFO_CODES)
        self.assertIn(2106, _INFO_CODES)


# ---------------------------------------------------------------------------
# reconnect_count
# ---------------------------------------------------------------------------

class TestReconnectCounter(unittest.IsolatedAsyncioTestCase):
    async def test_increments(self):
        client = _make_client(connected=True)
        await client._on_reconnect()
        self.assertEqual(client._reconnect_count, 1)

    async def test_multiple(self):
        client = _make_client(connected=True)
        for _ in range(5):
            await client._on_reconnect()
        self.assertEqual(client._reconnect_count, 5)

    async def test_connected_at_updated(self):
        client = _make_client(connected=True)
        client._connected_at = None
        await client._on_reconnect()
        self.assertIsNotNone(client._connected_at)
        self.assertAlmostEqual(client._connected_at, time.time(), delta=2.0)


# ---------------------------------------------------------------------------
# ib property + factories
# ---------------------------------------------------------------------------

class TestMisc(unittest.TestCase):
    def test_ib_property(self):
        client = _make_client()
        self.assertIs(client.ib, client._ib)

    def test_factories_callable(self):
        self.assertTrue(callable(create_paper_client))
        self.assertTrue(callable(create_live_client))


if __name__ == "__main__":
    unittest.main()
