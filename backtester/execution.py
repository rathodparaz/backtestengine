"""
Execution simulation: turns Orders into Fills.

Realism lives here. The two things that decide whether a backtest is honest are
*when* an order fills and *at what price* — so market orders fill at the NEXT
bar's OPEN (the engine queues them one bar ahead), never at the signal bar's
close, and a slippage drag plus the full transaction-cost stack are always
applied. Costs are delegated to backtester.costs (Indian statutory stack or a
simple generic model).
"""
from typing import Optional
from backtester.models import Order, Fill, Bar
from backtester.costs import ProductType, build_cost_model


class ExecutionSimulator:
    """Simulates realistic broker executions, slippage, and transaction costs."""

    def __init__(
        self,
        slippage_bps: float = 5.0,
        commission_model: str = "india",
        commission_value: float = 0.0005,
    ):
        """
        slippage_bps: fixed slippage in basis points applied against the trade.
        commission_model: 'india' (full NSE/BSE statutory stack via product_type)
                          or 'percentage' / 'fixed' / 'tiered_ibkr' / 'zero'.
        commission_value: rate/flat fee for the simple models (ignored for 'india').
        """
        self.slippage_bps = slippage_bps
        self.commission_model = commission_model
        self.commission_value = commission_value
        self.cost_model = build_cost_model(commission_model, commission_value)

    def calculate_commission(self, qty: int, price: float,
                             product_type: ProductType = ProductType.EQUITY_DELIVERY,
                             side: Optional[str] = None) -> float:
        """Total transaction charges for one fill (used for pre-trade cash checks)."""
        if side is None:
            side = "BUY" if qty > 0 else "SELL"
        return self.cost_model.charges(side, price, qty, product_type)["total"]

    def calculate_slippage(self, price: float, qty: int) -> float:
        slippage_pct = self.slippage_bps / 10000.0
        return price * slippage_pct * abs(qty)

    def fill_order(self, order: Order, bar: Bar) -> Optional[Fill]:
        """
        Fill an order against the given bar. Market orders fill at the bar OPEN
        (the engine passes the bar that follows the signal bar). Returns a Fill,
        or None if the order did not trigger.
        """
        qty = order.qty
        if qty == 0:
            return None

        is_buy = qty > 0
        product_type = ProductType.from_str(getattr(order, "product_type", None))
        fill_price = None

        if order.order_type == "MARKET":
            fill_price = bar.open

        elif order.order_type == "LIMIT":
            limit_px = order.price_limit
            if limit_px is None:
                return None
            if is_buy:
                if bar.low <= limit_px:
                    fill_price = min(bar.open, limit_px)
            else:
                if bar.high >= limit_px:
                    fill_price = max(bar.open, limit_px)

        elif order.order_type == "STOP":
            stop_px = order.price_limit
            if stop_px is None:
                return None
            if is_buy:
                if bar.high >= stop_px:
                    fill_price = max(bar.open, stop_px)
            else:
                if bar.low <= stop_px:
                    fill_price = min(bar.open, stop_px)

        if fill_price is None:
            return None

        # Apply slippage against the trade (buys fill higher, sells fill lower).
        slippage_pct = self.slippage_bps / 10000.0
        price_adj = fill_price * (1 + slippage_pct) if is_buy else fill_price * (1 - slippage_pct)

        side = "BUY" if is_buy else "SELL"
        breakdown = self.cost_model.charges(side, price_adj, qty, product_type)
        slippage_drag = abs(price_adj - fill_price) * abs(qty)

        return Fill(
            symbol=order.symbol,
            qty=qty,
            price=price_adj,
            commission=breakdown["total"],
            slippage=slippage_drag,
            timestamp=bar.timestamp,
            product_type=product_type.value,
            charges=breakdown,
        )
