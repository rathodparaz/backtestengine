import os
import sys

# Add workspace root to sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_portfolio import (
    test_portfolio_initialization,
    test_portfolio_buy_fill,
    test_portfolio_mark_to_market,
    test_portfolio_sell_close
)

if __name__ == "__main__":
    print("========================================")
    print("Running Backtest Engine Portfolio Tests")
    print("========================================")
    
    tests = [
        ("test_portfolio_initialization", test_portfolio_initialization),
        ("test_portfolio_buy_fill", test_portfolio_buy_fill),
        ("test_portfolio_mark_to_market", test_portfolio_mark_to_market),
        ("test_portfolio_sell_close", test_portfolio_sell_close)
    ]
    
    passed_count = 0
    for name, test_func in tests:
        try:
            test_func()
            print(f"[PASS] {name}")
            passed_count += 1
        except AssertionError as e:
            print(f"[FAIL] {name}: Assertion failed")
        except Exception as e:
            print(f"[ERROR] {name}: Crashed with exception: {str(e)}")
            
    print("========================================")
    print(f"Test Run Completed: {passed_count}/{len(tests)} Passed.")
    print("========================================")
    
    if passed_count < len(tests):
        sys.exit(1)
    sys.exit(0)
