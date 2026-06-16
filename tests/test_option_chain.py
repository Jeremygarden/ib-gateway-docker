"""
test_option_chain.py - Unit tests for option_chain.py
======================================================
Tests ATM strike selection, chain helpers, and Greek extraction.
All IB/network calls are mocked; no live IBKR connection needed.
"""

import unittest
import datetime as dt
from unittest.mock import MagicMock, AsyncMock

# conftest.py stubs ib_async + adds data_client to sys.path
from option_chain import OptionChainFetcher, GreekSnapshot, ChainSpec


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_ib():
    ib = MagicMock()
    ib.qualifyContractsAsync = AsyncMock(return_value=[])
    ib.reqSecDefOptParamsAsync = AsyncMock(return_value=[])
    ib.reqMktData = MagicMock(return_value=MagicMock())
    ib.cancelMktData = MagicMock()
    return ib


def _make_ticker(symbol="AAPL", strike=150.0, right="C",
                 delta=0.5, market_price=150.0, has_greeks=True):
    ticker = MagicMock()
    contract = MagicMock()
    contract.symbol = symbol
    contract.strike = strike
    contract.right = right
    contract.lastTradeDateOrContractMonth = "20240119"
    ticker.contract = contract

    if has_greeks:
        greeks = MagicMock()
        greeks.delta = delta
        greeks.gamma = 0.01
        greeks.theta = -0.05
        greeks.vega = 0.10
        greeks.impliedVol = 0.25
        greeks.undPrice = market_price
        ticker.modelGreeks = greeks
    else:
        ticker.modelGreeks = None

    ticker.bid = 5.0
    ticker.ask = 5.10
    ticker.last = 5.05
    ticker.volume = 1000
    ticker.time = dt.datetime(2024, 1, 10, 10, 0, 0)
    return ticker


# ---------------------------------------------------------------------------
# _select_atm_strikes
# ---------------------------------------------------------------------------

class TestSelectATMStrikes(unittest.TestCase):
    def setUp(self):
        self.fetcher = OptionChainFetcher(_make_ib())

    def test_basic_selection(self):
        strikes = [100.0, 105.0, 110.0, 115.0, 120.0, 125.0, 130.0]
        result = self.fetcher._select_atm_strikes(strikes, underlying_price=115.0, radius=2)
        self.assertIn(115.0, result)
        self.assertEqual(len(result), 5)

    def test_at_lower_bound(self):
        strikes = [100.0, 110.0, 120.0, 130.0]
        result = self.fetcher._select_atm_strikes(strikes, underlying_price=99.0, radius=1)
        self.assertEqual(result, [100.0, 110.0])

    def test_at_upper_bound(self):
        strikes = [100.0, 110.0, 120.0, 130.0]
        result = self.fetcher._select_atm_strikes(strikes, underlying_price=135.0, radius=1)
        self.assertEqual(result, [120.0, 130.0])

    def test_empty_returns_empty(self):
        result = self.fetcher._select_atm_strikes([], underlying_price=100.0, radius=3)
        self.assertEqual(result, [])

    def test_single_strike(self):
        result = self.fetcher._select_atm_strikes([100.0], underlying_price=95.0, radius=5)
        self.assertEqual(result, [100.0])

    def test_radius_zero_returns_single(self):
        strikes = [90.0, 95.0, 100.0, 105.0, 110.0]
        result = self.fetcher._select_atm_strikes(strikes, underlying_price=100.0, radius=0)
        self.assertEqual(result, [100.0])

    def test_radius_larger_than_list(self):
        strikes = [90.0, 100.0, 110.0]
        result = self.fetcher._select_atm_strikes(strikes, underlying_price=100.0, radius=10)
        self.assertEqual(result, [90.0, 100.0, 110.0])

    def test_result_subset_of_all_strikes(self):
        strikes = [i * 5.0 for i in range(20)]
        result = self.fetcher._select_atm_strikes(strikes, underlying_price=50.0, radius=3)
        for s in result:
            self.assertIn(s, strikes)

    def test_price_between_strikes_picks_closest(self):
        strikes = [100.0, 105.0, 110.0, 115.0]
        result = self.fetcher._select_atm_strikes(strikes, underlying_price=102.0, radius=1)
        # closest to 102 is 100; lo=0, hi=2 → [100, 105]
        self.assertIn(100.0, result)


# ---------------------------------------------------------------------------
# _nearest_expiry
# ---------------------------------------------------------------------------

class TestNearestExpiry(unittest.TestCase):
    def setUp(self):
        self.fetcher = OptionChainFetcher(_make_ib())

    def test_returns_an_expiry_from_list(self):
        expirations = ["20240119", "20240216", "20240315"]
        result = self.fetcher._nearest_expiry(expirations)
        self.assertIn(result, expirations)

    def test_single_expiry(self):
        result = self.fetcher._nearest_expiry(["20991231"])
        self.assertEqual(result, "20991231")

    def test_all_past_returns_min(self):
        past = ["20000101", "20000201", "20000301"]
        result = self.fetcher._nearest_expiry(past)
        self.assertEqual(result, "20000101")

    def test_future_expiry_preferred_over_past(self):
        past = "20000101"
        future = "20991231"
        result = self.fetcher._nearest_expiry([past, future])
        self.assertEqual(result, future)


# ---------------------------------------------------------------------------
# _trim_to_slot_limit
# ---------------------------------------------------------------------------

class TestTrimToSlotLimit(unittest.TestCase):
    def setUp(self):
        self.fetcher = OptionChainFetcher(_make_ib())

    def _opt(self, strike):
        opt = MagicMock()
        opt.strike = strike
        return opt

    def test_trims_to_max_slots(self):
        contracts = [self._opt(s) for s in [90, 95, 100, 105, 110, 115, 120]]
        result = self.fetcher._trim_to_slot_limit(contracts, underlying_price=100.0, max_slots=3)
        self.assertEqual(len(result), 3)

    def test_picks_atm_nearest_first(self):
        contracts = [self._opt(s) for s in [80, 90, 100, 110, 120]]
        result = self.fetcher._trim_to_slot_limit(contracts, underlying_price=100.0, max_slots=1)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].strike, 100)

    def test_max_slots_zero_returns_empty(self):
        result = self.fetcher._trim_to_slot_limit(
            [self._opt(s) for s in [100, 105, 110]], underlying_price=100.0, max_slots=0
        )
        self.assertEqual(result, [])

    def test_empty_contracts_returns_empty(self):
        result = self.fetcher._trim_to_slot_limit([], underlying_price=100.0, max_slots=5)
        self.assertEqual(result, [])

    def test_within_limit_no_trimming(self):
        contracts = [self._opt(s) for s in [100, 105]]
        result = self.fetcher._trim_to_slot_limit(contracts, underlying_price=100.0, max_slots=10)
        self.assertEqual(len(result), 2)


# ---------------------------------------------------------------------------
# extract_greeks
# ---------------------------------------------------------------------------

class TestExtractGreeks(unittest.TestCase):
    def setUp(self):
        self.fetcher = OptionChainFetcher(_make_ib())

    def test_returns_none_no_contract(self):
        ticker = MagicMock()
        ticker.contract = None
        self.assertIsNone(self.fetcher.extract_greeks(ticker))

    def test_returns_none_no_strike_attr(self):
        ticker = MagicMock()
        ticker.contract = MagicMock(spec=[])  # no attrs
        self.assertIsNone(self.fetcher.extract_greeks(ticker))

    def test_returns_none_no_model_greeks(self):
        ticker = _make_ticker(has_greeks=False)
        self.assertIsNone(self.fetcher.extract_greeks(ticker))

    def test_returns_greek_snapshot(self):
        ticker = _make_ticker()
        result = self.fetcher.extract_greeks(ticker)
        self.assertIsNotNone(result)
        self.assertIsInstance(result, GreekSnapshot)

    def test_snapshot_fields_correct(self):
        ticker = _make_ticker(symbol="SPY", strike=430.0, right="P",
                               delta=-0.4, market_price=435.0)
        result = self.fetcher.extract_greeks(ticker)
        self.assertEqual(result.symbol, "SPY")
        self.assertEqual(result.strike, 430.0)
        self.assertEqual(result.right, "P")
        self.assertAlmostEqual(result.delta, -0.4)
        self.assertAlmostEqual(result.impl_vol, 0.25)
        self.assertEqual(result.underlying_price, 435.0)

    def test_snapshot_bid_ask(self):
        ticker = _make_ticker()
        result = self.fetcher.extract_greeks(ticker)
        self.assertEqual(result.bid, 5.0)
        self.assertEqual(result.ask, 5.10)


# ---------------------------------------------------------------------------
# Subscription count tracking
# ---------------------------------------------------------------------------

class TestSubscriptionCounting(unittest.TestCase):
    def test_initial_count_zero(self):
        fetcher = OptionChainFetcher(_make_ib())
        self.assertEqual(fetcher._subscription_count, 0)

    def test_max_option_subs(self):
        from option_chain import IB_MAX_TICKERS, UNDERLYING_SLOTS_RESERVED
        fetcher = OptionChainFetcher(_make_ib())
        self.assertEqual(fetcher._max_option_subs, IB_MAX_TICKERS - UNDERLYING_SLOTS_RESERVED)


# ---------------------------------------------------------------------------
# GreekSnapshot dataclass
# ---------------------------------------------------------------------------

class TestGreekSnapshot(unittest.TestCase):
    def test_minimal_creation(self):
        snap = GreekSnapshot(symbol="AAPL", expiration="20240119", strike=150.0, right="C")
        self.assertEqual(snap.symbol, "AAPL")
        self.assertIsNone(snap.delta)

    def test_full_creation(self):
        snap = GreekSnapshot(
            symbol="SPY", expiration="20240119", strike=430.0, right="P",
            delta=-0.45, gamma=0.02, theta=-0.03, vega=0.12, impl_vol=0.18,
        )
        self.assertEqual(snap.delta, -0.45)
        self.assertEqual(snap.vega, 0.12)

    def test_default_none_fields(self):
        snap = GreekSnapshot(symbol="X", expiration="20240101", strike=100.0, right="C")
        self.assertIsNone(snap.bid)
        self.assertIsNone(snap.ask)
        self.assertIsNone(snap.delta)


# ---------------------------------------------------------------------------
# ChainSpec dataclass
# ---------------------------------------------------------------------------

class TestChainSpec(unittest.TestCase):
    def test_defaults(self):
        spec = ChainSpec(underlying_symbol="AAPL")
        self.assertEqual(spec.exchange, "SMART")
        self.assertEqual(spec.currency, "USD")
        self.assertIsNone(spec.expiration)
        self.assertEqual(spec.strike_radius, 5)


if __name__ == "__main__":
    unittest.main()
