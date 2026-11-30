
"""
screener.py の静的安全チェック。

実データ取得なし。
GitHub Actions の自動実行を待たずに実行可能。
"""

import ast
from pathlib import Path


SOURCE = Path("screener.py")


def main():
    if not SOURCE.exists():
        raise RuntimeError("screener.py not found")

    code = SOURCE.read_text(encoding="utf-8")

    # 1. Python構文チェック
    tree = ast.parse(code, filename=str(SOURCE))
    print("PASS: Python syntax")

    functions = {
        node.name: node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
    }

    # 2. 必須関数の存在確認
    required = [
        "calculate_metrics",
        "score_market_condition_15",
        "load_sector_evaluation_data",
        "score_final_evaluation_100",
        "apply_final_evaluation_to_hits",
        "main",
    ]

    missing = [
        name
        for name in required
        if name not in functions
    ]

    if missing:
        raise RuntimeError(
            f"Missing functions: {missing}"
        )

    print("PASS: Required functions")

    market_function = functions["score_market_condition_15"]
    if not any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "validate_external_market"
        for node in ast.walk(market_function)
    ):
        raise RuntimeError("Market scoring must validate external market")

    print("ALL STATIC CHECKS PASSED")


if __name__ == "__main__":
    main()
