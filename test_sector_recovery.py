import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import sector_indices as etf
from sector_breadth import publish_breadth

DAY = "2026-12-21"


def prices(close=102):
    idx = pd.bdate_range(end=DAY, periods=260)
    df = pd.DataFrame(dict(Open=100., High=104., Low=99., Close=101., Volume=200.), index=idx)
    df.iloc[-1, 3] = close
    return df


@patch.dict(os.environ, BASE_DATE=DAY)
class TestRecovery(unittest.TestCase):
    def test_recent_only_replaces_missing_close(self):
        full = prices(np.nan)
        full.columns = pd.MultiIndex.from_product([full.columns, ["1617.T"]])
        with patch.object(etf.yf, "download", side_effect=[full, prices().tail(8)]) as get:
            data = etf.download_history("1617.T")
            self.assertEqual(get.call_args_list[0].kwargs["end"], "2026-12-22")
            self.assertEqual(len(data), 260)
            self.assertEqual(data.iloc[-1].Close, 102)
            self.assertEqual(data.attrs["retrieval_route"], "recent")

    def test_conflict_or_stale_never_fills(self):
        bad = prices()
        bad.iloc[-1, 4] = 201
        with patch.object(etf.yf, "download", side_effect=[prices(np.nan), bad, prices().iloc[:-1]]):
            with self.assertRaisesRegex(ValueError, "conflicting Volume"):
                etf.download_history("1617.T")

    def test_legacy_and_date_filter(self):
        df = prices()
        df.loc[pd.Timestamp("2026-12-22")] = [102,104,101,103,220]
        with patch.object(etf.yf, "download", side_effect=[prices(np.nan), prices(150), df]):
            data = etf.download_history("1617.T")
            self.assertEqual(data.attrs["retrieval_route"], "legacy")
            self.assertEqual(data.iloc[-1].Close, 102)

    def test_missing_previous_trading_session_is_rejected(self):
        data = prices()
        target = data.index[-1]
        previous = data.index[-2]
        with patch.object(etf, "trading_sessions", return_value=data.index):
            with self.assertRaisesRegex(ValueError, str(previous.date())):
                etf.align_trading_history(data.drop(previous), target)
            data.loc[previous, "Close"] = np.nan
            with self.assertRaisesRegex(ValueError, str(previous.date())):
                etf.align_trading_history(data, target)

    def test_optional_history_gap_preserves_window_positions(self):
        data = prices()
        target = data.index[-1]
        older = data.index[-35]
        with patch.object(etf, "trading_sessions", return_value=data.index):
            aligned, flags = etf.align_trading_history(data.drop(older), target)
        self.assertIn("history_gap_outside_required_window", flags)
        self.assertTrue(pd.isna(aligned.loc[older, "Close"]))
        metrics = etf.calculate_metrics(aligned)
        self.assertFalse(pd.isna(metrics.iloc[-1].ma25))
        self.assertTrue(pd.isna(metrics.iloc[-1].ma75))
        self.assertTrue(pd.isna(metrics.iloc[-1].high52))

    def test_historical_gap_preserves_official_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            latest = out / "latest.json"
            latest.write_text("old")
            data = prices()
            incomplete = data.drop(data.index[-2])
            with patch.multiple(etf, OUTPUT_DIR=out, HISTORY_DIR=out/"history",
                                LATEST_FILE=latest, STATUS_FILE=out/"status.json"), patch.object(
                    etf, "download_history", return_value=incomplete), patch.object(
                    etf, "_fetch", side_effect=ValueError("synthetic missing day")), patch.object(
                    etf, "trading_sessions", return_value=data.index):
                with self.assertRaises(RuntimeError):
                    etf.main()
                self.assertEqual(latest.read_text(), "old")
                diagnostic = json.loads((out/"status.json").read_text())
                self.assertEqual(diagnostic["failure_count"], 18)
                self.assertIn("required sector history sessions", diagnostic["failures"][0]["error"])

    def test_targeted_retry_fills_missing_internal_day(self):
        data = prices()
        target, gap = data.index[-1], data.index[-4]
        primary = data.drop(gap)
        retry = data.loc[data.index[-9]:data.index[-2]]
        with patch.object(etf, "trading_sessions", return_value=data.index), patch.object(
                etf, "_fetch", return_value=retry) as fetch:
            fixed, dates = etf.retry_required_history("1617.T",primary,target)
            self.assertEqual(dates,(gap.strftime("%Y-%m-%d"),))
            pd.testing.assert_frame_equal(fixed,data,check_freq=False)
            self.assertNotIn(gap,primary.index)
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(fetch.call_args.args[1],data.index[-2])
            verified,_ = etf.align_trading_history(fixed,target)
            self.assertEqual(etf.calculate_metrics(verified).iloc[-1].ma25,
                             etf.calculate_metrics(data).iloc[-1].ma25)

    def test_december_21_gap_retries_only_through_december_23(self):
        # Calendar fixture only: simulates the reported Dec 21 hole on Dec 24.
        idx=pd.bdate_range(end="2026-12-24",periods=260)
        data=pd.DataFrame(dict(Open=100.,High=104.,Low=99.,Close=101.,Volume=200.),index=idx)
        gap=pd.Timestamp("2026-12-21")
        target=pd.Timestamp("2026-12-24")
        retry=data.loc["2026-12-14":"2026-12-23"]
        with patch.object(etf,"trading_sessions",return_value=idx),patch.object(etf,"_fetch",return_value=retry) as get:
            fixed,dates=etf.retry_required_history("1617.T",data.drop(gap),target)
            self.assertEqual(dates,("2026-12-21",))
            self.assertEqual(get.call_args.args,("1617.T",pd.Timestamp("2026-12-23"),9,1))
            pd.testing.assert_frame_equal(fixed,data,check_freq=False)

    def test_partial_or_overlap_conflicts_refuse_entire_repair(self):
        data = prices()
        target, gap = data.index[-1], data.index[-4]
        for conflict in ("partial", "preceding", "subsequent", "volume", "missing"):
            with self.subTest(conflict=conflict):
                primary=data.copy()
                primary.loc[gap,"Close"]=np.nan
                retry=data.loc[data.index[-9]:data.index[-2]].copy()
                if conflict=="partial":
                    retry.loc[gap,"Open"]=101
                elif conflict=="preceding":
                    retry.loc[data.index[-5],"Close"]=102
                elif conflict=="subsequent":
                    retry.loc[data.index[-3],"Close"]=102
                elif conflict=="volume":
                    retry.loc[data.index[-3],"Volume"]=201
                else:
                    retry=retry.drop(gap)
                with patch.object(etf,"trading_sessions",return_value=data.index),patch.object(etf,"_fetch",return_value=retry):
                    fixed,dates=etf.retry_required_history("1617.T",primary,target)
                    self.assertEqual(dates,())
                    pd.testing.assert_frame_equal(fixed,primary)

    def test_no_extra_request_for_complete_or_unrecoverable_current_day(self):
        data=prices()
        target=data.index[-1]
        invalid=data.copy();invalid.loc[target,"Close"]=np.nan
        many=data.drop(data.index[-5:-2])
        with patch.object(etf,"trading_sessions",return_value=data.index),patch.object(etf,"_fetch") as fetch:
            for frame in (data,invalid,many):
                self.assertEqual(etf.retry_required_history("1617.T",frame,target)[1],())
            fetch.assert_not_called()

    def test_all_18_targeted_repairs_generate_verified_snapshot(self):
        data=prices()
        target,gap=data.index[-1],data.index[-4]
        primary=data.drop(gap)
        retry=data.loc[data.index[-9]:data.index[-2]]
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            with patch.multiple(etf,OUTPUT_DIR=out,HISTORY_DIR=out/"history",LATEST_FILE=out/"latest.json",STATUS_FILE=out/"status.json"),patch.object(
                    etf,"download_history",return_value=primary),patch.object(etf,"trading_sessions",return_value=data.index),patch.object(
                    etf,"_fetch",return_value=retry) as fetch:
                etf.main()
                self.assertEqual(fetch.call_count,18)
                snap=json.loads((out/"latest.json").read_text())
                from trend_contract import verify_sector_snapshot
                self.assertEqual(len(verify_sector_snapshot(snap,DAY)),18)
                self.assertTrue(all(r["historical_retry_dates"]==[gap.strftime("%Y-%m-%d")] for r in snap["results"]))
                self.assertTrue(all(r["data_quality_status"]=="ok" for r in snap["results"]))

    def test_retry_failed_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            latest = out / "latest.json"
            latest.write_text("old")
            cache = {}
            with patch.multiple(etf, OUTPUT_DIR=out, HISTORY_DIR=out/"history",
                                LATEST_FILE=latest, STATUS_FILE=out/"status.json"), patch.object(
                    etf, "download_history", side_effect=[prices() for _ in range(17)]
                    + [ValueError("missing"), prices()]) as get, patch.object(etf, "trading_sessions", return_value=prices().index):
                with self.assertRaises(RuntimeError):
                    etf.main(cache)
                self.assertEqual(latest.read_text(), "old")
                etf.main(cache)
                self.assertEqual(get.call_count, 19)
                self.assertEqual(json.loads(latest.read_text())["processed_count"], 18)

    def test_reference_and_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            universe = pd.DataFrame(dict(code=list("12345"), sector17="銀行"))
            metrics = universe.iloc[:4].copy().assign(base_date=DAY, close=[102,99,98,101],
                previous_close=100, ma25=100, ma25_previous=99, volume=20, previous_volume=10)
            path = out / "sector_indices_provisional_latest.json"
            path.write_text(json.dumps(dict(requested_base_date=DAY,results=[dict(
                base_date=DAY, sector="銀行", symbol="1631.T", data_quality_status="ok",
                proxy_type="ETF",return_1d_pct=1.3)])))
            def run(m):
                publish_breadth(universe, m, DAY, str, out)
                data = json.loads((out/"sector_breadth_latest.json").read_text())
                self.assertFalse(data["official_publication_allowed"])
                self.assertEqual(len(data["results"]), 17)
                return next(r for r in data["results"] if r["sector"] == "銀行")
            stats = run(metrics)
            self.assertEqual(stats["advancing_pct"], 50)
            self.assertEqual(stats["equal_weight_return_1d_pct"], 0)
            self.assertEqual(stats["volume_increasing_pct"], 100)
            self.assertEqual(stats["ma25_rising_pct"], 100)
            self.assertEqual(stats["above_ma25_pct"], 50)
            self.assertTrue(run(metrics.assign(close=[100,99,98,101]))["divergence"])
            self.assertEqual(run(metrics.iloc[:3])["status"], "insufficient_coverage")
            path.unlink()
            self.assertIsNone(run(metrics)["etf_return_1d_pct"])
            with self.assertRaises(ValueError):
                run(metrics.assign(base_date="2026-12-18"))
            with self.assertRaises(ValueError):
                run(pd.concat([metrics, metrics]))

if __name__ == "__main__":
    unittest.main()

