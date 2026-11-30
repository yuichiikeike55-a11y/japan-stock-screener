"""Synthetic fixtures exercise CashIndex scoring and both publication paths."""
import copy
import json
import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import market_data_runner as runner
import screener
import validate_screening_output as validator
from scripts.export_stock_json import main as export


class TestCashIndexPublication(unittest.TestCase):
    def setUp(self):
        self.base_date = date(2026, 11, 27)
        self.now = datetime(2026, 11, 30, 7, 5, tzinfo=runner.JST)
        self.input = {
            "key": "nikkei225_cash_index", "symbol": "^N225",
            "source": "manual", "source_name": "synthetic",
            "base_date": "2026-11-27", "previous_date": "2026-11-26",
            "close": 59500, "previous_close": 58830,
            "close_at": "2026-11-27T15:30:00+09:00",
            "previous_close_at": "2026-11-26T15:30:00+09:00",
            "official_closes_verified": True, "derived_publication_allowed": True,
        }
        self.metrics = pd.DataFrame({
            "code": ["1234"], "close": [110], "previous_close": [100],
            "ma25": [105], "ma25_direction": ["up"],
            "base_date": [self.base_date.isoformat()],
        })

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.output = self.root / "output"
        self.output.mkdir()
        self.market = self.root / "market.json"
        self.stock = {
            "code": "1234", "name": "Synthetic",
            "base_date": self.base_date.isoformat(), "hit_count": 1,
            "metrics": self.metrics.iloc[0].to_dict(),
        }
        for section, field, points in (
            ("strategy_fit", "strategy_fit_score", 35),
            ("technical", "technical_score", 15),
            ("sector", "sector_score", 25),
            ("volume_supply", "volume_supply_score", 10),
        ):
            self.stock[f"{section}_evaluation"] = {
                field: points, "evaluation_status": "ok",
            }
        self.stock["sector_evaluation"].update(
            base_date=self.base_date.isoformat(), sector_count=18
        )

        self.enterContext(patch.dict(os.environ, {
            "BASE_DATE": self.base_date.isoformat(),
            "CASH_MARKET_FILE": str(self.market),
            "CASH_MARKET_RUN_ID": "synthetic:1",
            "NIKKEI_YAHOO_PUBLICATION_ALLOWED": "",
            "NIKKEI_CASH_JSON": json.dumps(self.input),
            "SCREENER_RUN_MODE": "morning",
            "SCREENER_MARKET_UPDATE_FAILED": "0",
        }))
        clock = self.enterContext(patch.object(runner, "datetime", wraps=datetime))
        clock.now.return_value = self.now
        self.enterContext(patch.object(runner.sys, "argv", ["market_data_runner.py"]))

    def run_screener(self, candidates=True):
        base_date = pd.Timestamp(self.base_date)
        result = pd.DataFrame()
        with patch.multiple(
            screener, OUTPUT_DIR=self.output,
            load_prime_universe=lambda: pd.DataFrame({"code": ["1234"]}),
            load_delisted_codes=lambda _: set(),
            download_prices=lambda *_: ({"1234.T": pd.DataFrame({"Close": [110]}, index=[base_date])}, []),
            get_latest_trading_date=lambda _: self.now.date(),
            calculate_metrics=lambda *_: (self.metrics, []),
            apply_screen=lambda _: result,
            apply_reacceleration_screen=lambda _: result,
            apply_initial_breakout_screen=lambda _: result,
            apply_volume_initial_screen=lambda _: result,
            attach_grades=lambda *_: result,
            build_strategy_hits=lambda *_: [copy.deepcopy(self.stock)] if candidates else [],
            attach_strategy_fit_scores=lambda rows: rows,
            attach_technical_scores=lambda rows: rows,
            attach_volume_supply_scores=lambda rows: rows,
            load_sector_evaluation_data=lambda _: {"status": "ok"},
            attach_sector_scores_to_hits=lambda rows, _: rows,
        ):
            screener.main()

    def export(self, mode):
        saved_directory = Path.cwd()
        try:
            os.chdir(self.root)
            with patch.dict(os.environ, STOCK_EXPORT_MODE=mode):
                export()
        finally:
            os.chdir(saved_directory)

    def test_manual_input_to_official_then_morning_and_evening_fallback(self):
        runner.main()
        with patch.object(runner.sys, "argv", ["market_data_runner.py", "--validate"]):
            runner.main()
        self.run_screener()
        official_path = self.output / "strategy_hits_latest.json"
        original = official_path.read_bytes()
        ranking = json.loads(original)
        validator.validate_official(ranking, self.base_date.isoformat())
        stock = ranking["results"][0]
        self.assertEqual(stock["final_evaluation"]["final_score"], 100)
        self.assertEqual(stock["market_evaluation"]["market_score"], 15)
        self.assertEqual(stock["market_evaluation"]["cash_index"]["key"], "nikkei225_cash_index")
        self.assertNotIn("futures", stock["market_evaluation"])
        self.export("official")
        individual = self.output / "stocks" / "1234.json"
        self.assertEqual(json.loads(individual.read_text()), stock)

        for mode, reason in (
            ("morning", "market_update_or_validation_failed"),
            ("evening", "market_intentionally_skipped_evening"),
        ):
            with self.subTest(mode=mode), patch.dict(os.environ, {
                "SCREENER_RUN_MODE": mode, "SCREENER_MARKET_UPDATE_FAILED": "1",
            }):
                self.run_screener()
                ranking = json.loads((self.output / "strategy_hits_provisional_latest.json").read_text())
                validator.validate_provisional(ranking, self.base_date.isoformat())
                stock = ranking["results"][0]
                self.assertEqual(ranking["max_score"], 85)
                self.assertEqual(ranking["coverage_pct"], 85)
                self.assertIsNone(stock["market_evaluation"]["market_score"])
                self.assertEqual(stock["market_evaluation"]["stop_reason"], reason)
                self.export("provisional")
                path = self.output / "stocks_provisional" / "1234.json"
                self.assertEqual(json.loads(path.read_text()), stock)
                self.assertEqual(official_path.read_bytes(), original)

        with patch.dict(os.environ, SCREENER_RUN_MODE="evening"):
            self.run_screener(candidates=False)
        empty = json.loads((self.output / "strategy_hits_provisional_latest.json").read_text())
        validator.validate_provisional(empty, self.base_date.isoformat())
        self.assertEqual(empty["results"], [])
        self.export("provisional")
        self.assertFalse(path.exists())
        self.assertEqual(official_path.read_bytes(), original)

    def test_reject_prior_attempt_even_when_base_date_matches(self):
        runner.main()
        with patch.dict(os.environ, CASH_MARKET_RUN_ID="synthetic:2", NIKKEI_CASH_JSON=""):
            with self.assertRaises(SystemExit):
                runner.main()
            self.assertIsNone(screener.score_market_condition_15(self.metrics)["market_score"])

    def test_accept_holiday_gap_and_reject_late_reuse(self):
        holiday_morning = datetime(2026, 11, 24, 7, 5, tzinfo=runner.JST)
        previous, _ = runner.cash_window(date(2026, 11, 20), holiday_morning)
        self.assertEqual(previous, date(2026, 11, 19))
        with self.assertRaisesRegex(ValueError, "outside"):
            runner.cash_window(self.base_date, self.now.replace(hour=18))

    def test_reject_tampered_rate_and_old_generation_time(self):
        runner.main()
        payload = json.loads(self.market.read_text())
        payload["cash_index"]["change_pct"] = 4.0
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            runner.validate_cash_market(payload, self.base_date)
        payload["generated_at"] = "2026-11-30T06:59:00+09:00"
        with self.assertRaisesRegex(ValueError, "generation time"):
            runner.validate_cash_market(payload, self.base_date)

    def test_reject_unverified_wrong_date_and_intraday_inputs(self):
        for field, value in (
            ("symbol", "NKD=F"), ("previous_date", "2026-11-25"),
            ("base_date", "2026-11-30"), ("close", float("nan")),
            ("close", 0), ("close", 70000), ("official_closes_verified", False),
            ("derived_publication_allowed", False),
            ("close_at", "2026-11-30T12:36:00+09:00"),
            ("previous_close_at", "2026-11-26T12:36:00+09:00"),
        ):
            with self.subTest(field=field, value=value), patch.dict(os.environ, {
                "NIKKEI_CASH_JSON": json.dumps(dict(self.input, **{field: value})),
            }):
                with self.assertRaises(ValueError):
                    runner.main()
                self.assertFalse(self.market.exists())

    def test_yahoo_requires_permission_and_failed_yahoo_uses_manual(self):
        with patch.object(runner, "fetch_nikkei_cash_closes", side_effect=ValueError) as fetch:
            runner.main()
            fetch.assert_not_called()
            with patch.dict(os.environ, NIKKEI_YAHOO_PUBLICATION_ALLOWED="true"):
                runner.main()
            fetch.assert_called_once_with(date(2026, 11, 26), self.base_date)
        self.assertEqual(json.loads(self.market.read_text())["cash_index"]["source"], "manual")

    def test_authorized_yahoo_uses_two_closes_and_session_timestamps(self):
        row = dict(self.input, source="yahoo_finance")
        for key in ("close_at", "previous_close_at", "derived_publication_allowed"):
            del row[key]
        with patch.dict(os.environ, NIKKEI_YAHOO_PUBLICATION_ALLOWED="true", NIKKEI_CASH_JSON=""):
            with patch.object(runner, "fetch_nikkei_cash_closes", return_value=row):
                runner.main()
        validated = runner.validate_cash_market(json.loads(self.market.read_text()), self.base_date)
        self.assertEqual(validated["source"], "yahoo_finance")
        self.assertEqual(validated["close_at"], "2026-11-27T06:30:00+00:00")
        self.assertAlmostEqual(validated["change_pct"], (59500 / 58830 - 1) * 100)

    def test_cash_index_thresholds(self):
        for close, points in (
            (10100, 6), (10050, 5), (10000, 4),
            (9950, 2), (9900, 1), (9899, 0),
        ):
            row = dict(self.input, close=close, previous_close=10000)
            with self.subTest(close=close), patch.dict(os.environ, NIKKEI_CASH_JSON=json.dumps(row)):
                runner.main()
                evaluation = screener.score_market_condition_15(self.metrics)
                self.assertEqual(evaluation["market_score_breakdown"]["nikkei225_cash_index"], points)
