"""
Indian market transaction-cost models.

A backtest is only as honest as its cost assumptions. For Indian equities and
F&O the real drag is a stack of statutory charges, not a single "commission":

    brokerage + STT + exchange txn charges + SEBI fee + GST + stamp duty

This module models that stack for the common retail product types and also
keeps the simple generic models (flat / percentage / IBKR-style) for non-Indian
or quick-and-dirty work.

IMPORTANT: the statutory rates below change with Union Budgets and exchange
circulars. They are encoded as an editable, clearly-dated table (RATES_AS_OF)
so you can update them in one place. Defaults reflect the rates in force after
the 1 Oct 2024 changes (futures STT 0.02% sell, options STT 0.1% sell on
premium) for NSE discount-broker (Zerodha/Dhan-style) pricing.
"""
from enum import Enum
from typing import Dict


RATES_AS_OF = "2024-10-01"  # statutory rates encoded below are valid from this date


class ProductType(str, Enum):
    """Indian broker product / instrument types. Drives the whole cost stack."""
    EQUITY_DELIVERY = "EQUITY_DELIVERY"   # CNC — long-only, T+1 settlement
    EQUITY_INTRADAY = "EQUITY_INTRADAY"   # MIS — long/short, squared off same day
    FUTURES = "FUTURES"                   # index/stock futures
    OPTIONS = "OPTIONS"                   # index/stock options (charges on premium)

    @classmethod
    def from_str(cls, value: str) -> "ProductType":
        if value is None:
            return cls.EQUITY_DELIVERY
        try:
            return cls(str(value).strip().upper())
        except ValueError:
            # Accept friendly aliases
            aliases = {
                "DELIVERY": cls.EQUITY_DELIVERY, "CNC": cls.EQUITY_DELIVERY,
                "EQUITY": cls.EQUITY_DELIVERY, "CASH": cls.EQUITY_DELIVERY,
                "INTRADAY": cls.EQUITY_INTRADAY, "MIS": cls.EQUITY_INTRADAY,
                "FUT": cls.FUTURES, "FUTURE": cls.FUTURES,
                "OPT": cls.OPTIONS, "OPTION": cls.OPTIONS,
            }
            key = str(value).strip().upper()
            if key in aliases:
                return aliases[key]
            raise ValueError(f"Unknown product type: {value}")

    @property
    def allows_short(self) -> bool:
        """Delivery (CNC) cannot be net-short; the others can."""
        return self != ProductType.EQUITY_DELIVERY


# --- Indian statutory + discount-broker rate table (fractions of turnover) -----
# Each product maps to per-side rates. "buy"/"sell" keys mean "applies on that
# side only"; "both" means applies on buy and sell.
_INDIA_RATES = {
    ProductType.EQUITY_DELIVERY: {
        "brokerage_pct": 0.0,          # most discount brokers: free delivery
        "brokerage_flat_cap": None,
        "stt": {"both": 0.001},        # 0.1% buy + 0.1% sell
        "exchange_txn": 0.0000297,     # NSE ~0.00297%
        "sebi": 0.000001,              # Rs 10 / crore
        "stamp_duty_buy": 0.00015,     # 0.015% buy side
        "gst": 0.18,
    },
    ProductType.EQUITY_INTRADAY: {
        "brokerage_pct": 0.0003,       # 0.03% ...
        "brokerage_flat_cap": 20.0,    # ... or Rs 20 / order, whichever lower
        "stt": {"sell": 0.00025},      # 0.025% sell only
        "exchange_txn": 0.0000297,
        "sebi": 0.000001,
        "stamp_duty_buy": 0.00003,     # 0.003% buy side
        "gst": 0.18,
    },
    ProductType.FUTURES: {
        "brokerage_pct": 0.0003,
        "brokerage_flat_cap": 20.0,
        "stt": {"sell": 0.0002},       # 0.02% sell only (from 2024-10-01)
        "exchange_txn": 0.0000173,     # NSE futures ~0.00173%
        "sebi": 0.000001,
        "stamp_duty_buy": 0.00002,     # 0.002% buy side
        "gst": 0.18,
    },
    ProductType.OPTIONS: {
        "brokerage_pct": 0.0,          # flat per order, no percentage component
        "brokerage_flat": 20.0,        # Rs 20 / executed order
        "stt": {"sell": 0.001},        # 0.1% sell on premium (from 2024-10-01)
        "exchange_txn": 0.0003503,     # NSE options ~0.03503% of premium
        "sebi": 0.000001,
        "stamp_duty_buy": 0.00003,     # 0.003% buy side
        "gst": 0.18,
    },
}


class IndianCostModel:
    """
    Computes the full Indian charge stack for a single fill.

    `charges(side, price, qty, product_type)` returns a breakdown dict with a
    `total` key. `side` is "BUY" or "SELL". For options, `price` is the option
    premium per unit and `qty` the total quantity (lots x lot size).
    """

    def __init__(self, currency: str = "INR"):
        self.currency = currency

    def charges(self, side: str, price: float, qty: int, product_type: ProductType) -> Dict[str, float]:
        side = side.upper()
        is_buy = side == "BUY"
        abs_qty = abs(int(qty))
        turnover = abs_qty * float(price)
        r = _INDIA_RATES[product_type]

        # Brokerage
        if "brokerage_flat" in r:                      # options: flat per order
            brokerage = r["brokerage_flat"]
        else:
            brokerage = turnover * r.get("brokerage_pct", 0.0)
            cap = r.get("brokerage_flat_cap")
            if cap is not None:
                brokerage = min(brokerage, cap)

        # STT (Securities Transaction Tax)
        stt_spec = r["stt"]
        stt = 0.0
        if "both" in stt_spec:
            stt = turnover * stt_spec["both"]
        elif is_buy and "buy" in stt_spec:
            stt = turnover * stt_spec["buy"]
        elif (not is_buy) and "sell" in stt_spec:
            stt = turnover * stt_spec["sell"]

        # Exchange transaction charges (both sides)
        exchange_txn = turnover * r["exchange_txn"]

        # SEBI turnover fee (both sides)
        sebi = turnover * r["sebi"]

        # Stamp duty (buy side only)
        stamp_duty = turnover * r["stamp_duty_buy"] if is_buy else 0.0

        # GST: 18% on (brokerage + exchange txn + SEBI)
        gst = r["gst"] * (brokerage + exchange_txn + sebi)

        total = brokerage + stt + exchange_txn + sebi + stamp_duty + gst
        return {
            "brokerage": round(brokerage, 4),
            "stt": round(stt, 4),
            "exchange_txn": round(exchange_txn, 4),
            "sebi": round(sebi, 4),
            "stamp_duty": round(stamp_duty, 4),
            "gst": round(gst, 4),
            "total": round(total, 4),
        }


class SimpleCostModel:
    """
    Generic, non-India cost models (kept for quick research / other markets).

    model: 'percentage' (of notional), 'fixed' (flat per order),
           'tiered_ibkr' (US IBKR-style), or 'zero'.
    """

    def __init__(self, model: str = "percentage", value: float = 0.0005):
        self.model = model
        self.value = value

    def charges(self, side: str, price: float, qty: int, product_type: ProductType = None) -> Dict[str, float]:
        abs_qty = abs(int(qty))
        notional = abs_qty * float(price)
        if self.model == "fixed":
            total = self.value
        elif self.model == "percentage":
            total = notional * self.value
        elif self.model == "tiered_ibkr":
            comm = abs_qty * 0.005
            comm = max(1.00, comm)
            comm = min(notional * 0.01, comm)
            total = comm
        else:  # 'zero' or unknown
            total = 0.0
        return {"brokerage": round(total, 4), "stt": 0.0, "exchange_txn": 0.0,
                "sebi": 0.0, "stamp_duty": 0.0, "gst": 0.0, "total": round(total, 4)}


def build_cost_model(commission_model: str, commission_value: float = 0.0005):
    """
    Factory used by the execution layer.

    commission_model:
      - 'india'  -> IndianCostModel (full statutory stack; uses product_type)
      - 'percentage' / 'fixed' / 'tiered_ibkr' / 'zero' -> SimpleCostModel
    """
    if commission_model == "india":
        return IndianCostModel()
    return SimpleCostModel(model=commission_model, value=commission_value)
