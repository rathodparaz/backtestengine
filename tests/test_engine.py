"""End-to-end engine tests: loop ordering, accounting, and product-type rules."""
import numpy as np
import pandas as pd

from backtester.engine import BacktestEngine
from backtester.strategy import Strategy
from backtester.models import Signal, Context


def _flat_df(price=100.0, n=5):
    idx = pd.date_range("2024-01-01", periods=n, freq="D", tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price, "low": price, "close": price, "volume": 1_000_000.0},
        index=idx,
    )


class BuyAndHold(Strategy):
    def on_bar(self, ctx: Context):
        for s in ctx.historical_data:
            pos = ctx.positions.get(s)
            if (pos.quantity if pos else 0) == 0:
                return [Signal(symbol=s, target_weight=1.0)]
        return []


class AlwaysShort(Strategy):
    def on_bar(self, ctx: Context):
        return [Signal(symbol=s, target_shares=-100) for s in ctx.historical_data]


def test_fill_then_mark_no_equity_lag():
    """A position bought at bar t's open must be reflected in bar t's equity snapshot."""
    df = _flat_df(price=100.0, n=5)
    eng = BacktestEngine(["X"], {"X": df}, BuyAndHold(), initial_capital=100000.0,
                         slippage_bps=0.0, commission_model="zero",
                         product_type="EQUITY_DELIVERY")
    res = eng.run()
    eq = res["equity_curve"]
    # Bar 0: no position yet -> all cash.
    assert abs(eq[0]["positions_value"]) < 1e-6
    assert abs(eq[0]["cash"] - 100000.0) < 1e-6
    # Bar 1: order filled at open; equity snapshot already includes the position.
    assert abs(eq[1]["positions_value"] - 100000.0) < 1e-6
    assert abs(eq[1]["cash"]) < 1e-6
    # Flat price + zero cost => equity preserved exactly.
    assert abs(eq[-1]["equity"] - 100000.0) < 1e-6


def test_delivery_blocks_shorting():
    df = _flat_df(price=100.0, n=5)
    eng = BacktestEngine(["X"], {"X": df}, AlwaysShort(), initial_capital=100000.0,
                         slippage_bps=0.0, commission_model="zero",
                         product_type="EQUITY_DELIVERY")
    res = eng.run()
    # No short position should ever open under delivery; no completed (short) trades.
    assert res["metrics"]["n_trades"] == 0
    for e in res["equity_curve"]:
        assert e["positions_value"] >= -1e-9


def test_intraday_allows_shorting():
    df = _flat_df(price=100.0, n=5)
    eng = BacktestEngine(["X"], {"X": df}, AlwaysShort(), initial_capital=100000.0,
                         slippage_bps=0.0, commission_model="zero",
                         product_type="EQUITY_INTRADAY")
    res = eng.run()
    # A short position should be established (negative positions value at some bar).
    assert any(e["positions_value"] < -1e-6 for e in res["equity_curve"])


def test_costs_reduce_returns():
    """With the India cost stack, a round-trip must cost money vs the zero model."""
    rng = np.random.default_rng(1)
    price = np.maximum(100 + np.cumsum(rng.normal(0.0, 0.5, size=30)), 5.0)
    idx = pd.date_range("2024-01-01", periods=30, freq="D", tz="UTC")
    df = pd.DataFrame({"open": price, "high": price * 1.005, "low": price * 0.995,
                       "close": price, "volume": 1e6}, index=idx)

    def final_equity(model):
        eng = BacktestEngine(["X"], {"X": df.copy()}, BuyAndHold(), initial_capital=100000.0,
                             slippage_bps=0.0, commission_model=model,
                             product_type="EQUITY_DELIVERY")
        return eng.run()["equity_curve"][-1]["equity"]

    assert final_equity("india") < final_equity("zero")
