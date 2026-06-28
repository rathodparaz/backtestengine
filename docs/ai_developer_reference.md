# Backtester Developer Reference (AI-Optimized Guide)

This document is the absolute specification for the event-driven backtesting engine. When writing or modifying strategy code, you MUST conform strictly to the interfaces and classes defined here.

---

## 1. Class Definitions & Core Models

All classes are located in `backtester.models`.

### `Bar` (Dataclass)
Represents a single candle of market data.
*   `symbol: str` - Asset ticker.
*   `timestamp: pd.Timestamp` - UTC time of the bar close.
*   `open: float` - Opening price.
*   `high: float` - Highest price.
*   `low: float` - Lowest price.
*   `close: float` - Closing price.
*   `volume: float` - Traded volume.

### `Signal` (Dataclass)
Represents strategy intent. Emitted by `Strategy.on_bar`.
*   `symbol: str` - Asset ticker.
*   `target_weight: float | None` - Target portfolio weight (e.g. `0.25` for 25%). If set, overrides `target_shares`.
*   `target_shares: int | None` - Target number of shares (e.g. `100` for long 100 shares, `0` to close).
*   `stop_loss: float | None` - Optional absolute price for a stop-loss order.
*   `take_profit: float | None` - Optional absolute price for a take-profit order.

### `Position` (Dataclass)
Tracks an active position in the portfolio.
*   `symbol: str` - Asset ticker.
*   `quantity: int` - Number of shares held (positive for long, negative for short).
*   `average_price: float` - The average cost basis per share.

### `Context` (Object)
The read-only state of the backtest environment at the current timestamp `t`.
*   `current_time: pd.Timestamp` - Current bar's timestamp.
*   `cash: float` - Current available cash balance.
*   `portfolio_value: float` - Current total equity (cash + marked-to-market positions).
*   `positions: dict[str, Position]` - Dict mapping symbol -> `Position`.
*   `historical_data: dict[str, pd.DataFrame]` - Dict mapping symbol -> Pandas DataFrame of historical OHLCV data. **Crucial Safety Rule**: The historical DataFrames are sliced dynamically to ONLY expose rows up to and including the current bar `t`. You cannot peek into `t+1` or future timestamps.

---

## 2. Strategy Structure

Every custom strategy must subclass `Strategy` and implement the `on_bar` method.

```python
from backtester.models import Context, Signal
from backtester.strategy import Strategy

class MyCustomStrategy(Strategy):
    def __init__(self, **params):
        super().__init__()
        # Set parameters (e.g., periods, thresholds)
        self.fast_period = params.get("fast_period", 10)
        self.slow_period = params.get("slow_period", 50)
        
    def on_bar(self, ctx: Context) -> list[Signal]:
        """
        Invoked once per bar. Time moves forward sequentially.
        Must return a list of Signal objects.
        """
        signals = []
        
        # Example logic:
        for symbol, df in ctx.historical_data.items():
            if len(df) < self.slow_period:
                continue
                
            # Access historical close prices safely:
            closes = df['close']
            
            # Since df is sliced to the current time, the last row (closes.iloc[-1]) 
            # is the CURRENT close. Closes.iloc[-2] is the PREVIOUS close.
            fast_ma = closes.rolling(self.fast_period).mean().iloc[-1]
            slow_ma = closes.rolling(self.slow_period).mean().iloc[-1]
            prev_fast_ma = closes.rolling(self.fast_period).mean().iloc[-2]
            prev_slow_ma = closes.rolling(self.slow_period).mean().iloc[-2]
            
            # Crossover logic:
            is_cross_above = (prev_fast_ma <= prev_slow_ma) and (fast_ma > slow_ma)
            is_cross_below = (prev_fast_ma >= prev_slow_ma) and (fast_ma < slow_ma)
            
            # Current position check:
            pos = ctx.positions.get(symbol)
            shares_held = pos.quantity if pos else 0
            
            if is_cross_above and shares_held <= 0:
                # Go long: target 50% portfolio weight
                signals.append(Signal(symbol=symbol, target_weight=0.5))
            elif is_cross_below and shares_held > 0:
                # Close position: target 0 shares
                signals.append(Signal(symbol=symbol, target_shares=0))
                
        return signals
```

---

## 3. Strict Rules for AI Coding (Safety & Validation)

To build strategies that execute correctly:

1.  **NO Look-Ahead Bias**:
    *   Do NOT use index references like `iloc[0]` or slice offsets relative to the start if you expect future data.
    *   Do NOT try to access rows beyond `df.iloc[-1]`. The `Context` ensures `df.iloc[-1]` is the current candle.
    *   Indicators (RSI, MA, MACD) must be computed over the sliced DataFrame. Slicing is managed by the engine.
2.  **No Direct Portfolio Updates**:
    *   Never modify `ctx.cash`, `ctx.positions`, or `ctx.portfolio_value` directly. You can only inspect them.
    *   The only way to modify state is to return `Signal` objects. The portfolio manager handles execution, trades, and cash updates.
3.  **Imports Restrictions**:
    *   Only import `pandas`, `numpy`, `math`, and classes from `backtester.models` or `backtester.strategy`.
    *   Do NOT import `os`, `sys`, `subprocess`, `requests`, or custom local files.
4.  **Target Weight vs Target Shares**:
    *   If you specify `target_weight = 0.5`, the sizer will allocate 50% of the *current total equity* to that asset at the next open price.
    *   If you specify `target_shares = 100`, the sizer will buy/sell until you hold exactly 100 shares.
    *   Setting `target_shares = 0` liquidates the position.

---

## 4. How Fills and Accounting Work (Realism)

1.  **Execution Timing**: Signals generated at the end of bar `t` are translated into Orders. These orders are executed at the **Open** price of bar `t+1`.
2.  **Transaction Costs (Indian markets by default)**: Charges are deducted automatically from cash on execution. The default `india` model applies the full NSE/BSE statutory stack — brokerage, STT, exchange transaction charges, SEBI fee, GST, and stamp duty — and varies by **product type**:
    *   `EQUITY_DELIVERY` (CNC): free brokerage, STT 0.1% both sides, stamp duty 0.015% on buy. **Long-only** — a strategy cannot go net short.
    *   `EQUITY_INTRADAY` (MIS): brokerage min(0.03%, ₹20), STT 0.025% sell only. Long **and** short allowed.
    *   `FUTURES`: brokerage min(0.03%, ₹20), STT 0.02% sell only. Long and short allowed.
    *   `OPTIONS`: flat ₹20/order, STT 0.1% sell on premium. Long and short allowed.
    Generic models (`percentage`, `fixed`, `tiered_ibkr`, `zero`) are also available for non-Indian markets. Statutory rates are configurable in `backtester/costs.py`.
3.  **Slippage**: Simulated using a fixed basis point adjustment:
    *   Buy Fill Price = `Open * (1 + slippage_bps / 10000)`
    *   Sell Fill Price = `Open * (1 - slippage_bps / 10000)`
4.  **Shorting**: Whether a strategy can hold a negative `target_shares` / short position depends on the product type above. Under `EQUITY_DELIVERY` any negative target is clamped to 0. Indian symbols on Yahoo Finance use the `.NS` (NSE) / `.BO` (BSE) suffix; the data layer auto-tries these for bare tickers (e.g. `RELIANCE` → `RELIANCE.NS`).
