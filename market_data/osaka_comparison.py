"""Osaka comparison A. No network access or publication side effects."""
import math
import re
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

OSAKA_KEY = "nikkei225_futures_osaka"
JST = ZoneInfo("Asia/Tokyo")


def compare_osaka(data, base_date, expected_trading_date):
    if not isinstance(data, dict):
        raise ValueError("invalid input")
    if data.get("evaluation_base_date") != base_date.isoformat():
        raise ValueError("base date mismatch")
    if (
        expected_trading_date <= base_date
        or data.get("trading_date") != expected_trading_date.isoformat()
    ):
        raise ValueError("trading date mismatch")
    if data.get("product") != "OSE_NIKKEI_225_FUTURES_LARGE":
        raise ValueError("Osaka Nikkei 225 large futures required")
    if data.get("source") not in ("nikkei", "jpx", "manual"):
        raise ValueError("recognized source required")
    if data.get("manual_review_required") is not False:
        raise ValueError("manual review is required")
    for key in (
        "official_closes_verified", "ose_trading_date_verified",
        "derived_publication_allowed",
    ):
        if data.get(key) is not True:
            raise ValueError(f"{key} must be confirmed")
    month = data.get("contract_month")
    if not isinstance(month, str) or not re.fullmatch(r"\d{4}-(03|06|09|12)", month):
        raise ValueError("invalid contract month")
    year, contract_month = map(int, month.split("-"))
    months_ahead = (
        (year - expected_trading_date.year) * 12
        + contract_month - expected_trading_date.month
    )
    max_months_ahead = 96 if contract_month in (6, 12) else 18
    if not 0 <= months_ahead <= max_months_ahead:
        raise ValueError("contract month outside the listed range")
    if data.get("day_contract_month") != month:
        raise ValueError("contract mismatch")
    if data.get("comparison_basis") != "night_close_vs_day_close":
        raise ValueError("comparison basis mismatch")

    def timestamp(key):
        try:
            value = datetime.fromisoformat(data[key])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"invalid {key}") from None
        if value.tzinfo is None:
            raise ValueError("timezone required")
        return value.astimezone(JST)

    day = timestamp("day_quote_datetime")
    night = timestamp("quote_datetime")
    if day.date() != base_date or night.date() != base_date + timedelta(days=1):
        raise ValueError("session date mismatch")
    if day.time() != time(15, 45) or night.time() != time(6):
        raise ValueError("closing time mismatch")

    def price(key):
        value = data[key]
        if (
            type(value) not in (int, float)
            or not math.isfinite(value)
            or value <= 0
        ):
            raise ValueError("invalid price")
        return value

    current, previous = price("value"), price("previous_close")
    change = (Decimal(str(current)) / Decimal(str(previous)) - 1) * 100
    if abs(change) >= 5:
        raise ValueError("large change requires review")
    return {
        **data,
        "change": current - previous,
        "change_pct": float(change),
        "contract_month_verified": True,
    }
