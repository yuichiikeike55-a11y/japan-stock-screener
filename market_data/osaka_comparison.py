"""Osaka comparison A. No network access or publication side effects."""
import math
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")

def compare_osaka(data, base_date, expected_trading_date):
    if not isinstance(data, dict):
        raise ValueError("invalid input")
    if data.get("evaluation_base_date") != base_date.isoformat():
        raise ValueError("base date mismatch")
    if expected_trading_date <= base_date or data.get("trading_date") != expected_trading_date.isoformat():
        raise ValueError("trading date mismatch")
    if not isinstance(data.get("source"), str) or not data["source"].strip():
        raise ValueError("source required")
    month = data.get("contract_month")
    if not isinstance(month, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise ValueError("invalid contract month")
    if data.get("day_contract_month") != month:
        raise ValueError("contract mismatch")
    if data.get("comparison_basis") != "night_close_vs_day_close":
        raise ValueError("comparison basis mismatch")
    def timestamp(key):
        value = datetime.fromisoformat(data[key])
        if value.tzinfo is None:
            raise ValueError("timezone required")
        return value.astimezone(JST)
    day = timestamp("day_quote_datetime")
    night = timestamp("quote_datetime")
    if day.date() != base_date or night.date() != base_date + timedelta(days=1):
        raise ValueError("session date mismatch")
    if (day.hour, day.minute) != (15, 45) or (night.hour, night.minute) != (6, 0):
        raise ValueError("closing time mismatch")
    def price(key):
        value = data[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError("invalid price")
        return value
    current, previous = price("value"), price("previous_close")
    change = (current / previous - 1) * 100
    if abs(change) >= 5:
        raise ValueError("large change requires review")
    return {**data, "change": current - previous, "change_pct": change,
            "contract_month_verified": True}
