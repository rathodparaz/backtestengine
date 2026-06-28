import os
import sys
import logging
from typing import List, Dict, Any, Optional
from datetime import datetime
import pandas as pd
from fastapi import FastAPI, HTTPException, Body
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# Ensure root workspace is in sys.path
sys.path.insert(0, os.path.dirname(__file__))

from backtester.data import CACHE_DIR, audit, YahooFinanceProvider, DhanProvider
from backtester.strategy import Strategy, StrategyCodeLinter
from backtester.engine import BacktestEngine
from backtester.ai_helper import AIService, fetch_youtube_transcript

# Setup logger
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("backtester.api")

app = FastAPI(title="AI-Powered Event-Driven Backtesting Dashboard")

# Create public assets directory if not exists
os.makedirs("public", exist_ok=True)

# Data schemas
class DataFetchRequest(BaseModel):
    symbol: str
    start_date: str = "2024-01-01"
    end_date: str = "2024-12-31"
    source: str = "yfinance"  # 'yfinance' or 'dhan'
    dhan_client_id: Optional[str] = None
    dhan_access_token: Optional[str] = None

class YouTubeExtractRequest(BaseModel):
    url: str

class StrategyGenerateRequest(BaseModel):
    prompt: str
    provider: str = "gemini"  # 'gemini', 'openai', 'claude'
    api_key: Optional[str] = None

class BacktestRequest(BaseModel):
    code: str
    symbols: List[str]
    initial_capital: float = 100000.0
    slippage_bps: float = 5.0
    commission_model: str = "india"  # 'india', 'percentage', 'fixed', 'tiered_ibkr', 'zero'
    commission_value: float = 0.0005
    product_type: str = "EQUITY_DELIVERY"  # EQUITY_DELIVERY, EQUITY_INTRADAY, FUTURES, OPTIONS
    currency: str = "INR"
    start_date: str = "2024-01-01"
    end_date: str = "2024-12-31"

class CritiqueRequest(BaseModel):
    metrics: Dict[str, Any]
    code: str
    provider: str = "gemini"
    api_key: Optional[str] = None

class CandlesRequest(BaseModel):
    symbol: str
    start_date: str
    end_date: str


@app.post("/api/data/fetch")
async def api_fetch_data(req: DataFetchRequest):
    """Fetches historical price data and audits it for anomalies."""
    try:
        symbol_clean = req.symbol.strip().upper()
        
        if req.source.lower() == "dhan":
            if not req.dhan_client_id or not req.dhan_access_token:
                raise HTTPException(status_code=400, detail="Dhan Client ID and Access Token are required for Dhan source.")
            df = DhanProvider.fetch(
                symbol=symbol_clean,
                client_id=req.dhan_client_id,
                access_token=req.dhan_access_token,
                start_date=req.start_date,
                end_date=req.end_date
            )
        else:
            df = YahooFinanceProvider.fetch(symbol_clean, req.start_date, req.end_date)
            
        audit_result = audit(df)
        return {
            "success": True,
            "symbol": symbol_clean,
            "rows": len(df),
            "start": df.index.min().isoformat(),
            "end": df.index.max().isoformat(),
            "audit": audit_result
        }
    except Exception as e:
        logger.error(f"Error fetching data: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/data/list")
async def api_list_data():
    """Lists all cached symbols available for backtesting."""
    datasets = []
    if not os.path.exists(CACHE_DIR):
        return {"datasets": datasets}

    for file in os.listdir(CACHE_DIR):
        if file.endswith(".parquet"):
            path = os.path.join(CACHE_DIR, file)
            try:
                df = pd.read_parquet(path)
                audit_result = audit(df)
                datasets.append({
                    "filename": file,
                    "symbol": file.split("_")[0],
                    "source": "dhan" if "dhan" in file else "yfinance",
                    "rows": len(df),
                    "start": df.index.min().isoformat() if not df.empty else "N/A",
                    "end": df.index.max().isoformat() if not df.empty else "N/A",
                    "audit_status": audit_result["status"]
                })
            except Exception as e:
                logger.warning(f"Could not read cached file {file}: {str(e)}")
    
    return {"datasets": datasets}


@app.post("/api/data/candles")
async def api_get_candles(req: CandlesRequest):
    """Loads historical prices for a symbol for charting."""
    symbol_clean = req.symbol.strip().upper()
    try:
        # Search for parquet file
        for file in os.listdir(CACHE_DIR):
            if file.upper().startswith(symbol_clean) and file.endswith(".parquet"):
                path = os.path.join(CACHE_DIR, file)
                df = pd.read_parquet(path)
                df = df.loc[req.start_date:req.end_date]
                if df.empty:
                    break
                candles = []
                for idx, row in df.iterrows():
                    candles.append({
                        "timestamp": idx.strftime("%Y-%m-%d"),
                        "open": float(row["open"]),
                        "high": float(row["high"]),
                        "low": float(row["low"]),
                        "close": float(row["close"]),
                        "volume": float(row["volume"])
                    })
                return {"success": True, "candles": candles}
        return {"success": False, "detail": f"No cached candles found for symbol {symbol_clean}."}
    except Exception as e:
        logger.error(f"Candles retrieval failed: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/extract-youtube-strategy")
async def api_extract_youtube(req: YouTubeExtractRequest):
    """Parses a YouTube URL and extracts transcription."""
    try:
        transcript = fetch_youtube_transcript(req.url)
        return {"success": True, "transcript": transcript}
    except Exception as e:
        logger.error(f"YouTube transcript extraction failed: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/generate-strategy")
async def api_generate_strategy(req: StrategyGenerateRequest):
    """Generates strategy Python code using the selected AI provider."""
    try:
        service = AIService(provider=req.provider, api_key=req.api_key)
        res = service.generate_strategy(req.prompt)
        
        if res.get("success"):
            # Static linting check
            linter_warnings = StrategyCodeLinter.lint(res["code"])
            return {
                "success": True,
                "code": res["code"],
                "linter_warnings": linter_warnings,
                "info": res.get("info", "")
            }
        else:
            return {"success": False, "error": res.get("error")}
    except Exception as e:
        logger.error(f"Strategy generation failed: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/backtest")
async def api_run_backtest(req: BacktestRequest):
    """Compiles and executes a Python strategy script inside the event-driven engine."""
    # 1. Run Static Linter
    warnings = StrategyCodeLinter.lint(req.code)
    # Filter critical linter errors (like security imports)
    critical_errors = [w for w in warnings if "Security Alert" in w or "does not" in w]
    if critical_errors:
        return {"success": False, "errors": critical_errors}

    # 2. Dynamic compile
    local_vars = {}
    try:
        # Execute the python script in memory
        exec(req.code, globals(), local_vars)
        
        # Locate Strategy class subclass
        strategy_class = None
        for key, value in local_vars.items():
            if isinstance(value, type) and issubclass(value, Strategy) and value is not Strategy:
                strategy_class = value
                break
        
        if not strategy_class:
            return {"success": False, "errors": ["No class subclassing 'Strategy' found in script."]}
    except Exception as e:
        logger.error(f"Code compilation crash: {str(e)}")
        return {"success": False, "errors": [f"Compilation/Runtime Crash: {str(e)}"]}

    # 3. Load historical data from cache (Parquet)
    historical_dfs = {}
    try:
        for symbol in req.symbols:
            symbol_clean = symbol.strip().upper()
            
            # Look for parquet file in cache
            found = False
            for file in os.listdir(CACHE_DIR):
                if file.upper().startswith(symbol_clean) and file.endswith(".parquet"):
                    path = os.path.join(CACHE_DIR, file)
                    df = pd.read_parquet(path)
                    
                    # Filter date bounds
                    df = df.loc[req.start_date:req.end_date]
                    if not df.empty:
                        historical_dfs[symbol_clean] = df
                        found = True
                        break
            
            if not found:
                # If data not in cache, trigger an auto-fetch from yfinance for convenience
                logger.info(f"Symbol {symbol_clean} not in cache. Performing auto-fetch from yfinance...")
                try:
                    df = YahooFinanceProvider.fetch(symbol_clean, req.start_date, req.end_date)
                    df = df.loc[req.start_date:req.end_date]
                    if not df.empty:
                        historical_dfs[symbol_clean] = df
                    else:
                        return {"success": False, "errors": [f"Fetched data for {symbol_clean} was empty inside requested dates."]}
                except Exception as ex:
                    return {"success": False, "errors": [f"Auto-fetch failed for symbol {symbol_clean}: {str(ex)}"]}
                    
    except Exception as e:
        logger.error(f"Data loading failed: {str(e)}")
        return {"success": False, "errors": [f"Data loading failed: {str(e)}"]}

    if not historical_dfs:
        return {"success": False, "errors": ["No historical datasets loaded. Ingest data first."]}

    # 4. Instantiate strategy and execute engine
    try:
        strategy_instance = strategy_class()
        engine = BacktestEngine(
            symbols=list(historical_dfs.keys()),
            historical_dfs=historical_dfs,
            strategy=strategy_instance,
            initial_capital=req.initial_capital,
            slippage_bps=req.slippage_bps,
            commission_model=req.commission_model,
            commission_value=req.commission_value,
            product_type=req.product_type,
            currency=req.currency,
        )

        result = engine.run()
        
        # Format results: format dates for JSON output
        formatted_equity = [
            {"timestamp": row["timestamp"].strftime("%Y-%m-%d"), "equity": row["equity"], "cash": row["cash"]}
            for row in result["equity_curve"]
        ]
        
        formatted_trades = []
        for t in result["trades"]:
            formatted_trades.append({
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
            })

        return {
            "success": True,
            "metrics": result["metrics"],
            "equity_curve": formatted_equity,
            "trades": formatted_trades,
            "currency": result.get("currency", "INR"),
            "product_type": result.get("product_type", req.product_type),
            "linter_warnings": warnings,
            "logs": result["logs"][-200:]  # cap last 200 log messages
        }
    except Exception as e:
        logger.error(f"Backtest engine execution crashed: {str(e)}")
        return {"success": False, "errors": [f"Engine Execution crashed: {str(e)}"]}


@app.post("/api/analyze-results")
async def api_analyze_results(req: CritiqueRequest):
    """Triggers AI critique review over performance outcomes."""
    try:
        service = AIService(provider=req.provider, api_key=req.api_key)
        critique = service.critique_results(req.metrics, req.code)
        return {"success": True, "critique": critique}
    except Exception as e:
        logger.error(f"AI critique generation failed: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


# Mount the public folder statically
app.mount("/static", StaticFiles(directory="public"), name="static")

@app.get("/")
async def read_index():
    """Serves the front-end dashboard client page."""
    return FileResponse("public/index.html")

if __name__ == "__main__":
    import uvicorn
    # In live execution, start server. Module path is "main:app", not "main.py:app".
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
