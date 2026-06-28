"""Tests for the Indian transaction-cost stack and product-type rules."""
from backtester.costs import IndianCostModel, SimpleCostModel, ProductType, build_cost_model


def test_product_type_shorting_rules():
    assert ProductType.EQUITY_DELIVERY.allows_short is False
    assert ProductType.EQUITY_INTRADAY.allows_short is True
    assert ProductType.FUTURES.allows_short is True
    assert ProductType.OPTIONS.allows_short is True


def test_product_type_aliases():
    assert ProductType.from_str("delivery") == ProductType.EQUITY_DELIVERY
    assert ProductType.from_str("MIS") == ProductType.EQUITY_INTRADAY
    assert ProductType.from_str("fut") == ProductType.FUTURES
    assert ProductType.from_str(None) == ProductType.EQUITY_DELIVERY


def test_delivery_buy_charges():
    cm = IndianCostModel()
    # Buy 100 shares @ 1000 -> turnover 1,00,000
    c = cm.charges("BUY", 1000.0, 100, ProductType.EQUITY_DELIVERY)
    assert c["brokerage"] == 0.0              # free delivery brokerage
    assert round(c["stt"], 2) == 100.0        # 0.1% of 1,00,000
    assert round(c["stamp_duty"], 2) == 15.0  # 0.015% on buy
    assert round(c["exchange_txn"], 2) == 2.97
    assert c["total"] > 0


def test_delivery_sell_has_no_stamp_duty():
    cm = IndianCostModel()
    c = cm.charges("SELL", 1000.0, 100, ProductType.EQUITY_DELIVERY)
    assert c["stamp_duty"] == 0.0             # stamp duty is buy-side only
    assert round(c["stt"], 2) == 100.0        # STT both sides for delivery


def test_intraday_stt_is_sell_side_only():
    cm = IndianCostModel()
    buy = cm.charges("BUY", 1000.0, 100, ProductType.EQUITY_INTRADAY)
    sell = cm.charges("SELL", 1000.0, 100, ProductType.EQUITY_INTRADAY)
    assert buy["stt"] == 0.0                  # intraday STT only on sell
    assert round(sell["stt"], 2) == 25.0      # 0.025% of 1,00,000
    # brokerage capped at Rs 20
    assert buy["brokerage"] == 20.0           # 0.03% of 1L = 30 -> capped at 20


def test_options_flat_brokerage():
    cm = IndianCostModel()
    c = cm.charges("BUY", 50.0, 100, ProductType.OPTIONS)  # premium 50 x 100
    assert c["brokerage"] == 20.0             # flat Rs 20 / order


def test_simple_percentage_model():
    cm = build_cost_model("percentage", 0.001)
    assert isinstance(cm, SimpleCostModel)
    c = cm.charges("BUY", 100.0, 10)          # notional 1000
    assert round(c["total"], 4) == 1.0        # 0.1% of 1000


def test_zero_model():
    cm = build_cost_model("zero")
    c = cm.charges("SELL", 500.0, 50)
    assert c["total"] == 0.0
