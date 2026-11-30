
import json
import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd

from market_data.osaka_comparison import compare_osaka, OSAKA_KEY

JST = ZoneInfo("Asia/Tokyo")
CME_SYMBOL = "NKD=F"

EVALUATION_TIME = time(7, 0)
PRICE_CUTOFF_TIME = time(7, 0)

def calendar():
    return xcals.get_calendar("XTKS")


def is_session(day):
    return bool(
        calendar().is_session(pd.Timestamp(day))
    )


def previous_session(day):
    cal = calendar()
    stamp = pd.Timestamp(day)

    if cal.is_session(stamp):
        return cal.previous_session(stamp).date()

    return cal.date_to_session(
        stamp, direction="previous"
    ).date()


def next_session(day):
    return calendar().next_session(
        pd.Timestamp(day)
    ).date()


def get_dates():
    now = datetime.now(JST)
    manual = os.getenv("BASE_DATE", "").strip()

    if manual:
        base_date = date.fromisoformat(manual)

        if not is_session(base_date):
            raise RuntimeError(
                "STOP: BASE_DATE is not TSE session"
            )

        evaluation_date = next_session(base_date)
    else:
        today = now.date()

        if is_session(today):
            evaluation_date = today
        else:
            evaluation_date = calendar().date_to_session(
                pd.Timestamp(today),
                direction="next",
            ).date()

        base_date = previous_session(evaluation_date)

    cutoff = datetime.combine(
        evaluation_date,
        EVALUATION_TIME,
        tzinfo=JST,
    )

    if now < cutoff:
        raise RuntimeError(
            "STOP: evaluation time not reached"
        )

    if (now.date() - base_date).days > 7:
        raise RuntimeError(
            "STOP: BASE_DATE too old"
        )

    return base_date, cutoff



def comparison_cutoffs(evaluation_cutoff):
    current_cutoff = datetime.combine(
        evaluation_cutoff.date(),
        PRICE_CUTOFF_TIME,
        tzinfo=JST,
    )

    previous_cutoff = (
        current_cutoff - timedelta(days=1)
    )

    return current_cutoff, previous_cutoff

def save_json(path, payload):
    path.parent.mkdir(
        parents=True, exist_ok=True
    )

    temporary = path.with_name(
        path.name + ".tmp"
    )

    try:
        temporary.write_text(
            json.dumps(
                payload,
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            ),
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def osaka_window(base_date, now):
    """Fail closed across gaps where the OSE comparison needs its own calendar."""
    if not is_session(base_date) or previous_session(now.date()) != base_date:
        raise ValueError("base date is not the latest completed stock session")
    trading_date = next_session(base_date)
    ordinary_gap = 3 if base_date.weekday() == 4 else 1
    if (trading_date - base_date).days != ordinary_gap:
        raise ValueError("holiday or year-end gap requires an independently verified session calendar")
    cutoff = datetime.combine(trading_date, EVALUATION_TIME, tzinfo=JST)
    end = datetime.combine(trading_date, time(18), tzinfo=JST)
    if not cutoff <= now < end:
        raise ValueError("outside the Osaka morning evaluation window")
    return trading_date, cutoff


def market_run_id():
    run_id = os.getenv("OSAKA_MARKET_RUN_ID")
    if run_id:
        return run_id
    run_id = os.getenv("GITHUB_RUN_ID")
    attempt = os.getenv("GITHUB_RUN_ATTEMPT")
    return f"{run_id}:{attempt}" if run_id and attempt else None


def validate_osaka_market(payload, base_date, now=None):
    now = now if now is not None else datetime.now(JST)
    trading_date, cutoff = osaka_window(base_date, now)
    if not isinstance(payload, dict) or payload.get("base_date") != base_date.isoformat():
        raise ValueError("market base date mismatch")
    run_id = market_run_id()
    if not run_id or payload.get("run_id") != run_id:
        raise ValueError("market data did not come from this run")
    if payload.get("evaluation_status") != "ok" or payload.get("official_publication_allowed") is not True:
        raise ValueError("market data is not ready for official scoring")

    generated = datetime.fromisoformat(payload["generated_at"])
    if generated.tzinfo is None or not cutoff <= generated <= now:
        raise ValueError("market data generation time is invalid")
    results = payload.get("results")
    if not isinstance(results, list) or len(results) != 1:
        raise ValueError("expected one Osaka result")
    row = results[0]
    if (
        not isinstance(row, dict)
        or row.get("key") != OSAKA_KEY
        or row.get("status") != "ok"
        or row.get("usable") is not True
        or row.get("contract_month_verified") is not True
        or row.get("manual_review_required") is not False
    ):
        raise ValueError("Osaka result is unverified")
    checked = compare_osaka(row, base_date, trading_date)
    if row["contract_month"] == trading_date.strftime("%Y-%m"):
        sq = trading_date.replace(day=8)
        sq += timedelta(days=(4 - sq.weekday()) % 7)
        if not is_session(sq):
            sq = previous_session(sq)
        if trading_date >= sq:
            raise ValueError("contract is expired on the futures trading date")
    for key in ("change", "change_pct"):
        if type(row.get(key)) not in (int, float) or row[key] != checked[key]:
            raise ValueError("Osaka price comparison inconsistent")
    return checked


def main():
    base_date = date.fromisoformat(os.environ["BASE_DATE"])
    path = Path(os.environ["OSAKA_MARKET_FILE"])
    if sys.argv[1:] == ["--validate"]:
        validate_osaka_market(json.loads(path.read_text(encoding="utf-8")), base_date)
        print("[OSAKA MARKET VALIDATION OK]")
        return
    if sys.argv[1:]:
        raise SystemExit("Usage: market_data_runner.py [--validate]")

    now = datetime.now(JST)
    trading_date, _ = osaka_window(base_date, now)
    input_path = os.getenv("OSAKA_FUTURES_FILE")
    raw = (
        Path(input_path).read_text(encoding="utf-8")
        if input_path else os.getenv("OSAKA_FUTURES_JSON")
    )
    if not raw:
        raise SystemExit("STOP: verified Osaka futures input missing")

    try:
        data = json.loads(raw)
    except ValueError:
        raise SystemExit("STOP: Osaka futures input is not valid JSON") from None
    checked = compare_osaka(data, base_date, trading_date)
    checked.update(key=OSAKA_KEY, status="ok", usable=True)
    payload = {
        "base_date": base_date.isoformat(),
        "generated_at": now.isoformat(),
        "run_id": market_run_id(),
        "evaluation_status": "ok",
        "official_publication_allowed": True,
        "results": [checked],
    }
    validate_osaka_market(payload, base_date, now)
    save_json(path, payload)
    print("[OSAKA MARKET DATA READY]", flush=True)


if __name__ == "__main__":
    main()
