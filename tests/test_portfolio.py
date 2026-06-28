from datetime import datetime
from backtester.models import Fill, Position
from backtester.portfolio import PortfolioManager

def test_portfolio_initialization():
    pm = PortfolioManager(initial_capital=50000.0)
    assert pm.cash == 50000.0
    assert pm.total_equity == 50000.0
    assert len(pm.positions) == 0

def test_portfolio_buy_fill():
    pm = PortfolioManager(initial_capital=100000.0)
    
    # Buy 10 shares of AAPL @ $150.00 with $2.00 commission
    fill = Fill(
        symbol="AAPL",
        qty=10,
        price=150.0,
        commission=2.0,
        slippage=0.0,
        timestamp=datetime(2024, 1, 1, 9, 30)
    )
    
    pm.apply_fill(fill)
    
    # Verify Cash: 100,000 - (10 * 150) - 2 = 98,498.0
    assert pm.cash == 98498.0
    
    # Verify Position details
    pos = pm.positions["AAPL"]
    assert pos.quantity == 10
    assert pos.average_price == 150.0
    assert len(pm.completed_trades) == 0

def test_portfolio_mark_to_market():
    pm = PortfolioManager(initial_capital=100000.0)
    
    # Buy 10 shares of AAPL @ $150.00 with $2.00 commission
    fill = Fill(
        symbol="AAPL",
        qty=10,
        price=150.0,
        commission=2.0,
        slippage=0.0,
        timestamp=datetime(2024, 1, 1, 9, 30)
    )
    pm.apply_fill(fill)
    
    # Mark to market at $160.00 close price
    pm.mark_to_market(datetime(2024, 1, 1, 16, 0), {"AAPL": 160.0})
    
    # Expected Equity: Cash (98,498) + Position Value (10 * 160) = 98,498 + 1,600 = 100,098.0
    assert pm.total_equity == 100098.0
    assert pm.equity_history[-1]["positions_value"] == 1600.0

def test_portfolio_sell_close():
    pm = PortfolioManager(initial_capital=100000.0)
    
    # 1. Buy 10 shares of AAPL @ $150.00
    fill_buy = Fill(
        symbol="AAPL",
        qty=10,
        price=150.0,
        commission=2.0,
        slippage=0.0,
        timestamp=datetime(2024, 1, 1, 9, 30)
    )
    pm.apply_fill(fill_buy)
    
    # 2. Sell 10 shares of AAPL @ $155.00 with $2.00 commission
    fill_sell = Fill(
        symbol="AAPL",
        qty=-10,
        price=155.0,
        commission=2.0,
        slippage=0.0,
        timestamp=datetime(2024, 1, 2, 9, 30)
    )
    pm.apply_fill(fill_sell)
    
    # Expected Cash: BuyCash (98,498) + Sale Proceeds (10 * 155) - commission (2) = 98,498 + 1550 - 2 = 100,046.0
    assert pm.cash == 100046.0
    assert "AAPL" not in pm.positions
    
    # Verify completed trades log
    assert len(pm.completed_trades) == 1
    trade = pm.completed_trades[0]
    assert trade["symbol"] == "AAPL"
    assert trade["side"] == "LONG"
    assert trade["qty"] == 10
    assert trade["entry_price"] == 150.0
    assert trade["exit_price"] == 155.0
    assert trade["pnl"] == 50.0  # (155 - 150) * 10
    
    # Assert pnl_pct is close to 3.33% (~0.0333)
    assert abs(trade["pnl_pct"] - 0.0333) < 1e-3
