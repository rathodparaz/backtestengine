from typing import Dict, List, Optional, Tuple
from datetime import datetime
import pandas as pd
from backtester.models import Position, Fill, Context, Order

class PortfolioManager:
    """Manages cash, positions, mark-to-market calculations, and the completed trade ledger."""
    def __init__(self, initial_capital: float = 100000.0):
        self.initial_capital = initial_capital
        self.cash = initial_capital
        self.positions: Dict[str, Position] = {}
        
        # Performance history registers
        self.equity_history: List[Dict[str, any]] = []
        self.completed_trades: List[Dict[str, any]] = []
        
        # Tracks open positions for trade duration / matching
        # Key: symbol -> list of dict entries representing active entry chunks
        self.active_position_chunks: Dict[str, List[Dict[str, any]]] = {}

    @property
    def total_equity(self) -> float:
        """Returns the last recorded equity value, or initial capital if none recorded."""
        if self.equity_history:
            return self.equity_history[-1]["equity"]
        return self.cash

    def get_position(self, symbol: str) -> Position:
        """Helper to get or initialize a position."""
        if symbol not in self.positions:
            self.positions[symbol] = Position(symbol=symbol, quantity=0, average_price=0.0)
        return self.positions[symbol]

    def apply_fill(self, fill: Fill):
        """Updates portfolio cash, position details, and logs completed trades using FIFO matching."""
        symbol = fill.symbol
        qty = fill.qty
        price = fill.price
        comm = fill.commission
        
        # Deduct cash for commission first
        self.cash -= comm
        
        pos = self.get_position(symbol)
        old_qty = pos.quantity
        new_qty = old_qty + qty
        
        # If opening or increasing a position in the same direction
        if old_qty == 0 or (old_qty > 0 and qty > 0) or (old_qty < 0 and qty < 0):
            # Calculate new average price
            total_cost = (pos.quantity * pos.average_price) + (qty * price)
            pos.quantity = new_qty
            pos.average_price = total_cost / new_qty if new_qty != 0 else 0.0
            
            # Record entry chunk for FIFO matching
            if symbol not in self.active_position_chunks:
                self.active_position_chunks[symbol] = []
            self.active_position_chunks[symbol].append({
                "timestamp": fill.timestamp,
                "qty": qty,
                "price": price,
                "commission": comm
            })
            
        else:
            # We are closing or reducing our position (reducing old_qty)
            # Match against entry chunks using FIFO (First-In, First-Out)
            chunks = self.active_position_chunks.get(symbol, [])
            qty_to_match = abs(qty)
            
            while qty_to_match > 0 and chunks:
                chunk = chunks[0]
                chunk_qty = chunk["qty"]
                
                # Check if this chunk is fully or partially matched
                match_qty = min(qty_to_match, abs(chunk_qty))
                
                # Calculate realized P&L for this match
                # P&L = (ExitPrice - EntryPrice) * Qty for Long entry
                # P&L = (EntryPrice - ExitPrice) * Qty for Short entry
                is_long_entry = chunk_qty > 0
                entry_price = chunk["price"]
                
                if is_long_entry:
                    trade_pnl = (price - entry_price) * match_qty
                else:
                    trade_pnl = (entry_price - price) * match_qty

                # Deduct matching from chunk and tracking
                if abs(chunk_qty) == match_qty:
                    # Chunk fully closed
                    entry_time = chunk["timestamp"]
                    chunks.pop(0)
                else:
                    # Chunk partially closed, update in-place
                    entry_time = chunk["timestamp"]
                    if chunk_qty > 0:
                        chunk["qty"] -= match_qty
                    else:
                        chunk["qty"] += match_qty

                qty_to_match -= match_qty
                
                # Record trade
                self.completed_trades.append({
                    "symbol": symbol,
                    "side": "LONG" if is_long_entry else "SHORT",
                    "qty": int(match_qty),
                    "entry_time": entry_time,
                    "exit_time": fill.timestamp,
                    "entry_price": float(entry_price),
                    "exit_price": float(price),
                    "pnl": float(trade_pnl),
                    "pnl_pct": float(trade_pnl / (entry_price * match_qty)) if entry_price > 0 else 0.0,
                    "commission": float(comm * (match_qty / abs(qty)))  # allocate fees proportionally
                })

            # Update remaining positions
            pos.quantity = new_qty
            if new_qty == 0:
                pos.average_price = 0.0
                self.active_position_chunks[symbol] = []
            else:
                # If flipped (e.g. went from 10 long to -5 short)
                # the remaining quantity is of the opposite sign.
                # We open a new chunk for the leftovers.
                leftover_qty = new_qty
                pos.average_price = price
                self.active_position_chunks[symbol] = [{
                    "timestamp": fill.timestamp,
                    "qty": leftover_qty,
                    "price": price,
                    "commission": 0.0  # already accounted for
                }]

        # Clean up empty position entries
        if pos.quantity == 0:
            self.positions.pop(symbol, None)
            
        # Update cash: add proceeds from sell or subtract cost of buy
        # (fill.qty * fill.price is negative for buy, positive for sell)
        # Cash update = - (qty * price)
        self.cash -= (qty * price)

    def mark_to_market(self, timestamp: datetime, current_prices: Dict[str, float]):
        """Values all open positions at current prices and records current equity."""
        pos_value = 0.0
        for symbol, pos in self.positions.items():
            price = current_prices.get(symbol)
            if price is not None:
                pos_value += pos.quantity * price
            else:
                # Fallback to average entry cost if no bar price available (market halt)
                pos_value += pos.quantity * pos.average_price
                
        equity = self.cash + pos_value
        self.equity_history.append({
            "timestamp": timestamp,
            "cash": float(self.cash),
            "positions_value": float(pos_value),
            "equity": float(equity)
        })

    def get_context(self, current_time: datetime, historical_data: Dict[str, pd.DataFrame]) -> Context:
        """Returns a look-ahead-safe Context object for Strategy evaluations."""
        # Create deep copies of positions to prevent modification by Strategy logic
        positions_copy = {s: Position(symbol=p.symbol, quantity=p.quantity, average_price=p.average_price) 
                          for s, p in self.positions.items()}
        
        return Context(
            current_time=current_time,
            cash=self.cash,
            portfolio_value=self.total_equity,
            positions=positions_copy,
            historical_data=historical_data
        )
