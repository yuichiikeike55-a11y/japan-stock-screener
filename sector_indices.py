
"""
18セクター指数取得・指標生成。

TOPIX-17連動ETF 17銘柄 + 半導体ETF 2644.T。

- BASE_DATE時点のデータだけで計算
- 取得失敗時は再試行
- 18セクターの基準日一致を確認
- 品質警告を保存
- 不完全な結果は正式latestへ公開しない
- 失敗内容は別JSONに保存
"""

import json
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf


OUTPUT_DIR = Path("output")
HISTORY_DIR = OUTPUT_DIR / "sector_history"
LATEST_FILE = OUTPUT_DIR / "sector_indices_latest.json"
STATUS_FILE = OUTPUT_DIR / "sector_indices_status.json"

RETRY_COUNT = 3
RETRY_SECONDS = 10

SECTOR_NAMES = [
    "食品",
    "エネルギー資源",
    "建設・資材",
    "素材・化学",
    "医薬品",
    "自動車・輸送機",
    "鉄鋼・非鉄",
    "機械",
    "電機・精密",
    "情報通信・サービスその他",
    "電力・ガス",
    "運輸・物流",
    "商社・卸売",
    "小売",
    "銀行",
    "金融（除く銀行）",
    "不動産",
]

SECTORS = [
    {
        "sector": name,
        "symbol": f"{1617 + index}.T",
        "name": f"NEXT FUNDS {name}(TOPIX-17)ETF",
        "proxy_type": "ETF",
    }
    for index, name in enumerate(SECTOR_NAMES)
]

SECTORS.append(
    {
        "sector": "半導体",
        "symbol": "2644.T",
        "name": "Global X 半導体関連-日本株式 ETF",
        "proxy_type": "ETF",
    }
)


def safe_float(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")

    try:
        temporary.write_text(
            json.dumps(
                data,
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


def calc_rsi(close, period=14):
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period,
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period,
    ).mean()

    rs = avg_gain / avg_loss
    result = 100 - 100 / (1 + rs)

    result = result.mask(
        (avg_loss == 0) & (avg_gain > 0),
        100,
    )
    result = result.mask(
        (avg_loss == 0) & (avg_gain == 0),
        50,
    )

    return result



def validate_ohlcv(df):
    x = df.copy()
    flags = []

    for col in [
        "Open",
        "High",
        "Low",
        "Close",
        "Volume",
    ]:
        x[col] = pd.to_numeric(
            x[col],
            errors="coerce",
        )

    invalid_price = (
        (~np.isfinite(x[["Open", "High", "Low", "Close"]]).all(axis=1))
        | (x["Open"] <= 0)
        | (x["High"] <= 0)
        | (x["Low"] <= 0)
        | (x["Close"] <= 0)
        | (x["High"] < x["Low"])
        | (x["High"] < x["Open"])
        | (x["High"] < x["Close"])
        | (x["Low"] > x["Open"])
        | (x["Low"] > x["Close"])
    )

    if invalid_price.any():
        flags.append("invalid_ohlc")
        x.loc[invalid_price, "Close"] = np.nan

    invalid_volume = (
        (x["Volume"] < 0)
        | (~np.isfinite(x["Volume"]))
    )

    if invalid_volume.any():
        flags.append("invalid_volume")
        x.loc[invalid_volume, "Volume"] = np.nan

    x = x.dropna(subset=["Close"])

    return x, flags


def repair_1629_split_bars(df):
    # 1629 split 1:500. The provider double-adjusted these two OHLCV bars.
    # https://nextfunds.jp/news/2026/pd_260330a.html
    split_ratio = 500
    prices = ["Open", "High", "Low", "Close"]
    malformed = {
        "2026-03-30": [0.566, 0.5796, 0.5282, 0.5676],
        "2026-03-31": [0.5738, 0.5738, 0.5498, 0.5498],
    }

    for date, values in malformed.items():
        session = pd.Timestamp(date)
        if session not in df.index:
            continue
        bar = df.loc[session]
        if not isinstance(bar, pd.Series):
            continue
        volume = float(bar["Volume"])
        if not math.isfinite(volume) or volume <= 0 or volume % split_ratio:
            continue
        if not np.allclose(bar[prices].to_numpy(dtype=float), values, rtol=0, atol=1e-6):
            continue

        df.loc[session, prices] = (bar[prices] * split_ratio).round(1)
        df.loc[session, "Volume"] = volume / split_ratio
        print("[SECTOR SPLIT BAR REPAIRED] 1629.T", date, flush=True)

    return df


FIELDS = ["Open", "High", "Low", "Close", "Volume"]


def _fetch(symbol, target, days, end_offset):
    if target is None:
        window = {"period": "2y"}
    else:
        window = {
            "start": str((target - pd.Timedelta(days=days)).date()),
            "end": str((target + pd.Timedelta(days=end_offset)).date()),
        }
    df = yf.download(symbol, interval="1d", auto_adjust=False, progress=False,
                     threads=False, keepna=True, **window)
    if df is None or df.empty:
        raise ValueError("empty download")
    df = df.copy()
    if isinstance(df.columns, pd.MultiIndex):
        df = df.xs(symbol, axis=1, level=1)
    df = df[FIELDS].apply(pd.to_numeric, errors="coerce")
    idx = pd.to_datetime(df.index)
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Tokyo").tz_localize(None)
    df.index = idx.normalize()
    df = df.sort_index()
    if symbol == "1629.T":
        df = repair_1629_split_bars(df)
    if target is not None:
        df = df.loc[:target].copy()
    if df.empty or df.index.has_duplicates or (target is not None and df.index[-1] != target):
        raise ValueError("missing or duplicate trading date")
    return df


def _valid_bar(row):
    o, h, l, c, v = (row[k] for k in FIELDS)
    return (all(math.isfinite(x) for x in (o, h, l, c, v))
            and 0 < l <= min(o, c) <= max(o, c) <= h and v >= 0)


def download_history(symbol):
    raw = os.environ.get("BASE_DATE", "").strip()
    target = pd.Timestamp(raw).normalize() if raw else None
    # Keep the long series. A short retry may replace only a verified daily bar.
    history = None
    errors = []
    routes = [("long", 850, 1), ("recent", 14, 1), ("legacy", 850, 2)]
    for route, days, offset in routes if target is not None else routes[:1]:
        if route == "recent" and history is None:
            continue
        try:
            data = _fetch(symbol, target, days, offset)
            bar = data.iloc[-1]
            print("[ETF]", symbol, route, data.index[-1].date(), bar.to_dict(), flush=True)
            if route != "recent":
                if len(data) < 75:
                    raise ValueError("short history")
                history = data
            if not _valid_bar(bar):
                raise ValueError("invalid OHLCV: " + ",".join(k for k in FIELDS if not math.isfinite(bar[k])))
            if route == "recent":
                original = history.iloc[-1]
                for k in FIELDS:
                    if math.isfinite(original[k]) and not math.isclose(original[k], bar[k], rel_tol=1e-7):
                        raise ValueError("conflicting " + k)
                history.loc[target, FIELDS] = bar[FIELDS]
            history.attrs["retrieval_route"] = route
            return history
        except Exception as exc:
            errors.append(f"{route}: {exc}")
            print("[ETF RETRY]", symbol, errors[-1], flush=True)
    raise ValueError("; ".join(errors))


def trading_sessions(start, end):
    import exchange_calendars as xcals
    sessions = pd.DatetimeIndex(xcals.get_calendar("XTKS").sessions_in_range(start, end))
    if sessions.tz is not None:
        sessions = sessions.tz_localize(None)
    return sessions.normalize()


def retry_required_history(symbol, df, target):
    """Retry an internal missing daily bar with a short, same-provider window.

    Keep the primary full history unchanged unless all required gaps can be
    filled, with matching OHLCV anchors and no conflict with any known field.
    No interpolation, alternate market, or future bar is used. Limit to one
    request per symbol/attempt; existing retry budget still applies.
    """
    if len(df) < 75 or df.index.has_duplicates or df.index[-1] != target:
        return df, ()
    sessions = trading_sessions(df.index[0], target)
    if len(sessions) < 26 or sessions[-1] != target:
        return df, ()
    aligned = df.reindex(sessions)
    valid = aligned[FIELDS].apply(_valid_bar, axis=1)
    recent = valid.tail(26)
    gaps = recent.index[~recent]
    if len(gaps) == 0:
        return df, ()
    dates = tuple(x.strftime("%Y-%m-%d") for x in gaps)
    if not valid.loc[target] or len(gaps) > 2:
        # A missing latest bar remains subject to the original freshness gate.
        return df, ()
    # Include up to 5 preceding and 2 subsequent sessions to verify the
    # price/share basis on both sides. Never request after BASE_DATE.
    first = sessions.get_loc(gaps[0])
    last = sessions.get_loc(gaps[-1])
    if first < 3 or last >= len(sessions)-1:
        return df, ()
    start = sessions[max(0, first-5)]
    end = sessions[min(len(sessions)-1, last+2)]
    days = (end-start).days
    try:
        retry = _fetch(symbol, end, days, 1)
        if (retry.empty or retry.index.has_duplicates or retry.index[-1] != end
                or any(d not in sessions or d < start or d > end for d in retry.index)):
            raise ValueError("short retry session mismatch")
        overlap = [d for d in retry.index if d in df.index and valid.loc[d]
                   and _valid_bar(retry.loc[d])]
        if any(sum(x<d for x in overlap)<3 or sum(x>d for x in overlap)<1 for d in gaps):
            raise ValueError("insufficient matching OHLCV anchors")
        # Compare every returned shared bar and every existing finite field,
        # including incomplete rows. Price tolerance is for floating-point
        # representation only; volume must exactly agree in share units.
        for d in retry.index.intersection(df.index):
            old, new = df.loc[d], retry.loc[d]
            if not _valid_bar(new):
                if valid.loc[d]:
                    raise ValueError("invalid overlapping retry bar")
                continue
            for k in FIELDS:
                if math.isfinite(old[k]):
                    same = old[k] == new[k] if k == "Volume" else math.isclose(
                        old[k],new[k],rel_tol=0,abs_tol=1e-6)
                    if not same:
                        raise ValueError("conflicting observed field: " + k)
        repaired = df.copy()
        for d in gaps:
            if d not in retry.index or not _valid_bar(retry.loc[d]):
                raise ValueError("required day absent in targeted retry")
            if not float(retry.loc[d,"Volume"]).is_integer():
                raise ValueError("nonintegral share volume")
            repaired.loc[d,FIELDS] = retry.loc[d,FIELDS].to_numpy()
        repaired = repaired.sort_index()
        if not repaired.reindex(sessions).tail(26)[FIELDS].apply(_valid_bar,axis=1).all():
            raise ValueError("required window still incomplete")
        repaired.attrs.update(df.attrs)
        repaired.attrs["historical_retry_dates"] = list(dates)
        print("[ETF HISTORICAL RETRY VERIFIED]", symbol, ",".join(dates), flush=True)
        return repaired, dates
    except Exception as exc:
        print("[ETF HISTORICAL RETRY UNAVAILABLE]", symbol, ",".join(dates),
              type(exc).__name__, str(exc), flush=True)
        return df, ()


def align_trading_history(df, target):
    """Use exchange session positions rather than positions of surviving rows.

    26 consecutive valid daily bars are needed for the mandatory sector metrics
    (including current and preceding 25MA). Optional longer metrics become null
    if their actual session windows are incomplete.
    """
    if df.empty or len(df) < 75:
        raise ValueError("insufficient validated daily history")
    sessions = trading_sessions(df.index[0], target)
    if len(sessions) < 26 or sessions[-1] != target:
        raise ValueError("invalid target trading session")
    aligned = df.reindex(sessions)
    valid = aligned[FIELDS].apply(_valid_bar, axis=1)
    recent = valid.tail(26)
    if not recent.all():
        missing = ",".join(d.strftime("%Y-%m-%d") for d in recent.index[~recent])
        raise ValueError("invalid or missing required sector history sessions: " + missing)
    flags = []
    if not valid.all():
        flags.append("history_gap_outside_required_window")
        # Keep date positions, but never let an invalid bar enter a rolling metric.
        aligned.loc[~valid, FIELDS] = np.nan
    return aligned, flags

def calculate_metrics(df):
    x = df.copy()

    close = x["Close"]
    high = x["High"]
    low = x["Low"]
    volume = x["Volume"]

    x["ma5"] = close.rolling(5).mean()
    x["ma25"] = close.rolling(25).mean()
    x["ma75"] = close.rolling(75).mean()
    x["rsi14"] = calc_rsi(close, 14)
    if close.isna().any():
        x["rsi14"] = np.nan

    x["high20"] = high.rolling(20).max()
    x["low20"] = low.rolling(20).min()
    x["high52"] = high.rolling(252).max()
    x["low52"] = low.rolling(252).min()

    x["avg_volume_5d"] = volume.rolling(5).mean()
    x["avg_volume_20d"] = volume.rolling(20).mean()

    return x


def gap_pct(value, base):
    a = safe_float(value)
    b = safe_float(base)

    if a is None or b is None or b == 0:
        return None

    return (a / b - 1) * 100


def build_latest_record(info, df, flags):
    if len(df) < 75:
        raise RuntimeError(
            f"not enough history: {len(df)} rows"
        )

    x = calculate_metrics(df)
    current = x.iloc[-1]
    previous = x.iloc[-2]

    close = safe_float(current["Close"])
    previous_close = safe_float(previous["Close"])

    if close is None or previous_close is None:
        raise RuntimeError("invalid latest close")

    ma5 = safe_float(current["ma5"])
    ma25 = safe_float(current["ma25"])
    ma75 = safe_float(current["ma75"])
    ma25_previous = safe_float(previous["ma25"])

    ma25_slope = (
        ma25 - ma25_previous
        if ma25 is not None
        and ma25_previous is not None
        else None
    )

    direction = None

    if ma25_slope is not None:
        direction = (
            "up" if ma25_slope > 0
            else "down" if ma25_slope < 0
            else "flat"
        )

    high52 = safe_float(current["high52"])
    low52 = safe_float(current["low52"])

    if high52 is not None and high52 < close:
        flags.append("invalid_high52_below_close")
        high52 = None

    if low52 is not None and low52 > close:
        flags.append("invalid_low52_above_close")
        low52 = None

    if low52 is not None and low52 < close * 0.1:
        flags.append("invalid_low52_extreme_outlier")
        low52 = None

    volume = safe_float(current["Volume"])
    avg20 = safe_float(current["avg_volume_20d"])

    return {
        "sector": info["sector"],
        "symbol": info["symbol"],
        "name": info["name"],
        "proxy_type": info["proxy_type"],
        "source": "yfinance",
        "base_date": df.index[-1].strftime("%Y-%m-%d"),
        "data_quality_status": (
            "warning" if flags else "ok"
        ),
        "data_quality_flags": list(dict.fromkeys(flags)),
        "open": safe_float(current["Open"]),
        "high": safe_float(current["High"]),
        "low": safe_float(current["Low"]),
        "close": close,
        "volume": volume,
        "ma5": ma5,
        "ma25": ma25,
        "ma75": ma75,
        "ma25_previous": ma25_previous,
        "ma25_slope": safe_float(ma25_slope),
        "ma25_direction": direction,
        "ma5_gap_pct": gap_pct(close, ma5),
        "ma25_gap_pct": gap_pct(close, ma25),
        "ma75_gap_pct": gap_pct(close, ma75),
        "rsi14": safe_float(current["rsi14"]),
        "high20": safe_float(current["high20"]),
        "low20": safe_float(current["low20"]),
        "high52": high52,
        "low52": low52,
        "high20_gap_pct": gap_pct(
            close, current["high20"]
        ),
        "high52_gap_pct": gap_pct(close, high52),
        "return_1d_pct": gap_pct(
            close, previous_close
        ),
        "return_5d_pct": (
            gap_pct(close, x.iloc[-6]["Close"])
            if len(x) >= 6 else None
        ),
        "return_20d_pct": (
            gap_pct(close, x.iloc[-21]["Close"])
            if len(x) >= 21 else None
        ),
        "avg_volume_5d": safe_float(
            current["avg_volume_5d"]
        ),
        "avg_volume_20d": avg20,
        "volume_ratio_20d": (
            volume / avg20
            if volume is not None
            and avg20 is not None
            and avg20 > 0
            else None
        ),
    }


def build_history_records(df):
    rows = []

    for index, row in df.tail(300).iterrows():
        rows.append({
            "date": index.strftime("%Y-%m-%d"),
            "open": safe_float(row["Open"]),
            "high": safe_float(row["High"]),
            "low": safe_float(row["Low"]),
            "close": safe_float(row["Close"]),
            "volume": safe_float(row["Volume"]),
        })

    return rows


def main(cache=None):
    cache = {} if cache is None else cache
    raw_date = os.getenv("BASE_DATE", "").strip()

    requested_date = (
        pd.Timestamp(raw_date).normalize()
        if raw_date else None
    )

    latest_results = []
    failures = []
    history_payloads = []

    for info in SECTORS:
        symbol = info["symbol"]

        try:
            print(
                "Downloading:",
                symbol,
                info["sector"],
                flush=True,
            )

            key = (requested_date, symbol)
            df = cache.get(key)
            if df is None:
                df = download_history(symbol)
            route = df.attrs.get("retrieval_route", "unknown")
            original = df.copy()

            # 要求日より後のデータは計算に混ぜない
            if requested_date is not None:
                df = df.loc[
                    df.index <= requested_date
                ].copy()

                if df.empty:
                    raise RuntimeError(
                        "no data on or before BASE_DATE"
                    )

                if df.index[-1] != requested_date:
                    raise RuntimeError(
                        "BASE_DATE bar missing; "
                        f"latest={df.index[-1].date()}"
                    )


            target = requested_date if requested_date is not None else df.index[-1]
            # Work on the raw primary response so partially populated finite
            # fields can be checked, before quality filtering drops rows.
            # Cached successful results already have a complete window.
            if key not in cache and requested_date is not None:
                df, _ = retry_required_history(symbol, df, target)
                original = df.copy()
            repair_dates = df.attrs.get("historical_retry_dates", [])

            raw_target = (
                df.loc[requested_date].to_dict()
                if requested_date is not None
                and requested_date in df.index
                else None
            )

            df, flags = validate_ohlcv(df)

            if (
                requested_date is not None
                and requested_date not in df.index
            ):
                raise RuntimeError(
                    "BASE_DATE bar invalid after quality checks; "
                    f"raw_ohlcv={raw_target}; "
                    f"quality_flags={flags}"
                )


            if df.empty:
                raise RuntimeError(
                    "no valid OHLCV data"
                )

            if (
                requested_date is not None
                and df.index[-1] != requested_date
            ):
                raise RuntimeError(
                    "BASE_DATE bar invalid after quality checks"
                )

            target = requested_date if requested_date is not None else df.index[-1]
            df, history_flags = align_trading_history(df, target)
            flags.extend(history_flags)
            record = build_latest_record(
                info, df, flags
            )

            record["history_validation"] = "xtks_consecutive_v1"
            record["retrieval_route"] = route
            record["historical_retry_dates"] = list(repair_dates)
            cache[key] = original
            latest_results.append(record)

            history_payloads.append((
                HISTORY_DIR / (
                    symbol.replace(".", "_") + ".json"
                ),
                {
                    "sector": info["sector"],
                    "symbol": symbol,
                    "name": info["name"],
                    "proxy_type": info["proxy_type"],
                    "source": "yfinance",
                    "base_date": record["base_date"],
                    "generated_at": datetime.now(
                        timezone.utc
                    ).isoformat(),
                    "historical_retry_dates": list(repair_dates),
                    "history": build_history_records(df),
                },
            ))

        except Exception as exc:
            print(
                "FAILED:", symbol, str(exc),
                flush=True,
            )

            failures.append({
                "sector": info["sector"],
                "symbol": symbol,
                "error": str(exc),
            })
    
    dates = {
        item["base_date"]
        for item in latest_results
    }

    expected = (
        requested_date.strftime("%Y-%m-%d")
        if requested_date is not None else None
    )

    complete = (
        len(latest_results) == 18
        and len(failures) == 0
        and len(dates) == 1
        and (
            expected is None
            or dates == {expected}
        )
    )

    status = {
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "requested_base_date": expected,
        "evaluation_status": (
            "ok" if complete else "unavailable"
        ),
        "sector_count": 18,
        "processed_count": len(latest_results),
        "failure_count": len(failures),
        "observed_base_dates": sorted(dates),
        "failures": failures,
    }

    atomic_json(STATUS_FILE, status)

    partial_payload = {
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "publication_status": "provisional",
        "requested_base_date": expected,
        "sector_count": 18,
        "processed_count": len(latest_results),
        "failure_count": len(failures),
        "observed_base_dates": sorted(dates),
        "results": latest_results,
        "failures": failures,
    }

    atomic_json(
        OUTPUT_DIR / "sector_indices_provisional_latest.json",
        partial_payload,
    )


    
    if not complete:
        # 以前の正常データを今回の結果と誤認させない。
        # screener側でも必ずBASE_DATEを照合する。
        raise RuntimeError(
            "18-sector data incomplete or date mismatch. "
            f"processed={len(latest_results)}/18, "
            f"failures={len(failures)}, "
            f"dates={sorted(dates)}. "
            "Official latest file was not overwritten."
        )

    payload = {
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "sector_count": 18,
        "processed_count": 18,
        "failure_count": 0,
        "latest_base_date": next(iter(dates)),
        "results": latest_results,
        "failures": [],
    }

    # 完全な18セクターが揃ってから公開する
    for path, history in history_payloads:
        atomic_json(path, history)

    atomic_json(LATEST_FILE, payload)

    print("=== COMPLETE ===")
    print("Base date:", payload["latest_base_date"])
    print("Processed: 18/18")
    print("Failures: 0")



if __name__ == "__main__":
    import time

    max_attempts = int(os.environ.get("SECTOR_MAX_ATTEMPTS", "3"))
    if max_attempts < 1:
        raise ValueError("SECTOR_MAX_ATTEMPTS must be positive")
    cache = {}
    retry_seconds = 300

    for attempt in range(1, max_attempts + 1):
        print(
            f"\n=== SECTOR ATTEMPT "
            f"{attempt}/{max_attempts} ===",
            flush=True,
        )

        try:
            main(cache)
            print(
                "SECTOR DATA READY: "
                "18 sectors validated",
                flush=True,
            )
            break

        except RuntimeError as exc:
            print(
                f"SECTOR ATTEMPT FAILED: {exc}",
                flush=True,
            )

            if attempt == max_attempts:
                raise

            print(
                f"Retrying in {retry_seconds} seconds...",
                flush=True,
            )
            time.sleep(retry_seconds)

