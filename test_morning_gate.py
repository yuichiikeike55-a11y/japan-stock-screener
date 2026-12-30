from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import unittest
from unittest.mock import patch
import pandas as pd
import morning_gate as m

class FakeCalendar:
    def __init__(self):
        self.days = pd.DatetimeIndex(["2026-12-29", "2026-12-30", "2027-01-04"])
    def is_session(self, day): return day in self.days
    def sessions_in_range(self, start, end): return self.days[(self.days >= start) & (self.days <= end)]
class Scheduling(unittest.TestCase):
    def setUp(self):
        self.cal = FakeCalendar()
        self.now = datetime.fromisoformat("2027-01-04T06:15:00+09:00")
    def test_primary_refresh(self):
        x=m.decide(self.now,m.PRIMARY,self.cal,check=lambda *a: True)
        self.assertEqual(x,dict(should_run=True,base_date="2026-12-30",reason="primary_morning_refresh"))
    def test_retries_skip_verified(self):
        for cron in m.RETRIES:
            self.assertFalse(m.decide(self.now,cron,self.cal,check=lambda *a: True)["should_run"])
    def test_retries_when_incomplete(self):
        for exc in (FileNotFoundError(), ValueError(), KeyError(), TypeError()):
            with self.subTest(exc=exc):
                def bad(*args): raise exc
                for cron in m.RETRIES:
                    x=m.decide(self.now,cron,self.cal,check=bad)
                    self.assertTrue(x["should_run"]);self.assertEqual(x["base_date"],"2026-12-30")
    def test_no_holiday_or_late(self):
        for day in ("2026-12-31T06:15:00+09:00","2027-01-01T07:15:00+09:00",
                    "2027-01-04T09:00:00+09:00"):
            for cron in m.ALL_MORNING:
                self.assertFalse(m.decide(datetime.fromisoformat(day),cron,self.cal,check=lambda *a: True)["should_run"])
    def test_unknown_cron(self):
        with self.assertRaises(ValueError):m.decide(self.now,"unknown",self.cal)
    def test_calendar_failure_is_not_guessed(self):
        with self.assertRaises(RuntimeError):m.decide(self.now,m.RETRIES[0],SimpleNamespace(is_session=lambda *_: (_ for _ in ()).throw(RuntimeError())))
    def test_missing_then_invalid_metadata(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            with self.assertRaises(FileNotFoundError):m.verified("2026-12-30",self.now,root)
            (root/"strategy_hits_base_85_latest.json").write_text(json.dumps(dict(base_date="2026-12-29")))
            (root/"sector_indices_latest.json").write_text("{}")
            with self.assertRaises(ValueError):m.verified("2026-12-30",self.now,root)
    def test_time_bounds(self):
        for t in ("2026-12-30T14:00:00+09:00","2027-01-04T06:16:00+09:00","2026-12-30T18:30:00"):
            with self.assertRaises(ValueError):m.check_time(t,"2026-12-30",self.now)
        m.check_time("2026-12-30T18:30:00+09:00","2026-12-30",self.now)
    def test_production_validators_called(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp); base="2026-12-30"; stamp="2026-12-30T18:30:00+09:00"
            r=dict(base_date=base,generated_at=stamp,score_model="base_85_market_addon_15",max_score=85,official_publication_allowed=True)
            (root/"strategy_hits_base_85_latest.json").write_text(json.dumps(r))
            (root/"sector_indices_latest.json").write_text(json.dumps(dict(generated_at=stamp)))
            with patch("phase_one.check_official") as a,patch("trend_contract.verify_sector_snapshot",return_value={}) as b,patch("trend_contract.validate_ranking_trends") as c:
                self.assertTrue(m.verified(base,self.now,root))
                a.assert_called_once_with(r); b.assert_called_once();c.assert_called_once_with(r,True,{})
                a.side_effect=ValueError("malformed")
                with self.assertRaises(ValueError):m.verified(base,self.now,root)
if __name__=="__main__": unittest.main()
