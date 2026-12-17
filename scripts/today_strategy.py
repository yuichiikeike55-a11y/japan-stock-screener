"""Produce today's provisional strategy in an isolated local run."""
import argparse
import contextlib
import json
import os
from datetime import datetime
from pathlib import Path
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from validate_screening_output import validate_provisional


def latest_closed_session(now):
    calendar = xcals.get_calendar("XTKS")
    session = calendar.date_to_session(pd.Timestamp(now.date()), direction="previous")
    if calendar.session_close(session) > now:
        session = calendar.previous_session(session)
    return session.date().isoformat(), calendar.session_close(session)


def run_screening(folder, base_date):
    env = {
        **os.environ,
        "BASE_DATE": base_date,
        "XDG_CACHE_HOME": str(folder / "cache"),
        "SCREENER_RUN_MODE": "morning",
        "SCREENER_MARKET_UPDATE_FAILED": "1",
        "SCREENER_SECTOR_UPDATE_FAILED": "0",
    }
    for script, timeout in (("sector_indices.py", 90), ("screener.py", 300)):
        try:
            subprocess.run(
                [sys.executable, "-B", "-u", str(ROOT / script)],
                cwd=folder, env=env, timeout=timeout, check=True,
                stdout=sys.stderr, stderr=sys.stderr,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            raise SystemExit(f"本日のランキングを取得できませんでした（{script}: {error}）") from error


def show(folder, now, base_date, session_close):
    path = folder / "output" / "strategy_hits_provisional_latest.json"
    if not path.is_file():
        raise SystemExit("本日の暫定ランキングを取得できませんでした")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("max_score") != 85:
        raise SystemExit("地合いのみ欠損した85点ランキングを確認できませんでした")
    generated = datetime.fromisoformat(data["generated_at"])
    if not session_close <= generated <= now:
        raise SystemExit("ランキングの生成日時が確定済み株価と一致しません")
    with contextlib.redirect_stdout(sys.stderr):
        validate_provisional(data, base_date)
    print(json.dumps({
        "strategy_date_jst": now.date().isoformat(),
        "stock_base_date": base_date,
        "generated_at_jst": generated.astimezone(now.tzinfo).isoformat(),
        "publication_status": "provisional",
        "max_score": 85,
        "missing_components": data["missing_components"],
        "results": [{
            "code": row["code"], "name": row["name"],
            "strategy": row.get("primary_strategy"),
            "close": row["metrics"].get("close"),
            "score": row["final_evaluation"]["final_score"],
            "rank": row["final_evaluation"]["final_rank"],
        } for row in data["results"]],
    }, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-output", type=Path, help="Validate existing local output against today's session")
    args = parser.parse_args()
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    base_date, session_close = latest_closed_session(now)
    if args.from_output:
        show(args.from_output, now, base_date, session_close)
    else:
        with tempfile.TemporaryDirectory(prefix="today-strategy-") as folder:
            run_screening(Path(folder), base_date)
            finished = datetime.now(now.tzinfo)
            latest_date, close_at = latest_closed_session(finished)
            show(Path(folder), finished, latest_date, close_at)


if __name__ == "__main__":
    main()
