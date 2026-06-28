import os
import sys
import json
import logging
from typing import Dict, Any, List, Optional
import pandas as pd

# Configure logging to stderr to prevent stdio JSON-RPC corruption
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr
)
logger = logging.getLogger("mcp_server")

# Add current workspace directory to system path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    logger.error("mcp library is not installed. Please install it using: pip install mcp")
    sys.exit(1)

from backtester.data import CACHE_DIR, audit, YahooFinanceProvider
from backtester.strategy import Strategy, StrategyCodeLinter
from backtester.engine import BacktestEngine
from backtester.ai_helper import load_ai_developer_reference

# Initialize FastMCP Server
mcp = FastMCP("Antigravity Backtester Server")

@mcp.tool()
def read_dev_reference() -> str:
    """
    Exposes the developer documentation guide as a reference.
    Call this first to understand the Strategy structure, model schemas,
    and look-ahead bias constraints of the backtester before coding or modifying strategies.
    """
    try:
        return load_ai_developer_reference()
    except Exception as e:
        return f"Error loading developer reference guide: {str(e)}"

@mcp.tool()
def fetch_data(symbol: str, start_date: str, end_date: str) -> str:
    """
    Downloads historical OHLCV data from Yahoo Finance and caches it as a Parquet file.
    Runs a data quality audit check and reports details.
    
    Parameters:
    - symbol: Stock ticker symbol (e.g. 'AAPL', 'MSFT', 'BTC-USD')
    - start_date: Start date string (YYYY-MM-DD)
    - end_date: End date string (YYYY-MM-DD)
    """
    try:
        symbol_clean = symbol.strip().upper()
        logger.info(f"MCP fetching data for {symbol_clean} from {start_date} to {end_date}")
        df = YahooFinanceProvider.fetch(symbol_clean, start_date, end_date)
        audit_res = audit(df)
        
        report = {
            "success": True,
            "symbol": symbol_clean,
            "row_count": len(df),
            "start": df.index.min().strftime("%Y-%m-%d"),
            "end": df.index.max().strftime("%Y-%m-%d"),
            "audit_status": audit_res["status"],
            "audit_checks": audit_res["checks"]
        }
        return json.dumps(report, indent=2)
    except Exception as e:
        logger.error(f"MCP data fetch crashed: {str(e)}")
        return json.dumps({"success": False, "error": str(e)}, indent=2)

@mcp.tool()
def run_backtest(
    strategy_code: str,
    symbol: str,
    initial_capital: float = 100000.0,
    slippage_bps: float = 5.0,
    commission_model: str = "india",
    commission_value: float = 0.0005,
    product_type: str = "EQUITY_DELIVERY",
    currency: str = "INR",
    start_date: str = "2024-01-01",
    end_date: str = "2024-12-31"
) -> str:
    """
    Executes a backtest using a custom Python strategy script.
    Checks the code for look-ahead bias and security compliance before execution.
    Returns JSON performance metrics and executed trades logs.
    
    Parameters:
    - strategy_code: String containing the complete Python class subclassing 'Strategy'
    - symbol: Ticker symbol to test (e.g., 'AAPL'). Ensure data has been fetched first.
    - initial_capital: Starting cash balance
    - slippage_bps: Slippage adjustment in basis points
    - commission_model: 'india' (full NSE/BSE statutory charge stack), 'percentage', 'tiered_ibkr', 'fixed', or 'zero'
    - commission_value: Commission rate value (used by 'percentage'/'fixed'; ignored for 'india')
    - product_type: EQUITY_DELIVERY, EQUITY_INTRADAY, FUTURES, or OPTIONS (drives the Indian cost stack and shorting rules)
    - currency: Account currency label (default INR)
    - start_date: Start date constraint (YYYY-MM-DD)
    - end_date: End date constraint (YYYY-MM-DD)
    """
    symbol_clean = symbol.strip().upper()
    
    # 1. Run static code linter
    warnings = StrategyCodeLinter.lint(strategy_code)
    critical = [w for w in warnings if "Security Alert" in w or "does not" in w]
    if critical:
        return json.dumps({"success": False, "errors": critical}, indent=2)

    # 2. Dynamic compile
    local_vars = {}
    try:
        exec(strategy_code, globals(), local_vars)
        strategy_class = None
        for key, value in local_vars.items():
            if isinstance(value, type) and issubclass(value, Strategy) and value is not Strategy:
                strategy_class = value
                break
        
        if not strategy_class:
            return json.dumps({"success": False, "errors": ["No class subclassing 'Strategy' found."]}, indent=2)
    except Exception as e:
        return json.dumps({"success": False, "errors": [f"Runtime compilation error: {str(e)}"]}, indent=2)

    # 3. Load cache data
    historical_dfs = {}
    try:
        found = False
        if os.path.exists(CACHE_DIR):
            for file in os.listdir(CACHE_DIR):
                if file.upper().startswith(symbol_clean) and file.endswith(".parquet"):
                    path = os.path.join(CACHE_DIR, file)
                    df = pd.read_parquet(path)
                    df = df.loc[start_date:end_date]
                    if not df.empty:
                        historical_dfs[symbol_clean] = df
                        found = True
                        break
        
        if not found:
            # Attempt auto-fetch for convenience
            logger.info(f"Symbol {symbol_clean} not in cache. Performing auto-fetch from yfinance...")
            df = YahooFinanceProvider.fetch(symbol_clean, start_date, end_date)
            df = df.loc[start_date:end_date]
            if not df.empty:
                historical_dfs[symbol_clean] = df
            else:
                return json.dumps({"success": False, "errors": [f"Fetched data for {symbol_clean} inside dates was empty."]}, indent=2)
                
    except Exception as e:
        return json.dumps({"success": False, "errors": [f"Data loading failed: {str(e)}"]}, indent=2)

    # 4. Instantiate strategy and run simulation
    try:
        strategy_instance = strategy_class()
        engine = BacktestEngine(
            symbols=list(historical_dfs.keys()),
            historical_dfs=historical_dfs,
            strategy=strategy_instance,
            initial_capital=initial_capital,
            slippage_bps=slippage_bps,
            commission_model=commission_model,
            commission_value=commission_value,
            product_type=product_type,
            currency=currency,
        )
        
        result = engine.run()
        
        # Format dates for JSON readability
        formatted_equity = [
            {"timestamp": row["timestamp"].strftime("%Y-%m-%d"), "equity": row["equity"], "cash": row["cash"]}
            for row in result["equity_curve"]
        ]
        
        formatted_trades = [
            {
                "symbol": t["symbol"],
                "side": t["side"],
                "qty": t["qty"],
                "entry_time": t["entry_time"].strftime("%Y-%m-%d %H:%M"),
                "exit_time": t["exit_time"].strftime("%Y-%m-%d %H:%M"),
                "entry_price": round(t["entry_price"], 2),
                "exit_price": round(t["exit_price"], 2),
                "pnl": round(t["pnl"], 2),
                "pnl_pct": round(t["pnl_pct"] * 100, 2),
                "commission": round(t["commission"], 2)
            }
            for t in result["trades"]
        ]

        output = {
            "success": True,
            "metrics": result["metrics"],
            "linter_warnings": warnings,
            "trades_count": len(formatted_trades),
            "trades": formatted_trades[:100],  # Return up to first 100 trades for token budget efficiency
            "equity_curve": formatted_equity
        }
        return json.dumps(output, indent=2)
        
    except Exception as e:
        return json.dumps({"success": False, "errors": [f"Engine run crashed: {str(e)}"]}, indent=2)


if __name__ == "__main__":
    # Standard MCP server transport is stdio
    logger.info("Starting Antigravity MCP Server over stdio...")
    mcp.run(transport="stdio")
