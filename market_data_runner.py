
import json
import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd

from market_data.providers import fetch_index_closes
from market_data.external_conditions import COMPONENTS, price, score_external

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


def external_window(base_date, now):
    if not is_session(base_date) or previous_session(now.date()) != base_date:
        raise ValueError("base date is not the latest completed stock session")
    cutoff = datetime.combine(now.date(), EVALUATION_TIME, tzinfo=JST)
    if not cutoff <= now < datetime.combine(now.date(), time(18), tzinfo=JST):
        raise ValueError("outside the external market morning evaluation window")
    return cutoff


def us_sessions(cutoff, vix=False):
    cal = xcals.get_calendar("XNYS")
    us_day = cutoff.astimezone(ZoneInfo("America/New_York")).date()
    delay = timedelta(minutes=15 if vix else 0)
    sessions = cal.sessions_in_range(
        pd.Timestamp(us_day - timedelta(days=16)), pd.Timestamp(us_day)
    )
    completed = [(session.date(), cal.session_close(session) + delay)
                 for session in sessions if cal.session_close(session) + delay <= cutoff]
    return completed[-2:]


def market_run_id():
    if run_id := os.getenv("EXTERNAL_MARKET_RUN_ID"):
        return run_id
    run_id = os.getenv("GITHUB_RUN_ID")
    attempt = os.getenv("GITHUB_RUN_ATTEMPT")
    return f"{run_id}:{attempt}" if run_id and attempt else None


def check_nikkei(row, base_date, cutoff):
    night_at = datetime.combine(base_date + timedelta(days=1), time(6), tzinfo=JST)
    trading_date = next_session(base_date)
    if (trading_date - base_date).days != (3 if base_date.weekday() == 4 else 1):
        raise ValueError("holiday gap requires verified overnight session mapping")
    if (
        trading_date != cutoff.date() or row.get("trading_date") != trading_date.isoformat()
        or row.get("product") != "OSE_NIKKEI_225_FUTURES_LARGE"
        or row.get("source") not in ("nikkei", "jpx", "manual")
        or not isinstance(row.get("source_name"), str) or not row["source_name"].strip()
        or row.get("contract_id_verified") is not True
        or not isinstance(row.get("contract_id"), str) or not row["contract_id"].strip()
        or row.get("comparison_symbol") != "^N225"
        or row.get("comparison_source") not in ("yahoo_finance", "manual")
        or row.get("comparison_date") != base_date.isoformat()
        or datetime.fromisoformat(row["close_at"]) != night_at
        or datetime.fromisoformat(row["comparison_close_at"]) != calendar().session_close(pd.Timestamp(base_date))
        or night_at > cutoff
    ):
        raise ValueError("Nikkei overnight futures or cash close is unverified")


def check_component(key, row, base_date, cutoff, generated):
    if (
        row.get("publication_allowed") is not True
        or row.get("official_close_verified") is not True
        or row.get("base_date") != base_date.isoformat()
    ):
        raise ValueError(f"{key}: closing data or publication rights unverified")
    observed = datetime.fromisoformat(row["retrieved_at"])
    if not cutoff <= observed <= generated:
        raise ValueError(f"{key}: retrieval time invalid")
    price(row["close"])
    if key == "nikkei_basis":
        check_nikkei(row, base_date, cutoff)
        if abs((price(row["close"]) / price(row["comparison_close"]) - 1) * 100) >= 5:
            raise ValueError("Nikkei basis requires manual review")
    else:
        (previous, previous_at), (latest, close_at) = us_sessions(cutoff, key == "vix")
        if (
            row.get("symbol") != COMPONENTS[key][1] or row.get("source") != "yahoo_finance"
            or row.get("session_date") != latest.isoformat()
            or datetime.fromisoformat(row["close_at"]) != close_at
            or (key != "vix" and (
                row.get("comparison_date") != previous.isoformat()
                or datetime.fromisoformat(row["comparison_close_at"]) != previous_at
            ))
        ):
            raise ValueError(f"{key}: US sessions or ticker do not match")
    if key != "vix":
        price(row["comparison_close"])


def external_missing(path, expected_date):
    """Expose only coverage metadata from this run's failed collection."""
    path = path or os.getenv("EXTERNAL_MARKET_FILE")
    if not path or not market_run_id():
        return {}
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    if (
        not isinstance(payload, dict) or payload.get("base_date") != expected_date
        or payload.get("run_id") != market_run_id() or payload.get("evaluation_status") != "stopped"
    ):
        return {}
    missing = payload.get("external_missing_components")
    if not isinstance(missing, list) or not all(isinstance(key, str) and key in COMPONENTS for key in missing):
        return {}
    return {
        "external_missing_components": missing,
        "external_coverage_pct": sum(weight for key, (_, _, weight) in COMPONENTS.items() if key not in missing),
    }


def validate_external_market(payload, base_date, now=None):
    now = now if now is not None else datetime.now(JST)
    cutoff = external_window(base_date, now)
    run_id = market_run_id()
    if not isinstance(payload, dict) or payload.get("base_date") != base_date.isoformat():
        raise ValueError("market base date mismatch")
    if not run_id or payload.get("run_id") != run_id:
        raise ValueError("market data did not come from this run")
    if payload.get("evaluation_status") != "ok" or payload.get("official_publication_allowed") is not True:
        raise ValueError("external market data is incomplete")
    generated = datetime.fromisoformat(payload["generated_at"])
    if not cutoff <= generated <= now:
        raise ValueError("market data generation time is invalid")
    rows = payload["components"]
    if not isinstance(rows, dict) or set(rows) != set(COMPONENTS):
        raise ValueError("all external market components are required")
    for key, row in rows.items():
        check_component(key, row, base_date, cutoff, generated)
    return score_external(rows)


def collect_us(key, base_date, cutoff):
    symbol = COMPONENTS[key][1]
    (previous, previous_at), (latest, close_at) = us_sessions(cutoff, key == "vix")
    sessions = [latest] if key == "vix" else [previous, latest]
    closes = fetch_index_closes(symbol, sessions)
    row = {
        "symbol": symbol, "source": "yahoo_finance", "base_date": base_date.isoformat(),
        "session_date": latest.isoformat(), "close": closes[-1], "close_at": close_at.isoformat(),
        "official_close_verified": True, "publication_allowed": True,
    }
    if key != "vix":
        row.update(comparison_close=closes[0], comparison_date=previous.isoformat(),
                   comparison_close_at=previous_at.isoformat())
    return row


def collect_nikkei(base_date, cutoff, yahoo_allowed):
    row = json.loads(os.getenv("NIKKEI_OVERNIGHT_JSON") or "{}")
    if not isinstance(row, dict) or row.get("base_date") != base_date.isoformat():
        raise ValueError("verified Nikkei overnight input missing")
    # Do not carry arbitrary fields from the private input into published JSON.
    fields = (
        "base_date", "trading_date", "product", "source", "source_name",
        "contract_id", "contract_id_verified", "close", "close_at",
        "comparison_close", "comparison_symbol", "comparison_source",
        "comparison_date", "comparison_close_at", "official_close_verified", "publication_allowed",
    )
    row = {key: row[key] for key in fields if key in row}
    if "comparison_close" not in row and yahoo_allowed:
        row["comparison_close"], = fetch_index_closes("^N225", [base_date])
        row.update(
            comparison_symbol="^N225", comparison_source="yahoo_finance",
            comparison_date=base_date.isoformat(),
            comparison_close_at=calendar().session_close(pd.Timestamp(base_date)).isoformat(),
        )
    if row.get("comparison_source") == "yahoo_finance" and not yahoo_allowed:
        raise ValueError("Yahoo publication permission required")
    return row


def main():
    base_date = date.fromisoformat(os.environ["BASE_DATE"])
    path = Path(os.environ["EXTERNAL_MARKET_FILE"])
    if sys.argv[1:] == ["--validate"]:
        validate_external_market(json.loads(path.read_text(encoding="utf-8")), base_date)
        print("[EXTERNAL MARKET VALIDATION OK]")
        return
    if sys.argv[1:]:
        raise SystemExit("Usage: market_data_runner.py [--validate]")

    cutoff = external_window(base_date, datetime.now(JST))
    yahoo_allowed = os.getenv("EXTERNAL_YAHOO_PUBLICATION_ALLOWED") == "true"
    rows = {}
    for key in COMPONENTS:
        try:
            if key == "nikkei_basis":
                row = collect_nikkei(base_date, cutoff, yahoo_allowed)
            elif yahoo_allowed:
                row = collect_us(key, base_date, cutoff)
            else:
                continue
            retrieved = datetime.now(JST)
            row["retrieved_at"] = retrieved.isoformat()
            check_component(key, row, base_date, cutoff, retrieved)
            rows[key] = row
        except Exception as error:
            print(f"External component unavailable: {key} ({type(error).__name__})")

    missing = [key for key in COMPONENTS if key not in rows]
    now = datetime.now(JST)
    payload = {
        "base_date": base_date.isoformat(), "generated_at": now.isoformat(),
        "run_id": market_run_id(), "evaluation_status": "stopped" if missing else "ok",
        "official_publication_allowed": not missing, "components": rows,
        "external_missing_components": missing,
    }
    if missing:
        save_json(path, payload)
        raise SystemExit("STOP: required external components missing: " + ", ".join(missing))
    validate_external_market(payload, base_date, now)
    save_json(path, payload)
    print("[EXTERNAL MARKET DATA READY]", flush=True)


if __name__ == "__main__":
    main()
