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
    def setUp(self):
        # Synthetic fixtures use business days, not an invented exchange calendar.
        # Production obtains actual XTKS sessions in trading_sessions().
        calendar = patch.object(etf, "trading_sessions", side_effect=pd.bdate_range)
        calendar.start()
        self.addCleanup(calendar.stop)

    def test_healthy_history_needs_no_extra_fetch(self):
        data = prices()
        with patch.object(etf.yf, "download", return_value=data) as get:
            result = etf.download_history("1617.T")
        self.assertEqual(get.call_count, 1)
        pd.testing.assert_frame_equal(result, data)

    @patch.dict(os.environ, BASE_DATE="2026-12-23")
    def test_dec21_missing_session_recovered_by_exact_date(self):
        data = prices()
        data.index = pd.bdate_range(end="2026-12-23", periods=260)
        gap = pd.Timestamp("2026-12-21")
        original = data.drop(gap)
        short = data.loc[:gap].tail(9)
        with patch.object(etf.yf, "download", side_effect=[original, short]) as get:
            result = etf.download_history("1617.T")
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[1].kwargs["end"], "2026-12-22")
        self.assertEqual(result.attrs["recovered_history_dates"], ["2026-12-21"])
        pd.testing.assert_frame_equal(result, data, check_freq=False)
        self.assertNotIn(gap, original.index)
        aligned, flags = etf.align_trading_history(result, data.index[-1])
        self.assertFalse(flags)
        self.assertFalse(pd.isna(etf.calculate_metrics(aligned).iloc[-1].ma25))

    def test_historical_partial_agrees_and_can_be_repaired(self):
        data = prices()
        gap = data.index[-3]
        partial = data.copy()
        partial.loc[gap, "Close"] = np.nan
        with patch.object(etf.yf, "download", side_effect=[partial, data.loc[:gap].tail(9)]):
            result = etf.download_history("1617.T")
        self.assertEqual(result.loc[gap, "Close"], data.loc[gap, "Close"])
        self.assertTrue(pd.isna(partial.loc[gap, "Close"]))

    def test_historical_partial_conflict_is_not_overwritten(self):
        data = prices()
        gap = data.index[-3]
        partial = data.copy()
        partial.loc[gap, ["Close", "Volume"]] = [np.nan, 999]
        with patch.object(etf.yf, "download", side_effect=[partial, data.loc[:gap].tail(9)]) as get:
            with self.assertRaisesRegex(etf.HistoricalGapError, "conflicting partial Volume"):
                etf.download_history("1617.T")
        self.assertEqual(get.call_count, 2)

    def test_historical_overlap_conflict_stops(self):
        data = prices()
        gap = data.index[-3]
        original = data.drop(gap)
        short = data.loc[:gap].tail(9).copy()
        short.iloc[-2, 4] += 1
        with patch.object(etf.yf, "download", side_effect=[original, short]) as get:
            with self.assertRaisesRegex(etf.HistoricalGapError, "conflicting overlap"):
                etf.download_history("1617.T")
        self.assertEqual(get.call_count, 2)

    def test_historical_missing_on_retry_stops(self):
        data = prices()
        gap = data.index[-3]
        with patch.object(etf.yf, "download", side_effect=[data.drop(gap), data.loc[:gap].iloc[:-1]]):
            with self.assertRaisesRegex(etf.HistoricalGapError, str(gap.date())):
                etf.download_history("1617.T")

    def test_historical_insufficient_overlap_stops(self):
        data = prices()
        gap = data.index[-3]
        with patch.object(etf.yf, "download", side_effect=[data.drop(gap), data.loc[:gap].tail(3)]):
            with self.assertRaisesRegex(etf.HistoricalGapError, "insufficient preceding"):
                etf.download_history("1617.T")

    def test_historical_multiple_gaps_all_or_nothing(self):
        data = prices()
        gaps = data.index[-5:-3]
        missing = data.drop(gaps)
        valid = data.loc[:gaps[0]].tail(9)
        invalid = data.loc[:gaps[1]].tail(9).copy()
        invalid.loc[gaps[1], "Volume"] = -1
        with patch.object(etf.yf, "download", side_effect=[missing, valid, invalid]):
            with self.assertRaises(etf.HistoricalGapError):
                etf.download_history("1617.T")
        self.assertTrue(all(d not in missing.index for d in gaps))

    def test_historical_recovery_never_fills_target_from_archive(self):
        data = prices()
        with patch.object(etf, "_fetch") as fetch:
            with self.assertRaisesRegex(etf.HistoricalGapError, "latest session must be fresh"):
                etf.repair_required_history("1617.T", data.iloc[:-1], data.index[-1])
        fetch.assert_not_called()

    def test_historical_recovery_bound(self):
        data = prices()
        gaps = data.index[-7:-1]
        with patch.object(etf.yf, "download", return_value=data.drop(gaps)) as get:
            with self.assertRaisesRegex(etf.HistoricalGapError, "repair limit exceeded"):
                etf.download_history("1617.T")
        self.assertEqual(get.call_count, 1)

    @patch.dict(os.environ, BASE_DATE="2026-12-23")
    def test_all_18_historical_gaps_recover_without_changing_scores(self):
        data = prices()
        data.index = pd.bdate_range(end="2026-12-23", periods=260)
        gap = pd.Timestamp("2026-12-21")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            with patch.multiple(etf, OUTPUT_DIR=out, HISTORY_DIR=out/"history",
                                LATEST_FILE=out/"latest.json", STATUS_FILE=out/"status.json"), patch.object(
                    etf.yf, "download", side_effect=[data.drop(gap), data.loc[:gap].tail(9)]*18) as get:
                etf.main()
            self.assertEqual(get.call_count, 36)
            payload = json.loads((out/"latest.json").read_text())
            self.assertEqual(payload["processed_count"], 18)
            self.assertEqual(payload["failure_count"], 0)
            for row in payload["results"]:
                self.assertEqual(row["base_date"], "2026-12-23")
                self.assertEqual(row["recovered_history_dates"], ["2026-12-21"])
                self.assertAlmostEqual(row["ma25"], data.Close.tail(25).mean())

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
                    etf, "trading_sessions", return_value=data.index):
                with self.assertRaises(RuntimeError):
                    etf.main()
                self.assertEqual(latest.read_text(), "old")
                diagnostic = json.loads((out/"status.json").read_text())
                self.assertEqual(diagnostic["failure_count"], 18)
                self.assertIn("required sector history sessions", diagnostic["failures"][0]["error"])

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

