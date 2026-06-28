import ast
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
import pandas as pd
import numpy as np
from backtester.models import Context, Signal

class Strategy(ABC):
    """Abstract Base Class for all trading strategies."""
    def __init__(self, **params):
        self.params = params

    @abstractmethod
    def on_bar(self, ctx: Context) -> List[Signal]:
        """
        Processes a single candle bar update.
        Returns a list of Signal objects (target weights or target shares).
        """
        pass


class DeclarativeStrategy(Strategy):
    """Executes trading strategies defined declaratively via JSON/Dict configurations."""
    def __init__(self, spec: Dict[str, Any]):
        super().__init__()
        self.spec = spec
        self.name = spec.get("name", "declarative_strategy")
        self.universe = spec.get("universe", [])
        self.sizing = spec.get("sizing", {"method": "fixed_weight", "value": 1.0})
        self.stop_loss_pct = spec.get("stop_loss_pct")
        self.take_profit_pct = spec.get("take_profit_pct")
        
        # Rule specifications
        self.entry_spec = spec.get("entry", {})
        self.exit_spec = spec.get("exit", {})

    def _calculate_indicator(self, df: pd.DataFrame, spec: Dict[str, Any]) -> pd.Series:
        """Helper to calculate technical indicators on sliced history."""
        indicator = spec.get("indicator", "").lower()
        period = int(spec.get("period", 14))
        
        if len(df) < period:
            return pd.Series(index=df.index, dtype=float)

        closes = df["close"]
        
        if indicator == "sma":
            return closes.rolling(period).mean()
        elif indicator == "ema":
            return closes.ewm(span=period, adjust=False).mean()
        elif indicator == "rsi":
            delta = closes.diff()
            gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
            loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
            rs = gain / (loss + 1e-9)
            rsi = 100 - (100 / (1 + rs))
            return rsi
        elif indicator == "price":
            return closes
        else:
            raise ValueError(f"Unsupported indicator: {indicator}")

    def _check_condition(self, df: pd.DataFrame, rule: Dict[str, Any]) -> bool:
        """Evaluates whether an entry/exit rule condition is met at the current bar."""
        if not rule or "indicator" not in rule:
            return False

        indicator_series = self._calculate_indicator(df, rule)
        if indicator_series.empty or pd.isna(indicator_series.iloc[-1]):
            return False

        current_val = indicator_series.iloc[-1]
        op = rule.get("op", "")
        compare_val = rule.get("value")

        # Handle comparative indicator
        if isinstance(compare_val, dict) and "indicator" in compare_val:
            compare_series = self._calculate_indicator(df, compare_val)
            if compare_series.empty or pd.isna(compare_series.iloc[-1]):
                return False
            compare_val = compare_series.iloc[-1]
        else:
            compare_val = float(compare_val) if compare_val is not None else None

        if compare_val is None:
            return False

        if op == "<":
            return current_val < compare_val
        elif op == ">":
            return current_val > compare_val
        elif op == "<=":
            return current_val <= compare_val
        elif op == ">=":
            return current_val >= compare_val
        elif op == "==":
            return current_val == compare_val
        else:
            return False

    def on_bar(self, ctx: Context) -> List[Signal]:
        signals = []
        for symbol in self.universe:
            df = ctx.historical_data.get(symbol)
            if df is None or df.empty:
                continue

            pos = ctx.positions.get(symbol)
            shares_held = pos.quantity if pos else 0

            # Evaluate entry/exit
            trigger_entry = self._check_condition(df, self.entry_spec)
            trigger_exit = self._check_condition(df, self.exit_spec)

            # Determine targeting signals
            if shares_held == 0:
                if trigger_entry:
                    # Allocate target based on sizing method
                    if self.sizing.get("method") == "fixed_fractional":
                        signals.append(Signal(
                            symbol=symbol,
                            target_weight=float(self.sizing.get("risk_pct", 0.05)),
                            stop_loss=df["close"].iloc[-1] * (1 - self.stop_loss_pct) if self.stop_loss_pct else None,
                            take_profit=df["close"].iloc[-1] * (1 + self.take_profit_pct) if self.take_profit_pct else None
                        ))
                    else:  # Default to fixed weight
                        signals.append(Signal(
                            symbol=symbol,
                            target_weight=float(self.sizing.get("value", 1.0) / len(self.universe))
                        ))
            else:
                if trigger_exit:
                    signals.append(Signal(symbol=symbol, target_shares=0))

        return signals


class StrategyCodeLinter(ast.NodeVisitor):
    """AST Linter to check custom Python strategies for look-ahead bias and security violations."""
    def __init__(self):
        self.errors = []
        self.has_strategy_subclass = False
        self.has_on_bar = False

    @classmethod
    def lint(cls, code_str: str) -> List[str]:
        linter = cls()
        try:
            tree = ast.parse(code_str)
            linter.visit(tree)
        except SyntaxError as e:
            return [f"Syntax Error: {e.msg} on line {e.lineno}"]

        if not linter.has_strategy_subclass:
            linter.errors.append("Code does not define a subclass of 'Strategy'.")
        if not linter.has_on_bar:
            linter.errors.append("Code does not implement 'on_bar(self, ctx: Context)' method.")

        return linter.errors

    def visit_Import(self, node: ast.Import):
        for name in node.names:
            self._check_import_safety(name.name, node.lineno)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        self._check_import_safety(node.module, node.lineno)
        self.generic_visit(node)

    def _check_import_safety(self, module_name: Optional[str], lineno: int):
        if not module_name:
            return
        allowed = {"pandas", "numpy", "math", "typing", "datetime", "backtester.models", "backtester.strategy", "backtester"}
        # Allow submodules of allowed
        base_mod = module_name.split(".")[0]
        if base_mod not in allowed and module_name not in allowed:
            self.errors.append(f"Security Alert: Import of module '{module_name}' is not allowed (Line {lineno}).")

    def visit_ClassDef(self, node: ast.ClassDef):
        # Check if inherits from Strategy
        for base in node.bases:
            if isinstance(base, ast.Name) and base.id == "Strategy":
                self.has_strategy_subclass = True
            elif isinstance(base, ast.Attribute) and base.attr == "Strategy":
                self.has_strategy_subclass = True

        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef):
        if node.name == "on_bar":
            self.has_on_bar = True
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        # Look-ahead checks: e.g. check if calling shift(-1) or shift(negative)
        if isinstance(node.func, ast.Attribute) and node.func.attr == "shift":
            if node.args:
                arg = node.args[0]
                # If negative constant argument like shift(-1)
                if isinstance(arg, ast.UnaryOp) and isinstance(arg.op, ast.USub):
                    if isinstance(arg.operand, ast.Constant) and arg.operand.value > 0:
                        self.errors.append(f"Look-Ahead Warning: shift() with negative values leaks future data (Line {node.lineno}).")
                elif isinstance(arg, ast.Constant) and isinstance(arg.value, (int, float)) and arg.value < 0:
                    self.errors.append(f"Look-Ahead Warning: shift() with negative values leaks future data (Line {node.lineno}).")
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript):
        # Detect index access of future elements e.g. closes.iloc[i+1] or closes[t+1]
        # While difficult to detect perfectly in AST, we flag positive offsets in slices or indices if they look like simple additions.
        if isinstance(node.slice, ast.BinOp) and isinstance(node.slice.op, ast.Add):
            self.errors.append(f"Look-Ahead Warning: Subscript index addition ('+') detected. Verify this doesn't access future indices (Line {node.lineno}).")
        self.generic_visit(node)
