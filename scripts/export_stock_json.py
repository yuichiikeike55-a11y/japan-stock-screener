
import json
import os
import re
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from trend_contract import validate_ranking_trends

RANKING = Path("output/strategy_hits_latest.json")
STOCK_DIR = Path("output/stocks")


def stop(message):
    raise SystemExit(f"[STOCK EXPORT STOP] {message}")


def write_plugin_ranking(ranking, mode, stocks):
    """Keep ranking reads small. Individual files retain the full stock metrics."""
    fields = (
        "generated_at", "base_date", "publication_status", "official_publication_allowed",
        "max_score", "coverage_pct", "missing_components", "unique_stock_count",
    )
    summary = {key: ranking[key] for key in fields}
    summary["results"] = [
        {
            "code": code,
            "name": stock["name"],
            "primary_strategy": stock.get("primary_strategy"),
            "score": stock["final_evaluation"]["final_score"],
            "rank": stock["final_evaluation"]["final_rank"],
            "trend_summary": stock["trend_summary"],
        }
        for code, stock in stocks.items()
    ]
    summary["trend_table_markdown"] = ranking["trend_table_markdown"]
    folder = Path("output/plugin")
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{mode}.json.tmp"
    temporary.write_text(
        json.dumps(summary, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, folder / f"{mode}.json")


def main():
    mode = os.getenv("STOCK_EXPORT_MODE", "official")
    if mode not in ("official", "provisional"):
        stop("Invalid export mode")
    RANKING = Path("output/strategy_hits_provisional_latest.json") if mode == "provisional" else globals()["RANKING"]
    STOCK_DIR = Path("output/stocks_provisional") if mode == "provisional" else globals()["STOCK_DIR"]
    if not RANKING.is_file():
        stop(f"{mode} ランキングJSONがありません")

    data = json.loads(RANKING.read_text(encoding="utf-8"))
    base_date = data.get("base_date")

    if not isinstance(base_date, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}", base_date
    ):
        stop("基準日が不正です")

    expected = os.getenv("BASE_DATE")
    if expected and expected != base_date:
        stop(f"指定基準日と {mode} ランキングが不一致です")

    if (
        data.get("publication_status") != mode
        or data.get("evaluation_status") != mode
        or data.get("official_publication_allowed") is not (mode == "official")
    ):
        stop(f"{mode} 公開条件が不一致です")

    results = data.get("results")
    if not isinstance(results, list) or (mode == "official" and not results):
        stop("銘柄データがありません")

    if data.get("unique_stock_count") != len(results):
        stop("銘柄件数が一致しません")

    try:
        validate_ranking_trends(data, "sector" not in data.get("missing_components", []))
    except (ValueError, KeyError, TypeError) as exc:
        stop(f"mandatory trend disclosure: {exc}")

    output = {}

    for stock in results:
        if not isinstance(stock, dict):
            stop("銘柄レコードが不正です")

        code = str(stock.get("code", ""))
        metrics = stock.get("metrics")
        evaluation = stock.get("final_evaluation")

        if not re.fullmatch(r"\d{4}", code):
            stop(f"銘柄コード不正: {code}")

        if code in output:
            stop(f"銘柄コード重複: {code}")

        if stock.get("base_date") != base_date:
            stop(f"銘柄基準日不一致: {code}")

        if not isinstance(metrics, dict):
            stop(f"個別指標欠損: {code}")

        if (
            metrics.get("base_date") != base_date
            or str(metrics.get("code")) != code
        ):
            stop(f"個別指標基準日・コード不一致: {code}")

        if not isinstance(evaluation, dict):
            stop(f"最終評価欠損: {code}")

        if (
            evaluation.get("evaluation_status") != ("ok" if mode == "official" else "provisional")
            or evaluation.get("publication_status") != mode
            or evaluation.get("final_score") is None
            or not evaluation.get("final_rank")
        ):
            stop(f"最終評価不正: {code}")

        output[code] = stock

    STOCK_DIR.mkdir(parents=True, exist_ok=True)

    for code, stock in output.items():
        path = STOCK_DIR / f"{code}.json"
        temporary = STOCK_DIR / f".{code}.json.tmp"

        temporary.write_text(
            json.dumps(stock, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)

    for path in STOCK_DIR.glob("*.json"):
        if re.fullmatch(r"\d{4}", path.stem) and path.stem not in output:
            path.unlink()

    write_plugin_ranking(data, mode, output)

    print(
        f"[STOCK JSON EXPORTED] "
        f"mode={mode} base_date={base_date} count={len(output)}"
    )


if __name__ == "__main__":
    main()
