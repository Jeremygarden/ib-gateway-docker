"""
test_greeks_watchdog.py - Unit tests for greeks_watchdog.py
=============================================================
Tests watchdog scan/resubscribe cycle, stats, lifecycle, and
context manager. All IB calls are mocked.
"""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

# conftest.py stubs ib_async + adds data_client to sys.path
from greeks_watchdog import GreeksWatchdog


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_option_ticker(has_greeks=True):
    from ib_async import Option
    ticker = MagicMock()
    contract = Option()
    contract.symbol = "AAPL"
    contract.lastTradeDateOrContractMonth = "20240119"
    contract.strike = 150.0
    contract.right = "C"
    ticker.contract = contract
    ticker.modelGreeks = MagicMock() if has_greeks else None
    return ticker


def _make_stock_ticker():
    ticker = MagicMock()
    # Use a plain MagicMock for contract (not an Option subclass)
    ticker.contract = MagicMock(spec=[])
    ticker.modelGreeks = None
    return ticker


def _make_client(connected=True, tickers=None):
    client = MagicMock()
    ib = MagicMock()
    ib.isConnected = MagicMock(return_value=connected)
    ib.tickers = MagicMock(return_value=list(tickers or []))
    ib.cancelMktData = MagicMock()
    ib.reqMktData = MagicMock(return_value=MagicMock())
    client.ib = ib
    return client


# ---------------------------------------------------------------------------
# Initial state / stats
# ---------------------------------------------------------------------------

class TestGreeksWatchdogStats(unittest.TestCase):
    def test_initial_stats(self):
        wd = GreeksWatchdog(_make_client(), interval_seconds=30)
        stats = wd.stats
        self.assertEqual(stats["check_count"], 0)
        self.assertEqual(stats["resubscribe_count"], 0)
        self.assertEqual(stats["interval_seconds"], 30)
        self.assertFalse(stats["running"])

    def test_not_running_before_start(self):
        wd = GreeksWatchdog(_make_client())
        self.assertFalse(wd.stats["running"])

    def test_interval_stored(self):
        wd = GreeksWatchdog(_make_client(), interval_seconds=90)
        self.assertEqual(wd._interval, 90)

    def test_resubscribe_delay_stored(self):
        wd = GreeksWatchdog(_make_client(), resubscribe_delay=0.5)
        self.assertEqual(wd._resubscribe_delay, 0.5)


# ---------------------------------------------------------------------------
# _check_greeks - disconnected
# ---------------------------------------------------------------------------

class TestCheckGreeksDisconnected(unittest.IsolatedAsyncioTestCase):
    async def test_skips_when_disconnected(self):
        client = _make_client(connected=False)
        wd = GreeksWatchdog(client)
        await wd._check_greeks()
        client.ib.cancelMktData.assert_not_called()
        client.ib.reqMktData.assert_not_called()
        self.assertEqual(wd._check_count, 1)
        self.assertEqual(wd._resubscribe_count, 0)


# ---------------------------------------------------------------------------
# _check_greeks - all greeks OK
# ---------------------------------------------------------------------------

class TestCheckGreeksAllOK(unittest.IsolatedAsyncioTestCase):
    async def test_no_resubscribe_when_greeks_present(self):
        tickers = [_make_option_ticker(has_greeks=True) for _ in range(3)]
        client = _make_client(connected=True, tickers=tickers)
        wd = GreeksWatchdog(client)
        await wd._check_greeks()
        client.ib.cancelMktData.assert_not_called()
        client.ib.reqMktData.assert_not_called()
        self.assertEqual(wd._resubscribe_count, 0)
        self.assertEqual(wd._check_count, 1)

    async def test_stock_tickers_ignored(self):
        stock_tickers = [_make_stock_ticker() for _ in range(3)]
        client = _make_client(connected=True, tickers=stock_tickers)
        wd = GreeksWatchdog(client)
        await wd._check_greeks()
        client.ib.reqMktData.assert_not_called()


# ---------------------------------------------------------------------------
# _check_greeks - stale greeks
# ---------------------------------------------------------------------------

class TestCheckGreeksBadTickers(unittest.IsolatedAsyncioTestCase):
    async def test_resubscribes_on_none_greeks(self):
        bad = _make_option_ticker(has_greeks=False)
        client = _make_client(connected=True, tickers=[bad])
        wd = GreeksWatchdog(client, resubscribe_delay=0.0)

        with patch("greeks_watchdog.asyncio.sleep", new=AsyncMock()):
            await wd._check_greeks()

        client.ib.cancelMktData.assert_called_once_with(bad.contract)
        client.ib.reqMktData.assert_called_once()
        self.assertEqual(wd._resubscribe_count, 1)

    async def test_resubscribes_multiple_bad_tickers(self):
        bads = [_make_option_ticker(has_greeks=False) for _ in range(4)]
        client = _make_client(connected=True, tickers=bads)
        wd = GreeksWatchdog(client, resubscribe_delay=0.0)

        with patch("greeks_watchdog.asyncio.sleep", new=AsyncMock()):
            await wd._check_greeks()

        self.assertEqual(client.ib.cancelMktData.call_count, 4)
        self.assertEqual(client.ib.reqMktData.call_count, 4)
        self.assertEqual(wd._resubscribe_count, 4)

    async def test_only_bad_tickers_resubscribed(self):
        good = _make_option_ticker(has_greeks=True)
        bad = _make_option_ticker(has_greeks=False)
        client = _make_client(connected=True, tickers=[good, bad])
        wd = GreeksWatchdog(client, resubscribe_delay=0.0)

        with patch("greeks_watchdog.asyncio.sleep", new=AsyncMock()):
            await wd._check_greeks()

        self.assertEqual(client.ib.cancelMktData.call_count, 1)
        self.assertEqual(wd._resubscribe_count, 1)

    async def test_resubscribe_uses_greeks_tick_list(self):
        bad = _make_option_ticker(has_greeks=False)
        client = _make_client(connected=True, tickers=[bad])
        wd = GreeksWatchdog(client, resubscribe_delay=0.0)

        with patch("greeks_watchdog.asyncio.sleep", new=AsyncMock()):
            await wd._check_greeks()

        args, _ = client.ib.reqMktData.call_args
        tick_list = args[1] if len(args) > 1 else ""
        self.assertIn("100", tick_list)
        self.assertIn("101", tick_list)

    async def test_cancel_exception_handled_gracefully(self):
        bad = _make_option_ticker(has_greeks=False)
        client = _make_client(connected=True, tickers=[bad])
        client.ib.cancelMktData = MagicMock(side_effect=Exception("cancel failed"))
        wd = GreeksWatchdog(client, resubscribe_delay=0.0)

        with patch("greeks_watchdog.asyncio.sleep", new=AsyncMock()):
            await wd._check_greeks()  # should not raise

        self.assertEqual(wd._resubscribe_count, 0)  # failed

    async def test_check_count_increments(self):
        client = _make_client(connected=True, tickers=[])
        wd = GreeksWatchdog(client)
        for i in range(1, 5):
            await wd._check_greeks()
            self.assertEqual(wd._check_count, i)


# ---------------------------------------------------------------------------
# start / stop
# ---------------------------------------------------------------------------

class TestWatchdogLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_start_creates_running_task(self):
        wd = GreeksWatchdog(_make_client(), interval_seconds=1000)
        await wd.start()
        self.assertIsNotNone(wd._task)
        self.assertFalse(wd._task.done())
        self.assertTrue(wd.stats["running"])
        await wd.stop()

    async def test_stop_cancels_task(self):
        wd = GreeksWatchdog(_make_client(), interval_seconds=1000)
        await wd.start()
        await wd.stop()
        self.assertTrue(wd._task.done())
        self.assertFalse(wd.stats["running"])

    async def test_double_start_is_safe(self):
        wd = GreeksWatchdog(_make_client(), interval_seconds=1000)
        await wd.start()
        task1 = wd._task
        await wd.start()  # no-op
        self.assertIs(wd._task, task1)
        await wd.stop()

    async def test_stop_without_start_is_safe(self):
        wd = GreeksWatchdog(_make_client())
        await wd.stop()  # should not raise

    async def test_running_false_after_stop(self):
        wd = GreeksWatchdog(_make_client(), interval_seconds=1000)
        await wd.start()
        await wd.stop()
        self.assertFalse(wd.stats["running"])


# ---------------------------------------------------------------------------
# Context manager
# ---------------------------------------------------------------------------

class TestWatchdogContextManager(unittest.IsolatedAsyncioTestCase):
    async def test_starts_and_stops(self):
        wd = GreeksWatchdog(_make_client(), interval_seconds=1000)
        async with wd:
            self.assertTrue(wd.stats["running"])
        self.assertFalse(wd.stats["running"])

    async def test_stops_on_exception(self):
        wd = GreeksWatchdog(_make_client(), interval_seconds=1000)
        try:
            async with wd:
                raise ValueError("test")
        except ValueError:
            pass
        self.assertFalse(wd.stats["running"])


# ---------------------------------------------------------------------------
# Watch loop integration smoke
# ---------------------------------------------------------------------------

class TestWatchLoop(unittest.IsolatedAsyncioTestCase):
    async def test_loop_calls_check(self):
        wd = GreeksWatchdog(_make_client(connected=True, tickers=[]),
                            interval_seconds=0.01)
        await wd.start()
        await asyncio.sleep(0.05)
        await wd.stop()
        self.assertGreaterEqual(wd._check_count, 1)

    async def test_loop_survives_check_exception(self):
        wd = GreeksWatchdog(_make_client(connected=True, tickers=[]),
                            interval_seconds=0.01)
        call_count = [0]
        original = wd._check_greeks

        async def raising_check():
            call_count[0] += 1
            if call_count[0] == 1:
                raise RuntimeError("oops")
            await original()

        wd._check_greeks = raising_check
        await wd.start()
        await asyncio.sleep(0.05)
        await wd.stop()
        self.assertGreaterEqual(call_count[0], 2)


if __name__ == "__main__":
    unittest.main()
