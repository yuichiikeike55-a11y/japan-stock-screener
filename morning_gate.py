"""Read-only pre-open scheduler gate for the private official 85-point ranking.
Does not publish or relax any valuation rule. Missing/malformed data requests a
bounded scheduled rerun. Calendar failure fails closed, not inferred from weekday.
"""
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import os

JST = ZoneInfo("Asia/Tokyo")
PRIMARY = "45 20 * * 0-4"
RETRIES = ("15 21 * * 0-4", "45 21 * * 0-4", "15 22 * * 0-4")
ALL_MORNING = (PRIMARY, *RETRIES)

def current_base(now, calendar):
    """Previous exchange session, but only on actual pre-open trading days."""
    import pandas as pd
    now = now.astimezone(JST)
    today = pd.Timestamp(now.date())
    if not calendar.is_session(today) or now.hour >= 9:
        return None
    sessions = calendar.sessions_in_range(today - pd.Timedelta(days=30),
                                          today - pd.Timedelta(days=1))
    if len(sessions) == 0:
        raise ValueError("calendar has no prior session")
    return sessions[-1].date().isoformat()

def load(path):
    return json.loads(path.read_text(encoding="utf-8"))

def check_time(value, base, now):
    t = datetime.fromisoformat(value)
    if t.tzinfo is None:
        raise ValueError("timezone required")
    close = datetime.fromisoformat(base + "T15:30:00+09:00")
    if not close <= t <= now:
        raise ValueError("generation time outside valid bounds")

def verified(base, now, root=Path("output")):
    """Use exactly the production 85 validator plus mandatory trend contract."""
    import phase_one
    from trend_contract import verify_sector_snapshot, validate_ranking_trends
    root = Path(root)
    r = load(root / "strategy_hits_base_85_latest.json")
    s = load(root / "sector_indices_latest.json")
    if (r.get("base_date") != base or r.get("score_model") != "base_85_market_addon_15"
            or r.get("max_score") != 85 or r.get("official_publication_allowed") is not True):
        raise ValueError("official 85 missing, stale or invalid")
    check_time(r["generated_at"], base, now)
    check_time(s["generated_at"], base, now)
    lookup = verify_sector_snapshot(s, base)
    validate_ranking_trends(r, True, lookup)
    # The production validator uses its ROOT for the same committed stock files.
    old_root = phase_one.ROOT
    try:
        phase_one.ROOT = root
        phase_one.check_official(r)
    finally:
        phase_one.ROOT = old_root
    return True

def decide(now, cron, calendar, root=Path("output"), check=verified):
    if cron not in ALL_MORNING:
        raise ValueError("unexpected morning schedule")
    base = current_base(now, calendar)
    if base is None:
        return dict(should_run=False, base_date="", reason="non_session_or_after_open")
    # Always refresh once in the morning, even if the previous evening succeeded.
    if cron == PRIMARY:
        return dict(should_run=True, base_date=base, reason="primary_morning_refresh")
    try:
        if check(base, now, root) is not True:
            raise ValueError("validator did not approve")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        # Do not log raw financial rows or exception content.
        return dict(should_run=True, base_date=base, reason="official_85_or_sector_missing_invalid")
    return dict(should_run=False, base_date=base, reason="verified_same_session_official_85")

if __name__ == "__main__":
    import exchange_calendars as xcals
    status = decide(datetime.now(JST), os.environ["SCHEDULE_CRON"],
                    xcals.get_calendar("XTKS"))
    print("Morning gate:", status)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
        f.write("should_run=" + str(status["should_run"]).lower() + "\n")
        f.write("base_date=" + status["base_date"] + "\n")
        f.write("reason=" + status["reason"] + "\n")
