
"""
先物市場データ取得。

大阪先物:
    日付付きの検証済みJSONファイルから取得。
    日時不明のYahoo価格は正式評価に使用しない。

CME:
    yfinanceの1時間足と日足を取得。
"""

import json
import os
from datetime import timedelta
from pathlib import Path

import pandas as pd
import yfinance as yf

from market_data.config import NIKKEI_CASH_KEY, NIKKEI_CASH_SYMBOL


def _prepare_dataframe(symbol, df):
    if df is None or df.empty:
        raise RuntimeError(
            f"{symbol}: no data returned"
        )

    df = df.copy()

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df.index = pd.to_datetime(df.index)

    return df.sort_index()



def fetch_yfinance(symbol):
    df = yf.download(
        symbol,
        period="14d",
        interval="1h",
        auto_adjust=False,
        progress=False,
        threads=False,
    )

    return _prepare_dataframe(symbol, df)


def fetch_yfinance_daily(symbol):
    df = yf.download(
        symbol,
        period="10d",
        interval="1d",
        auto_adjust=False,
        progress=False,
        threads=False,
    )

    return _prepare_dataframe(symbol, df)


def fetch_yahoo_japan_osaka_futures(
    symbol="5040469.O",
):
    """
    互換性維持用。

    Yahooの時刻のみの価格は取引年月日を
    確定できないため正式評価に使用しない。
    """
    raise RuntimeError(
        "Osaka futures Yahoo source is disabled: "
        "quote date cannot be verified."
    )


def fetch_verified_osaka_futures(
    base_date,
):
    """
    許諾済みの取得元から作成された
    日付付き大阪先物JSONを読み込む。

    環境変数 OSAKA_FUTURES_FILE で
    入力ファイルを指定できる。
    """

    file_path = Path(
        os.getenv(
            "OSAKA_FUTURES_FILE",
            "input/osaka_futures.json",
        )
    )

    if not file_path.is_file():
        raise RuntimeError(
            "Verified Osaka futures input missing: "
            f"{file_path}"
        )

    with open(file_path, encoding="utf-8") as f:
        data = json.load(f)

    required = (
        "symbol",
        "source",
        "trading_date",
        "contract_month",
        "quote_datetime",
        "value",
        "previous_close",
    )

    missing = [
        field
        for field in required
        if data.get(field) is None
    ]

    if missing:
        raise RuntimeError(
            f"Osaka futures missing fields: {missing}"
        )

    if str(data["trading_date"]) != base_date.isoformat():
        raise RuntimeError(
            "Osaka trading date mismatch: "
            f"expected={base_date} "
            f"actual={data['trading_date']}"
        )

    return data


def fetch_nikkei_cash_closes(previous_date, base_date):
    """Read unadjusted daily closes for the two completed Tokyo sessions."""
    ticker = yf.Ticker(NIKKEI_CASH_SYMBOL)
    history = ticker.history(
        start=previous_date.isoformat(),
        end=(base_date + timedelta(days=1)).isoformat(),
        interval="1d",
        auto_adjust=False,
        raise_errors=True,
        timeout=15,
    )
    metadata = ticker.history_metadata
    if (
        metadata.get("symbol") != NIKKEI_CASH_SYMBOL
        or metadata.get("instrumentType") != "INDEX"
        or metadata.get("exchangeTimezoneName") != "Asia/Tokyo"
    ):
        raise ValueError("unexpected Yahoo index identity")
    if history.index.tz is None or "Close" not in history:
        raise ValueError("Yahoo daily close or timezone missing")
    dates = list(history.index.tz_convert("Asia/Tokyo").date)
    if dates != [previous_date, base_date]:
        raise ValueError("Yahoo close dates do not match the requested sessions")
    return {
        "key": NIKKEI_CASH_KEY,
        "symbol": NIKKEI_CASH_SYMBOL,
        "source": "yahoo_finance",
        "previous_date": previous_date.isoformat(),
        "base_date": base_date.isoformat(),
        "previous_close": float(history["Close"].iloc[0]),
        "close": float(history["Close"].iloc[1]),
        "official_closes_verified": True,
    }


def fetch_index_closes(symbol, sessions):
    """Require the requested dated INDEX observations in the provider's market timezone."""
    ticker = yf.Ticker(symbol)
    result = ticker.history(
        start=sessions[0].isoformat(), end=(sessions[-1] + timedelta(days=1)).isoformat(),
        interval="1d", auto_adjust=False, timeout=15,
    )
    metadata = ticker.history_metadata
    expected_zone = {"^N225": "Asia/Tokyo", "^VIX": "America/Chicago"}.get(
        symbol, "America/New_York"
    )
    if (
        metadata.get("symbol") != symbol or metadata.get("instrumentType") != "INDEX"
        or metadata.get("exchangeTimezoneName") != expected_zone
        or result.empty or "Close" not in result or result.index.tz is None
    ):
        raise ValueError(f"{symbol}: incorrect identity or unavailable close")
    dates = result.index.tz_convert(expected_zone).date
    if len(set(dates)) != len(dates):
        raise ValueError(f"{symbol}: duplicate daily observations")
    closes = dict(zip(dates, result["Close"]))
    return [float(closes[day]) for day in sessions]
