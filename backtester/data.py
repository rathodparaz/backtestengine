import os
import sys
from typing import Dict, List, Tuple
from datetime import datetime, date
import pandas as pd
import numpy as np

# Create local data cache directory
CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".data")
os.makedirs(CACHE_DIR, exist_ok=True)

def audit(df: pd.DataFrame) -> Dict[str, any]:
    """
    Audits a DataFrame for trading engine data quality issues.
    Expects columns: open, high, low, close, volume, with a datetime index.
    """
    if df.empty:
        return {"status": "FAIL", "reason": "DataFrame is empty"}

    checks = {}
    
    # Check index monotonicity
    checks["monotonic_index"] = bool(df.index.is_monotonic_increasing)
    
    # Check duplicate timestamps
    checks["no_duplicates"] = not bool(df.index.has_duplicates)
    
    # Check OHLC consistency: High >= Open/Close, Low <= Open/Close
    if "open" in df.columns and "high" in df.columns and "low" in df.columns and "close" in df.columns:
        ohlc_ok = ((df["low"] <= df[["open", "close"]].min(axis=1)) & 
                   (df["high"] >= df[["open", "close"]].max(axis=1)))
        checks["ohlc_consistent"] = bool(ohlc_ok.all())
        if not ohlc_ok.all():
            checks["ohlc_violations"] = int((~ohlc_ok).sum())
    else:
        checks["ohlc_consistent"] = False
        checks["error"] = "Missing required OHLC columns"
        return {"status": "FAIL", "checks": checks}

    # Check negative or zero prices
    price_cols = [c for c in ["open", "high", "low", "close"] if c in df.columns]
    positive_prices = (df[price_cols] > 0).all().all()
    checks["no_negative_px"] = bool(positive_prices)

    # Check for missing values (NaNs)
    nan_count = int(df[price_cols].isna().sum().sum())
    checks["no_nans"] = nan_count == 0
    if nan_count > 0:
        checks["nan_count"] = nan_count

    # Check spacing (gaps in index)
    if len(df) > 1:
        time_diffs = df.index.to_series().diff().dropna()
        unique_gaps = time_diffs.nunique()
        checks["gaps_detected"] = int(unique_gaps)
    else:
        checks["gaps_detected"] = 0

    status = "PASS" if (checks["monotonic_index"] and 
                        checks["no_duplicates"] and 
                        checks["ohlc_consistent"] and 
                        checks["no_negative_px"] and 
                        checks["no_nans"]) else "WARNING"

    return {"status": status, "checks": checks}


class YahooFinanceProvider:
    """
    Downloader and clean parser for Yahoo Finance data.

    For Indian-market ease of use: if a plain ticker (no '.' suffix) returns no
    data, it is retried with the NSE ('.NS') and then BSE ('.BO') suffixes, so a
    user can simply type 'RELIANCE' or 'INFY' and get NSE data. US/other tickers
    (e.g. 'AAPL', 'BTC-USD') still resolve on the first attempt.
    """

    @staticmethod
    def _download(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
        import yfinance as yf
        ticker = yf.Ticker(symbol)
        df = ticker.history(start=start_date, end=end_date, interval="1d")
        if df.empty:
            return df
        df = df.rename(columns={
            "Open": "open", "High": "high", "Low": "low",
            "Close": "close", "Volume": "volume",
        })
        df.index = (pd.to_datetime(df.index).tz_convert("UTC")
                    if df.index.tz is not None
                    else pd.to_datetime(df.index).tz_localize("UTC"))
        return df[["open", "high", "low", "close", "volume"]]

    @staticmethod
    def fetch(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
        # Build candidate symbols: as-given, then NSE/BSE fallbacks for bare tickers.
        candidates = [symbol]
        if "." not in symbol and "-" not in symbol:
            candidates += [f"{symbol}.NS", f"{symbol}.BO"]

        df = pd.DataFrame()
        resolved = symbol
        for cand in candidates:
            df = YahooFinanceProvider._download(cand, start_date, end_date)
            if not df.empty:
                resolved = cand
                break

        if df.empty:
            tried = ", ".join(candidates)
            raise ValueError(
                f"No yfinance data for {symbol} between {start_date} and {end_date} "
                f"(tried: {tried}). For NSE/BSE use a suffix like RELIANCE.NS or RELIANCE.BO."
            )

        # Cache under the ORIGINAL symbol so lookups by the user's typed ticker work.
        cache_path = os.path.join(CACHE_DIR, f"{symbol}_yfinance_1d.parquet")
        df.to_parquet(cache_path)
        return df


class DhanProvider:
    """Downloader and clean parser for DhanHQ API daily/intraday historical bars."""
    @staticmethod
    def fetch(symbol: str, client_id: str, access_token: str, start_date: str, end_date: str, interval: str = "1D") -> pd.DataFrame:
        # DhanHQ requires security ID. Because of this, it's standard to provide a security_id lookup
        # We will parse symbol as security_id if it is numeric, or lookup from custom mapping
        # If dhanhq isn't installed or credentials are empty, we raise a clear message.
        try:
            from dhanhq import dhanhq
        except ImportError:
            raise ImportError("dhanhq client library is not installed. Please run `pip install dhanhq`")

        if not client_id or not access_token:
            raise ValueError("Dhan client_id and access_token must be provided.")

        dhan = dhanhq(client_id, access_token)
        
        # Determine exchange segment and security ID
        # For simplicity, we accept symbol in format: "NSE_EQ:1333" or just security ID
        segment = "NSE_EQ"
        security_id = symbol
        if ":" in symbol:
            segment, security_id = symbol.split(":")

        # Parse date to YYYY-MM-DD
        from_date = pd.to_datetime(start_date).strftime("%Y-%m-%d")
        to_date = pd.to_datetime(end_date).strftime("%Y-%m-%d")

        # Fetch based on interval
        if interval.upper() == "1D":
            # daily historical
            res = dhan.historical_daily_data(
                security_id=security_id,
                exchange_segment=segment,
                instrument_type="EQUITY",
                expiry_code=0,
                from_date=from_date,
                to_date=to_date
            )
        else:
            # intraday minute-bar historical
            res = dhan.intraday_minute_data(
                security_id=security_id,
                exchange_segment=segment,
                instrument_type="EQUITY",
                from_date=from_date,
                to_date=to_date
            )

        if not res or res.get("status") != "success":
            err_msg = res.get("remarks") or res.get("message") or "Unknown error"
            raise ValueError(f"Dhan historical fetch failed: {err_msg}")

        data = res.get("data", {})
        if not data or not data.get("t"):
            raise ValueError(f"Dhan returned empty historical data list for {symbol}")

        # Dhan returns lists: t (epoch timestamps), o, h, l, c, v
        df = pd.DataFrame({
            "timestamp": pd.to_datetime(data["t"], unit="s", utc=True),
            "open": data["o"],
            "high": data["h"],
            "low": data["l"],
            "close": data["c"],
            "volume": data["v"]
        })
        df = df.set_index("timestamp")
        
        # Cache locally
        cache_filename = f"{symbol.replace(':', '_')}_dhan_{interval.lower()}.parquet"
        df.to_parquet(os.path.join(CACHE_DIR, cache_filename))
        
        return df


class DataHandler:
    """Manages index-aligned, multi-asset historical data for look-ahead-safe iterations."""
    def __init__(self, raw_dfs: Dict[str, pd.DataFrame]):
        """
        raw_dfs: dict of symbol -> DataFrame (index must be datetime, UTC)
        """
        self.symbols = list(raw_dfs.keys())
        self.raw_dfs = {}
        
        # Enforce sorted indices and audit
        for symbol, df in raw_dfs.items():
            df_copy = df.copy().sort_index()
            # Localize index to UTC if naive, otherwise convert
            if df_copy.index.tz is None:
                df_copy.index = df_copy.index.tz_localize("UTC")
            else:
                df_copy.index = df_copy.index.tz_convert("UTC")
            self.raw_dfs[symbol] = df_copy

        # Generate a unified aligned timeline index
        all_timestamps = sorted(list(set().union(*(df.index for df in self.raw_dfs.values()))))
        self.aligned_index = pd.DatetimeIndex(all_timestamps, tz="UTC")

        # Build aligned DataFrames for internal tracking
        self.aligned_dfs = {}
        for symbol, df in self.raw_dfs.items():
            # Reindex to full aligned timeline
            # Forward-fill prices so that missing bars reflect the last active price, volume becomes 0
            reindexed = df.reindex(self.aligned_index)
            reindexed["close"] = reindexed["close"].ffill()
            reindexed["open"] = reindexed["open"].fillna(reindexed["close"])
            reindexed["high"] = reindexed["high"].fillna(reindexed["close"])
            reindexed["low"] = reindexed["low"].fillna(reindexed["close"])
            reindexed["volume"] = reindexed["volume"].fillna(0.0)
            self.aligned_dfs[symbol] = reindexed

        self.current_idx = 0
        self.total_bars = len(self.aligned_index)

    def has_next(self) -> bool:
        return self.current_idx < self.total_bars

    def next_bar_info(self) -> Tuple[datetime, Dict[str, Dict]]:
        """
        Returns (current_timestamp, dict of symbol -> bar_dict)
        Iterates the pointer forward.
        """
        t = self.aligned_index[self.current_idx]
        bars = {}
        for s in self.symbols:
            row = self.aligned_dfs[s].iloc[self.current_idx]
            bars[s] = {
                "symbol": s,
                "timestamp": t,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row["volume"])
            }
        
        self.current_idx += 1
        return t, bars

    def get_context_history(self, current_time: datetime) -> Dict[str, pd.DataFrame]:
        """
        Slices the aligned DataFrames to ONLY contain data up to and including current_time.
        This blocks any future leak / look-ahead bias from strategy logic.
        """
        sliced_history = {}
        for symbol, df in self.aligned_dfs.items():
            # Slice up to current time. Pandas slicing is inclusive.
            sliced_df = df.loc[:current_time]
            sliced_history[symbol] = sliced_df
        return sliced_history
