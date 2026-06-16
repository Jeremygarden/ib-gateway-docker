"""
conftest.py - Shared stubs for the test suite.

Installs fake ib_async into sys.modules BEFORE any test module is collected,
so data_client modules import cleanly without a live IB Gateway.

NOTE: We do NOT stub `reconnect` here because test_reconnect.py tests the
real reconnect module. test_ibkr_client.py installs its own minimal stub
via a lazy check that avoids clobbering the real module if already imported.
"""

import sys
import types
from unittest.mock import MagicMock

# ---------------------------------------------------------------------------
# 1.  ib_async stub
# ---------------------------------------------------------------------------

if "ib_async" not in sys.modules:
    mod = types.ModuleType("ib_async")

    class _FakeOption:
        """Minimal Option stub that passes isinstance() checks."""
        def __init__(self, symbol="", expiry="", strike=0.0, right="C", exchange="SMART"):
            self.symbol = symbol
            self.lastTradeDateOrContractMonth = expiry
            self.strike = strike
            self.right = right
            self.exchange = exchange
            self.conId = 0

    class _FakeStock:
        def __init__(self, symbol="", exchange="SMART", currency="USD"):
            self.symbol = symbol
            self.exchange = exchange
            self.currency = currency
            self.conId = 12345

    class _FakeContract:
        def __init__(self, *a, **kw):
            self.symbol = kw.get("symbol", "")

    class _FakeTicker:
        def __init__(self):
            self.contract = None
            self.modelGreeks = None
            self.bid = None
            self.ask = None
            self.last = None
            self.volume = None
            self.time = None
        def marketPrice(self):
            return 0.0

    mod.IB = MagicMock
    mod.Option = _FakeOption
    mod.Stock = _FakeStock
    mod.Contract = _FakeContract
    mod.Ticker = _FakeTicker
    mod.util = MagicMock()

    contract_sub = types.ModuleType("ib_async.contract")
    contract_sub.ContractDetails = MagicMock
    contract_sub.OptionChain = MagicMock

    sys.modules["ib_async"] = mod
    sys.modules["ib_async.contract"] = contract_sub

# ---------------------------------------------------------------------------
# 2.  Add data_client to sys.path
# ---------------------------------------------------------------------------
import os
_DC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data_client"))
if _DC not in sys.path:
    sys.path.insert(0, _DC)
