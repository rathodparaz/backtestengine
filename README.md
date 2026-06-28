# Antigravity Backtest Studio

A simple, accurate, **event-driven** backtesting engine for **Indian markets (NSE/BSE)** with an AI layer that turns plain-English (or YouTube) trading ideas into testable strategy code — and critiques the results.

The design priorities are **ease of use** and **accuracy**. The engine makes lying to yourself hard: signals on bar `t` execute at the **open of bar `t+1`**, every fill pays a realistic slippage + **full Indian statutory cost stack**, and strategy code physically cannot see the future.

---

## Quickstart (the easiest path)

```bash
# 1. Install
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. Run the app
python main.py                      # serves http://127.0.0.1:8000
```

Then in the browser:

1. **Data Manager** → enter an NSE symbol (e.g. `RELIANCE`, `INFY`, `TCS`) and click *Ingest*. Bare tickers auto-resolve to `.NS` (NSE), then `.BO` (BSE). No API key needed for Yahoo Finance.
2. **Settings** → choose **Product Type** (Delivery / Intraday / Futures / Options), **Currency** (₹ default), capital and slippage. The default cost model is **India — full NSE/BSE statutory stack**.
3. **Strategy Studio** → describe a strategy in plain English (or paste a YouTube link), pick an AI provider + key, and click *Translate to Python Strategy*. Review the generated code and the look-ahead/security linter.
4. **Dashboard** → *Run Backtest*. You get the equity curve, drawdowns, candlestick + trade markers, a full metrics panel (CAGR, Sharpe, Sortino, Calmar, max drawdown, win rate, profit factor), the matched-trade ledger, and an automatic AI risk critique.

---

## What makes it accurate

| Concern | How it's handled |
|---|---|
| Look-ahead bias | Event loop moves forward one bar at a time; `ctx.historical_data` is sliced to `≤ t`. Signals fill at `t+1` open. |
| Honest fills | Market orders fill at next bar's **open** + slippage; limit/stop modelled against the bar. |
| Indian costs | `india` model: brokerage + STT + exchange txn + SEBI + GST + stamp duty, per **product type** (see `backtester/costs.py`, rates dated `RATES_AS_OF`). |
| Correct accounting | Fills apply **before** mark-to-market each bar, so equity has no one-bar lag. FIFO trade matching with realized P&L. |
| Product realism | Delivery (CNC) is long-only; Intraday/Futures/Options allow shorting. |

## Components

```
backtester/
  data.py        # ingest/clean/align OHLCV (yfinance .NS/.BO, Dhan), Parquet cache, audit()
  costs.py       # ProductType + Indian statutory cost stack (+ simple/IBKR/zero models)
  execution.py   # orders -> fills (timing, slippage, costs)
  portfolio.py   # cash, positions, mark-to-market, FIFO trade ledger
  engine.py      # the event-driven loop (fill -> mark -> strategy -> size)
  strategy.py    # Strategy ABC, DeclarativeStrategy, AST look-ahead/security linter
  metrics.py     # returns, Sharpe/Sortino/Calmar, drawdown, trade stats
  ai_helper.py   # Gemini / OpenAI / Claude code-gen + result critique; YouTube transcripts
main.py          # FastAPI app + REST API
mcp_server.py    # optional MCP server (Claude Desktop / Cursor can drive backtests)
public/          # dashboard UI (vanilla JS + Plotly)
docs/ai_developer_reference.md  # the spec injected into the LLM so generated code fits the engine
```

## Data sources

- **Yahoo Finance** (default, free, no key): daily NSE/BSE/global bars. Type `RELIANCE` and it tries `RELIANCE.NS` then `RELIANCE.BO`.
- **Dhan HQ** (broker, needs client id + access token): daily and intraday history — best for precise Indian intraday fills.

## AI providers

Selectable per request: **Google Gemini**, **OpenAI**, **Anthropic Claude**. Keys are stored only in your browser's local storage and sent per request. Without a key the app falls back to offline template strategies and an offline critique.

## Writing a strategy by hand

Subclass `Strategy` and implement `on_bar`. Return intent only — the engine does sizing, fills, costs and accounting.

```python
from backtester.models import Context, Signal
from backtester.strategy import Strategy

class RsiReversion(Strategy):
    def __init__(self, **p):
        super().__init__()
        self.period = p.get("period", 14)

    def on_bar(self, ctx: Context) -> list[Signal]:
        out = []
        for sym, df in ctx.historical_data.items():
            if len(df) < self.period + 1:
                continue
            close = df["close"]
            delta = close.diff()
            gain = delta.clip(lower=0).rolling(self.period).mean()
            loss = (-delta.clip(upper=0)).rolling(self.period).mean()
            rsi = 100 - 100 / (1 + gain / (loss + 1e-9))
            r = rsi.iloc[-1]
            held = (ctx.positions.get(sym).quantity if ctx.positions.get(sym) else 0)
            if r < 30 and held == 0:
                out.append(Signal(symbol=sym, target_weight=0.3))
            elif r > 55 and held > 0:
                out.append(Signal(symbol=sym, target_shares=0))
        return out
```

## Tests

```bash
PYTHONPATH=. pytest tests/ -q
```

## Notes on cost rates

Indian statutory rates change with Union Budgets / exchange circulars. They live in one editable table in `backtester/costs.py` (`_INDIA_RATES`, `RATES_AS_OF`). Defaults reflect the post-1-Oct-2024 rates for discount-broker (Zerodha/Dhan-style) pricing. Verify against your broker before trading real money.
