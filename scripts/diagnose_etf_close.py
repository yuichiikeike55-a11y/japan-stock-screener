"""Read-only ETF data availability probe. Never writes screening outputs."""
import argparse
from collections import Counter
from datetime import date, datetime, time, timedelta
import math
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ETF_SYMBOLS = [f"{code}.T" for code in range(1617, 1634)] + ["2644.T"]
SYMBOLS = ETF_SYMBOLS + ["7203.T"]  # single-stock control
FIELDS = ("Open", "High", "Low", "Close", "Volume")


def finite(value):
    try:
        return math.isfinite(float(value))
    except (ValueError, TypeError):
        return False


def status_for_day(frame, symbol, day):
    """Inspect the exact daily bar; adjusted close is never a substitute."""
    if frame is None or frame.empty:
        return "empty"
    frame = frame.copy()
    if isinstance(frame.columns, pd.MultiIndex):
        levels = [i for i in range(frame.columns.nlevels)
                  if symbol in frame.columns.get_level_values(i)]
        if len(levels) != 1:
            return "unexpected_columns"
        frame = frame.xs(symbol, axis=1, level=levels[0])
    if not set(FIELDS).issubset(frame.columns) or not frame.columns.is_unique:
        return "unexpected_columns"
    idx = pd.DatetimeIndex(pd.to_datetime(frame.index))
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Tokyo").tz_localize(None)
    frame.index = idx.normalize()
    bars = frame.loc[frame.index == pd.Timestamp(day)]
    if len(bars) != 1:
        return "missing_date" if bars.empty else "duplicate_date"
    row = bars.iloc[0]
    o, h, l, c, v = (row[k] for k in FIELDS)
    if not finite(c):
        adj = row.get("Adj Close")
        return "missing_close_adj_present" if finite(adj) and float(adj) > 0 else "missing_close"
    if not all(finite(x) for x in (o, h, l, c, v)):
        return "missing_other_ohlcv"
    o, h, l, c, v = map(float, (o, h, l, c, v))
    if not (0 < l <= min(o, c) <= max(o, c) <= h and v >= 0):
        return "invalid_ohlcv"
    return "valid"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dates", nargs="+", type=date.fromisoformat)
    args = parser.parse_args()
    days = sorted(set(args.dates))
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    if any(d > now.date() or (d == now.date() and now.time() < time(16)) for d in days):
        parser.error("diagnostic dates must be past dates or today after 16:00 JST")
    import yfinance as yf

    start, end = (days[0] - timedelta(days=850)).isoformat(), (days[-1] + timedelta(days=1)).isoformat()
    recent = (days[0] - timedelta(days=14)).isoformat()
    # Same instrument, dates and unadjusted daily price basis in every probe.
    # Keep all NaN rows for diagnosis; no filling, repairs or publishing.
    methods = {
        "download_long": lambda s: yf.download(s, start=start, end=end, interval="1d", auto_adjust=False, progress=False, threads=False, keepna=True),
        "history_recent": lambda s: yf.Ticker(s).history(start=recent, end=end, interval="1d", auto_adjust=False, repair=False, keepna=True),
        "history_period": lambda s: yf.Ticker(s).history(period="1mo", interval="1d", auto_adjust=False, repair=False, keepna=True),
    }
    counts = {(m, d): Counter() for m in methods for d in days}
    controls = {}
    print(f"yfinance={yf.__version__} pandas={pd.__version__}", flush=True)
    print("Availability only; no prices or ranking files are written.", flush=True)
    for symbol in SYMBOLS:
        for method, fetch in methods.items():
            try:
                frame = fetch(symbol)
                outcomes = {day: status_for_day(frame, symbol, day) for day in days}
            except Exception as exc:
                outcomes = dict.fromkeys(days, f"error_{type(exc).__name__}")
            for day, status in outcomes.items():
                print(f"{day} {symbol} {method}: {status}", flush=True)
                if symbol in ETF_SYMBOLS:
                    counts[method, day][status] += 1
                else:
                    controls[method, day] = status
    report = [f"## ETF close availability (yfinance {yf.__version__})", "",
              "Read-only probe; valid means unadjusted OHLCV passed basic checks, not official publication approval.", "",
              "|Date|Route|Valid ETFs|ETF failure types|Stock control|", "|---|---|---:|---|---|"]
    for (method, day), counter in counts.items():
        failed = ", ".join(f"{s}: {n}" for s, n in sorted(counter.items()) if s != "valid") or "none"
        report.append(f"|{day}|{method}|{counter['valid']}/18|{failed}|{controls[method, day]}|")
    summary = "\n".join(report)
    print(summary, flush=True)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as out:
            out.write(summary + "\n")


if __name__ == "__main__":
    main()
