
"""
市場データの鮮度検証。
CME先物の確定済み1時間足を評価する。
"""

import math
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from market_data.config import NIKKEI_CASH_KEY, NIKKEI_CASH_SYMBOL


JST = ZoneInfo("Asia/Tokyo")


def get_latest_trading_date(now):
    if now.weekday() >= 5:
        return now.date() - timedelta(
            days=now.weekday() - 4
        )
    return now.date()



def validate_freshness(
    data,
    max_age_minutes,
    now=None,
):
    """
    CME先物の鮮度検証。

    ・as_of必須
    ・タイムゾーン必須
    ・未来時刻は禁止
    ・指定された最大経過時間以内のみok
    ・古い価格はstale
    ・未検証データをokにしない
    """

    if not isinstance(data, dict):
        raise RuntimeError(
            "CME data must be a dictionary"
        )

    if not data.get("as_of"):
        raise RuntimeError(
            "CME as_of is missing"
        )

    try:
        as_of = datetime.fromisoformat(
            data["as_of"]
        )
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            "Invalid CME as_of timestamp"
        ) from exc

    if as_of.tzinfo is None:
        raise RuntimeError(
            "CME as_of must include timezone"
        )

    if now is None:
        now = datetime.now(JST)

    if now.tzinfo is None:
        raise RuntimeError(
            "Evaluation time must include timezone"
        )

    as_of = as_of.astimezone(JST)
    now = now.astimezone(JST)

    if as_of > now:
        raise RuntimeError(
            "CME quote is after evaluation cutoff"
        )

    age_minutes = (
        now - as_of
    ).total_seconds() / 60

    result = dict(data)

    result["age_minutes"] = round(
        age_minutes,
        1,
    )

    result["as_of_jst"] = as_of.isoformat()

    result["evaluation_time_jst"] = (
        now.isoformat()
    )


    if age_minutes > max_age_minutes:
        result["status"] = "stale"
        result["reason"] = "age_exceeds_max_age"
        result["usable"] = False
    else:
        result["status"] = "ok"
        result["reason"] = "within_age_limit"
        result["usable"] = True

    result["freshness_verified"] = (
        result["status"] == "ok"
    )

    result["contract_month_verified"] = False
    result["contract_month_note"] = (
        "CME continuous futures; individual "
        "contract month not independently verified"
    )

    return result


def validate_nikkei_cash_closes(row, base_date, previous_date):
    if (
        not isinstance(row, dict)
        or row.get("key") != NIKKEI_CASH_KEY
        or row.get("symbol") != NIKKEI_CASH_SYMBOL
        or row.get("source") not in ("yahoo_finance", "manual")
    ):
        raise ValueError("unverified Nikkei 225 cash index identity or source")
    if row.get("base_date") != base_date.isoformat() or row.get("previous_date") != previous_date.isoformat():
        raise ValueError("cash index close dates do not match the stock sessions")
    if row["source"] == "manual" and (not isinstance(row.get("source_name"), str) or not row["source_name"].strip()):
        raise ValueError("manual cash index source name required")
    if row.get("official_closes_verified") is not True:
        raise ValueError("confirmed cash index closes required")
    if row.get("derived_publication_allowed") is not True:
        raise ValueError("permission to publish derived cash index data required")

    close, previous = row.get("close"), row.get("previous_close")
    for price in (close, previous):
        if type(price) not in (int, float) or not math.isfinite(price) or price <= 0:
            raise ValueError("invalid cash index close")
    rate = (Decimal(str(close)) / Decimal(str(previous)) - 1) * 100
    if abs(rate) >= 5:
        raise ValueError("cash index move requires manual review")
    return float(rate)
