"""Synthetic fixtures exercise external market scoring and both publication paths."""
import copy
import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import market_data_runner as runner
from market_data.external_conditions import COMPONENTS, index_points, vix_points
import screener
import validate_screening_output as validator
from sector_indices import SECTORS
from scripts.export_stock_json import main as export


class TestExternalMarketPublication(unittest.TestCase):
    def setUp(self):
        self.base_date = date(2026, 11, 27)
        self.now = datetime(2026, 11, 30, 7, 5, tzinfo=runner.JST)
        self.input = {
            "base_date": "2026-11-27", "trading_date": "2026-11-30",
            "product": "OSE_NIKKEI_225_FUTURES_LARGE", "source": "manual",
            "source_name": "synthetic fixture", "contract_id": "2026-12",
            "contract_id_verified": True, "close": 60010,
            "close_at": "2026-11-28T06:00:00+09:00", "comparison_close": 60230,
            "comparison_contract_id": "2026-12",
            "comparison_date": "2026-11-27", "comparison_close_at": "2026-11-27T15:45:00+09:00",
            "official_close_verified": True, "publication_allowed": True,
        }
        self.metrics = pd.DataFrame({
            "code": ["1234"], "close": [110], "previous_close": [100],
            "ma25": [105], "ma25_previous": [104], "ma25_slope": [1], "ma25_direction": ["up"],
            "base_date": [self.base_date.isoformat()],
        })

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.output = self.root / "output"
        self.output.mkdir()
        # Validation reads the same working-directory sector artifact used by production.
        # Keep all synthetic files in the isolated temporary workspace.
        original_cwd = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, original_cwd)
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
        base = self.base_date.isoformat()
        sector_rows = [
            dict(sector=item["sector"], base_date=base, ma25=100,
                 ma25_previous=99, ma25_slope=1, ma25_direction="up",
                 return_1d_pct=1.0, return_5d_pct=2.0)
            for item in SECTORS
        ]
        self.assertEqual(len(sector_rows), 18)
        (self.output / "sector_indices_latest.json").write_text(json.dumps(
            dict(latest_base_date=base, sector_count=18, processed_count=18,
                 failure_count=0, results=sector_rows), ensure_ascii=False))
        self.stock["sector_evaluation"].update(
            sector_rows[0], sector_base_date=base, sector_count=18,
            normalized_sector=sector_rows[0]["sector"]
        )

        self.enterContext(patch.dict(os.environ, {
            "BASE_DATE": self.base_date.isoformat(),
            "EXTERNAL_MARKET_FILE": str(self.market),
            "EXTERNAL_MARKET_RUN_ID": "synthetic:1",
            "EXTERNAL_YAHOO_PUBLICATION_ALLOWED": "true",
            "NIKKEI_OVERNIGHT_JSON": json.dumps(self.input),
            "SCREENER_RUN_MODE": "morning",
            "SCREENER_MARKET_UPDATE_FAILED": "0",
        }))
        clock = self.enterContext(patch.object(runner, "datetime", wraps=datetime))
        clock.now.return_value = self.now
        self.enterContext(patch.object(runner.sys, "argv", ["market_data_runner.py"]))

        quotes = {"^GSPC": [100, 100.6], "^IXIC": [100, 100.8],
                  "^DJI": [100, 100.3], "^SOX": [100, 101.2], "^VIX": [18]}
        self.fetch = self.enterContext(patch.object(
            runner, "fetch_index_closes", side_effect=lambda ticker, dates: quotes[ticker]
        ))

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
        self.assertEqual(stock["final_evaluation"]["max_score"], 100)
        self.assertEqual(stock["final_evaluation"]["final_score"], 97.7)
        self.assertEqual(stock["market_evaluation"]["market_score"], 12.66)
        market = stock["market_evaluation"]
        self.assertEqual(market["external_score_100"], 61)
        self.assertEqual(market["external_score_6"], 3.66)
        self.assertEqual(market["external_market_condition"], "強気")
        self.assertEqual(market["external_components"]["nikkei_overnight_return"]["score"], 40)
        self.assertAlmostEqual(market["external_components"]["nikkei_overnight_return"]["change_pct"], -0.36526648)
        self.assertAlmostEqual(sum(row["weight"] for row in market["external_components"].values()), 1)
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
                summary = json.loads((self.output / "plugin" / "provisional.json").read_text())
                self.assertEqual(summary["base_date"], ranking["base_date"])
                self.assertEqual(summary["publication_status"], "provisional")
                self.assertEqual([r["code"] for r in summary["results"]], ["1234"])
                self.assertEqual(summary["results"][0]["trend_summary"], stock["trend_summary"])
                self.assertEqual(summary["trend_table_markdown"], ranking["trend_table_markdown"])
                with patch.dict(os.environ, BASE_DATE="1900-01-01"):
                    with self.assertRaisesRegex(SystemExit, "基準日"):
                        self.export("provisional")
                self.assertEqual(json.loads(path.read_text()), stock)
                self.assertEqual(official_path.read_bytes(), original)

        with patch.dict(os.environ, SCREENER_RUN_MODE="evening"):
            self.run_screener(candidates=False)
        empty = json.loads((self.output / "strategy_hits_provisional_latest.json").read_text())
        validator.validate_provisional(empty, self.base_date.isoformat())
        self.assertEqual(empty["results"], [])
        self.export("provisional")
        self.assertFalse(path.exists())
        summary = json.loads((self.output / "plugin" / "provisional.json").read_text())
        self.assertEqual(summary["unique_stock_count"], 0)
        self.assertEqual(summary["results"], [])
        self.assertEqual(official_path.read_bytes(), original)
        self.assertEqual(json.loads(individual.read_text()), json.loads(original)["results"][0])

    def test_incomplete_trend_fixture_is_rejected_not_repaired(self):
        runner.main()
        self.run_screener()
        ranking = json.loads((self.output / "strategy_hits_latest.json").read_text())
        ranking["results"][0]["metrics"].pop("ma25_previous")
        log = io.StringIO()
        with contextlib.redirect_stdout(log), self.assertRaises(SystemExit) as exc:
            validator.validate_official(ranking, self.base_date.isoformat())
        self.assertEqual(exc.exception.code, 1)
        self.assertIn("mandatory trend disclosure", log.getvalue())
        self.assertIn("MA25 values missing/invalid", log.getvalue())

    def test_missing_component_fails_closed_and_preserves_coverage(self):
        runner.main()
        with patch.dict(os.environ, EXTERNAL_MARKET_RUN_ID="synthetic:2"):
            with patch.object(runner, "collect_nikkei", side_effect=ValueError):
                with self.assertRaises(SystemExit):
                    runner.main()
            with patch.dict(os.environ, SCREENER_MARKET_UPDATE_FAILED="1"):
                evaluation = screener.score_market_condition_15(self.metrics)
                self.assertIsNone(evaluation["market_score"])
                self.assertIsNone(evaluation["external_score_6"])
                self.assertEqual(evaluation["external_coverage_pct"], 60)
                self.assertEqual(evaluation["external_missing_components"], ["nikkei_overnight_return"])
                self.assertFalse(evaluation["official_publication_allowed"])
                self.run_screener()
                ranking = json.loads((self.output / "strategy_hits_provisional_latest.json").read_text())
                validator.validate_provisional(ranking, self.base_date.isoformat())
                self.assertEqual(ranking["max_score"], 85)

    def test_prior_run_and_tampered_session_are_rejected(self):
        runner.main()
        payload = json.loads(self.market.read_text())
        with patch.dict(os.environ, EXTERNAL_MARKET_RUN_ID="synthetic:2"):
            with self.assertRaisesRegex(ValueError, "did not come from this run"):
                runner.validate_external_market(payload, self.base_date)
        payload["components"]["sox"]["session_date"] = "2026-11-26"
        with self.assertRaisesRegex(ValueError, "US sessions"):
            runner.validate_external_market(payload, self.base_date)

    def test_unverified_nikkei_and_missing_yahoo_permission(self):
        data = dict(self.input, contract_id_verified=False)
        with patch.dict(os.environ, NIKKEI_OVERNIGHT_JSON=json.dumps(data),
                        EXTERNAL_YAHOO_PUBLICATION_ALLOWED=""):
            with self.assertRaises(SystemExit):
                runner.main()
            self.fetch.assert_not_called()
            payload = json.loads(self.market.read_text())
            self.assertFalse(payload["official_publication_allowed"])
            self.assertEqual(set(payload["external_missing_components"]), set(COMPONENTS))

    def test_us_holiday_short_close_and_summer_time(self):
        before = datetime.fromisoformat("2026-11-28T03:10:00+09:00")
        self.assertEqual(runner.us_sessions(before)[-1][0], date(2026, 11, 27))
        self.assertEqual(runner.us_sessions(before, vix=True)[-1][0], date(2026, 11, 25))
        sessions = runner.us_sessions(self.now)
        self.assertEqual([day for day, _ in sessions], [date(2026, 11, 25), date(2026, 11, 27)])
        self.assertEqual(sessions[-1][1].isoformat(), "2026-11-27T18:00:00+00:00")
        cutoff = datetime.fromisoformat("2026-07-08T07:00:00+09:00")
        self.assertEqual(runner.us_sessions(cutoff)[-1][1].isoformat(), "2026-07-07T20:00:00+00:00")

    def test_boundaries(self):
        for rate, points in (
            ("2", 100), ("1.999", 90), ("1", 90), ("0.999", 75),
            ("0.5", 75), ("0.499", 60), ("0.2", 60), ("0.199", 50),
            ("-0.199", 50), ("-0.2", 40), ("-0.499", 40), ("-0.5", 25),
            ("-0.999", 25), ("-1", 10), ("-1.999", 10), ("-2", 0),
        ):
            with self.subTest(rate=rate):
                self.assertEqual(index_points(Decimal(rate)), points)
        for level, points in ((14.99, 100), (15, 75), (19.99, 75), (20, 50),
                              (24.99, 50), (25, 25), (29.99, 25), (30, 0)):
            with self.subTest(level=level):
                self.assertEqual(vix_points(level), points)

    def test_nikkei_requires_same_contract_and_day_session_close(self):
        for overrides in (
            {"comparison_contract_id": "2027-03"},
            {"contract_id": "期近", "comparison_contract_id": "期近"},
            {"comparison_contract_id": None, "comparison_symbol": "^N225"},
            {"comparison_close_at": "2026-11-27T15:30:00+09:00"},
        ):
            with self.subTest(overrides=overrides), patch.dict(
                os.environ, NIKKEI_OVERNIGHT_JSON=json.dumps(dict(self.input, **overrides)),
            ):
                with self.assertRaises(SystemExit):
                    runner.main()
                payload = json.loads(self.market.read_text())
                self.assertEqual(payload["external_missing_components"], ["nikkei_overnight_return"])
