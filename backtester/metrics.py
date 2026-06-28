from typing import Dict, List, Optional
import pandas as pd
import numpy as np

def calculate_metrics(equity_history: List[Dict[str, any]], completed_trades: List[Dict[str, any]]) -> Dict[str, any]:
    """
    Computes performance metrics from the equity curve and trade logs.
    Returns a structured dictionary of KPIs.
    """
    metrics = {
        "total_return": 0.0,
        "cagr": 0.0,
        "annualized_volatility": 0.0,
        "sharpe_ratio": 0.0,
        "sortino_ratio": 0.0,
        "max_drawdown": 0.0,
        "max_drawdown_duration_days": 0,
        "calmar_ratio": 0.0,
        "win_rate": 0.0,
        "profit_factor": 0.0,
        "expectancy": 0.0,
        "payoff_ratio": 0.0,
        "n_trades": 0,
        "average_trade_pnl": 0.0,
        "max_win": 0.0,
        "max_loss": 0.0,
        "gross_profit": 0.0,
        "gross_loss": 0.0
    }

    if not equity_history:
        return metrics

    # Create a DataFrame of the equity curve
    eq_df = pd.DataFrame(equity_history)
    eq_df["timestamp"] = pd.to_datetime(eq_df["timestamp"])
    eq_df = eq_df.set_index("timestamp")
    
    # 1. Total Return
    start_equity = eq_df["equity"].iloc[0]
    end_equity = eq_df["equity"].iloc[-1]
    total_return = (end_equity - start_equity) / start_equity if start_equity > 0 else 0.0
    metrics["total_return"] = float(total_return)

    # 2. CAGR (Compound Annual Growth Rate)
    time_delta = eq_df.index[-1] - eq_df.index[0]
    years = time_delta.days / 365.25 if time_delta.days > 0 else 0.0
    
    if years > 0 and end_equity > 0 and start_equity > 0:
        cagr = (end_equity / start_equity) ** (1.0 / years) - 1.0
    else:
        cagr = total_return  # Fallback to absolute return if duration is too short
    metrics["cagr"] = float(cagr)

    # 3. Volatility, Sharpe & Sortino (assuming daily bars, scaled to 252 trading days)
    # Resample to daily frequency first to normalize trading interval returns
    daily_eq = eq_df["equity"].resample("D").last().ffill()
    daily_returns = daily_eq.pct_change().dropna()

    if not daily_returns.empty and daily_returns.std() > 0:
        vol = daily_returns.std() * np.sqrt(252)
        metrics["annualized_volatility"] = float(vol)
        
        # Sharpe (0% Risk-Free Rate assumption)
        mean_ret = daily_returns.mean() * 252
        sharpe = mean_ret / (daily_returns.std() * np.sqrt(252))
        metrics["sharpe_ratio"] = float(sharpe)

        # Sortino (Downside Volatility only)
        downside_returns = daily_returns[daily_returns < 0]
        if not downside_returns.empty and downside_returns.std() > 0:
            downside_vol = downside_returns.std() * np.sqrt(252)
            sortino = mean_ret / downside_vol
            metrics["sortino_ratio"] = float(sortino)
        else:
            metrics["sortino_ratio"] = float(sharpe)

    # 4. Max Drawdown & Max Drawdown Duration
    if not eq_df.empty:
        rolling_max = eq_df["equity"].cummax()
        drawdowns = (eq_df["equity"] - rolling_max) / rolling_max
        max_dd = drawdowns.min()
        metrics["max_drawdown"] = float(max_dd)

        # Drawdown Duration
        is_underwater = eq_df["equity"] < rolling_max
        # Group contiguous underwater periods
        underwater_groups = (~is_underwater).cumsum()
        underwater_lens = eq_df.groupby(underwater_groups).apply(lambda x: (x.index[-1] - x.index[0]).days)
        max_duration = int(underwater_lens.max()) if not underwater_lens.empty else 0
        metrics["max_drawdown_duration_days"] = max_duration

        # Calmar Ratio
        if abs(max_dd) > 0:
            metrics["calmar_ratio"] = float(cagr / abs(max_dd))
        else:
            metrics["calmar_ratio"] = 0.0

    # 5. Trade Level Metrics
    metrics["n_trades"] = len(completed_trades)
    if completed_trades:
        trades_df = pd.DataFrame(completed_trades)
        
        wins = trades_df[trades_df["pnl"] > 0]
        losses = trades_df[trades_df["pnl"] <= 0]
        
        n_wins = len(wins)
        n_losses = len(losses)
        
        metrics["win_rate"] = float(n_wins / len(trades_df))
        metrics["max_win"] = float(trades_df["pnl"].max())
        metrics["max_loss"] = float(trades_df["pnl"].min())
        
        gross_profit = float(wins["pnl"].sum())
        gross_loss = float(losses["pnl"].sum())
        
        metrics["gross_profit"] = gross_profit
        metrics["gross_loss"] = gross_loss
        
        if abs(gross_loss) > 0:
            metrics["profit_factor"] = float(gross_profit / abs(gross_loss))
        else:
            metrics["profit_factor"] = float(gross_profit) if gross_profit > 0 else 1.0

        avg_win = float(wins["pnl"].mean()) if n_wins > 0 else 0.0
        avg_loss = float(losses["pnl"].mean()) if n_losses > 0 else 0.0
        
        metrics["average_trade_pnl"] = float(trades_df["pnl"].mean())
        
        # Expectancy = (WinRate * AvgWin) + (LossRate * AvgLoss) Note: avg_loss is negative
        win_rate = n_wins / len(trades_df)
        loss_rate = n_losses / len(trades_df)
        metrics["expectancy"] = float((win_rate * avg_win) + (loss_rate * avg_loss))

        if abs(avg_loss) > 0:
            metrics["payoff_ratio"] = float(avg_win / abs(avg_loss))
        else:
            metrics["payoff_ratio"] = 0.0

    return metrics
