import logging
from typing import Dict, List, Any
from datetime import datetime
import pandas as pd

from backtester.models import Bar, Order, Fill, Signal, Position
from backtester.data import DataHandler
from backtester.portfolio import PortfolioManager
from backtester.execution import ExecutionSimulator
from backtester.strategy import Strategy
from backtester.metrics import calculate_metrics
from backtester.costs import ProductType

logger = logging.getLogger("backtester.engine")


class BacktestEngine:
    """
    The central orchestrator of the event-driven loop.

    Correct ordering per bar `t` (this is what keeps the simulation honest):
      1. Fill orders that were queued on bar t-1, at bar t's OPEN (+slippage).
      2. Mark-to-market at bar t's CLOSE — so equity reflects the fills just made.
      3. Run the strategy on history up to and including bar t (no peeking ahead).
      4. Turn signals into orders and queue them for bar t+1.

    A signal computed on bar t therefore executes at t+1's open: look-ahead bias
    is structurally impossible.
    """

    def __init__(
        self,
        symbols: List[str],
        historical_dfs: Dict[str, pd.DataFrame],
        strategy: Strategy,
        initial_capital: float = 100000.0,
        slippage_bps: float = 5.0,
        commission_model: str = "india",
        commission_value: float = 0.0005,
        product_type: str = "EQUITY_DELIVERY",
        currency: str = "INR",
    ):
        self.symbols = symbols
        self.strategy = strategy
        self.product_type = ProductType.from_str(product_type)
        self.currency = currency

        self.data_handler = DataHandler(historical_dfs)
        self.portfolio = PortfolioManager(initial_capital)
        self.execution = ExecutionSimulator(
            slippage_bps=slippage_bps,
            commission_model=commission_model,
            commission_value=commission_value,
        )

        self.active_orders: List[Order] = []
        self.logs: List[str] = []

    def log(self, msg: str):
        self.logs.append(msg)
        logger.info(msg)

    def run(self) -> Dict[str, Any]:
        """Runs the event-driven backtest loop and returns a structured result."""
        self.log(f"Starting backtest at {datetime.now().isoformat()}")
        self.log(f"Symbols: {self.symbols} | Capital: {self.currency} {self.portfolio.cash:,.2f} "
                 f"| Product: {self.product_type.value}")

        while self.data_handler.has_next():
            # Advance time and read the new bar.
            t, current_bars_dict = self.data_handler.next_bar_info()
            current_bars: Dict[str, Bar] = {s: Bar(**b) for s, b in current_bars_dict.items()}

            # 1. Fill orders queued on the PREVIOUS bar, at THIS bar's open.
            fills_to_apply: List[Fill] = []
            for order in self.active_orders:
                bar = current_bars.get(order.symbol)
                if bar is None:
                    continue
                fill = self.execution.fill_order(order, bar)
                if fill:
                    fills_to_apply.append(fill)
                    self.log(f"[{t.strftime('%Y-%m-%d %H:%M')}] Filled {fill.symbol} "
                             f"{fill.qty} @ {fill.price:.2f} (charges {self.currency} {fill.commission:.2f})")
                else:
                    self.log(f"[{t.strftime('%Y-%m-%d %H:%M')}] Unfilled: "
                             f"{order.order_type} {order.symbol} {order.qty}")
            self.active_orders = []
            for fill in fills_to_apply:
                self.portfolio.apply_fill(fill)

            # 2. Mark-to-market at this bar's close (now includes the fills above).
            current_prices = {s: bar.close for s, bar in current_bars.items()}
            self.portfolio.mark_to_market(t, current_prices)

            # 3. Look-ahead-safe context, then strategy logic.
            sliced_history = self.data_handler.get_context_history(t)
            context = self.portfolio.get_context(t, sliced_history)
            try:
                signals = self.strategy.on_bar(context)
            except Exception as e:
                self.log(f"[{t.strftime('%Y-%m-%d %H:%M')}] Strategy error: {e}")
                signals = []

            # 4. Translate signals into orders (sizing), queue for next bar.
            self._size_and_queue(signals, current_bars, t)

        self.log("Backtest completed. Compiling report...")
        metrics = calculate_metrics(self.portfolio.equity_history, self.portfolio.completed_trades)
        return {
            "metrics": metrics,
            "equity_curve": self.portfolio.equity_history,
            "trades": self.portfolio.completed_trades,
            "currency": self.currency,
            "product_type": self.product_type.value,
            "logs": self.logs,
        }

    def _size_and_queue(self, signals: List[Signal], current_bars: Dict[str, Bar], t: datetime):
        """Convert signals into orders, respecting product rules and cash, and queue them."""
        sell_orders: List[Order] = []
        buy_orders: List[Order] = []

        for sig in signals:
            bar = current_bars.get(sig.symbol)
            if bar is None:
                continue

            pos = self.portfolio.positions.get(sig.symbol)
            current_qty = pos.quantity if pos else 0

            if sig.target_weight is not None:
                target_val = sig.target_weight * self.portfolio.total_equity
                target_shares = int(target_val / bar.close) if bar.close > 0 else 0
            elif sig.target_shares is not None:
                target_shares = int(sig.target_shares)
            else:
                continue

            # Delivery (CNC) is long-only — a strategy cannot go net short.
            if not self.product_type.allows_short and target_shares < 0:
                target_shares = 0

            qty_diff = target_shares - current_qty
            if qty_diff == 0:
                continue

            order = Order(
                symbol=sig.symbol,
                qty=qty_diff,
                order_type="MARKET",
                stop_loss=sig.stop_loss,
                take_profit=sig.take_profit,
                product_type=self.product_type.value,
                timestamp=t,
            )
            (sell_orders if qty_diff < 0 else buy_orders).append(order)

        # Sells release cash first; size buys against the estimated cash that frees up.
        self.active_orders.extend(sell_orders)
        estimated_cash = self.portfolio.cash
        for so in sell_orders:
            bar = current_bars.get(so.symbol)
            estimated_cash += abs(so.qty) * bar.close

        for bo in buy_orders:
            bar = current_bars.get(bo.symbol)
            cost_per_share = bar.close * (1 + self.execution.slippage_bps / 10000.0)
            est_comm = self.execution.calculate_commission(
                bo.qty, cost_per_share, self.product_type, side="BUY")
            est_total = (bo.qty * cost_per_share) + est_comm

            if est_total > estimated_cash:
                max_qty = int((estimated_cash - est_comm) / cost_per_share) if estimated_cash > est_comm else 0
                if max_qty > 0:
                    self.log(f"[{t.strftime('%Y-%m-%d %H:%M')}] Cash constraint: "
                             f"downsized {bo.symbol} {bo.qty} -> {max_qty}")
                    bo.qty = max_qty
                    estimated_cash -= (max_qty * cost_per_share) + est_comm
                    self.active_orders.append(bo)
                else:
                    self.log(f"[{t.strftime('%Y-%m-%d %H:%M')}] Cash constraint: "
                             f"cancelled buy {bo.symbol} (insufficient cash)")
            else:
                estimated_cash -= est_total
                self.active_orders.append(bo)
