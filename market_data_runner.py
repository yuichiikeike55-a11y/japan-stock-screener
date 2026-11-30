
import json
import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd

from market_data.providers import fetch_nikkei_cash_closes
from market_data.validators import validate_nikkei_cash_closes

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


def cash_window(base_date, now):
    if not is_session(base_date) or previous_session(now.date()) != base_date:
        raise ValueError("base date is not the latest completed stock session")
    cutoff = datetime.combine(now.date(), EVALUATION_TIME, tzinfo=JST)
    if not cutoff <= now < datetime.combine(now.date(), time(18), tzinfo=JST):
        raise ValueError("outside the cash index morning evaluation window")
    return previous_session(base_date), cutoff


def market_run_id():
    run_id = os.getenv("CASH_MARKET_RUN_ID")
    if run_id:
        return run_id
    run_id = os.getenv("GITHUB_RUN_ID")
    attempt = os.getenv("GITHUB_RUN_ATTEMPT")
    return f"{run_id}:{attempt}" if run_id and attempt else None


def check_cash_closes(row, base_date, previous_date):
    change = validate_nikkei_cash_closes(row, base_date, previous_date)
    cal = calendar()
    for field, session in (("close_at", base_date), ("previous_close_at", previous_date)):
        stamp = datetime.fromisoformat(row[field])
        if stamp.tzinfo is None or stamp != cal.session_close(pd.Timestamp(session)):
            raise ValueError("cash index timestamp is not the scheduled session close")
    return change


def validate_cash_market(payload, base_date, now=None):
    now = now if now is not None else datetime.now(JST)
    previous_date, cutoff = cash_window(base_date, now)
    run_id = market_run_id()
    if not isinstance(payload, dict) or payload.get("base_date") != base_date.isoformat():
        raise ValueError("market base date mismatch")
    if not run_id or payload.get("run_id") != run_id:
        raise ValueError("market data did not come from this run")
    if payload.get("evaluation_status") != "ok" or payload.get("official_publication_allowed") is not True:
        raise ValueError("market data is not ready for official scoring")
    generated = datetime.fromisoformat(payload["generated_at"])
    if generated.tzinfo is None or not cutoff <= generated <= now:
        raise ValueError("market data generation time is invalid")

    row = payload["cash_index"]
    change = check_cash_closes(row, base_date, previous_date)
    if type(row.get("change_pct")) not in (int, float) or row["change_pct"] != change:
        raise ValueError("cash index price comparison inconsistent")
    return row


def main():
    base_date = date.fromisoformat(os.environ["BASE_DATE"])
    path = Path(os.environ["CASH_MARKET_FILE"])
    if sys.argv[1:] == ["--validate"]:
        validate_cash_market(json.loads(path.read_text(encoding="utf-8")), base_date)
        print("[CASH MARKET VALIDATION OK]")
        return
    if sys.argv[1:]:
        raise SystemExit("Usage: market_data_runner.py [--validate]")

    previous_date, _ = cash_window(base_date, datetime.now(JST))
    row = None
    if os.getenv("NIKKEI_YAHOO_PUBLICATION_ALLOWED") == "true":
        try:
            row = fetch_nikkei_cash_closes(previous_date, base_date)
            cal = calendar()
            row.update(
                derived_publication_allowed=True,
                close_at=cal.session_close(pd.Timestamp(base_date)).isoformat(),
                previous_close_at=cal.session_close(pd.Timestamp(previous_date)).isoformat(),
            )
            check_cash_closes(row, base_date, previous_date)
        except Exception as error:
            print(f"Yahoo cash index unavailable ({type(error).__name__}); checking manual input")
            row = None

    if row is None:
        raw = os.getenv("NIKKEI_CASH_JSON")
        if not raw:
            raise SystemExit("STOP: verified Nikkei cash index input missing")
        try:
            row = json.loads(raw)
        except ValueError:
            raise SystemExit("STOP: invalid Nikkei cash index JSON") from None
        if not isinstance(row, dict) or row.get("source") != "manual":
            raise SystemExit("STOP: manual cash index source required")

    row["change_pct"] = check_cash_closes(row, base_date, previous_date)
    now = datetime.now(JST)
    payload = {
        "base_date": base_date.isoformat(),
        "generated_at": now.isoformat(),
        "run_id": market_run_id(),
        "evaluation_status": "ok",
        "official_publication_allowed": True,
        "cash_index": row,
    }
    validate_cash_market(payload, base_date, now)
    save_json(path, payload)
    print("[CASH MARKET DATA READY]", flush=True)


if __name__ == "__main__":
    main()
