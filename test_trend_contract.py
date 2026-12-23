import copy
import unittest

from trend_contract import build_summary, trend_table, validate_ranking_trends, verify_sector_snapshot

DAY = "2026-12-23"


def fields(current, previous):
    return dict(base_date=DAY, ma25=current, ma25_previous=previous,
                ma25_slope=current-previous, ma25_direction=(
                    "up" if current>previous else "down" if current<previous else "flat"))


def example(excluded=False):
    sector = dict(fields(99, 100), sector="銀行", return_1d_pct=0.5, return_5d_pct=1.2)
    sector_eval = dict(sector, sector_base_date=DAY, normalized_sector="銀行", evaluation_status="ok")
    if excluded:
        sector_eval = dict(evaluation_status="stopped", normalized_sector="銀行", stop_reason="history_gap")
    row = dict(code="1234", name="テスト", base_date=DAY,
               metrics=dict(fields(101, 100), sector17="銀行"), sector_evaluation=sector_eval)
    row["trend_summary"] = build_summary(row, DAY, not excluded)
    return dict(base_date=DAY, results=[row], trend_table_markdown=trend_table([row])), sector


class TrendContractTests(unittest.TestCase):
    def test_direction_and_alert(self):
        data, source = example()
        validate_ranking_trends(data, True, {"銀行": source})
        trend = data["results"][0]["trend_summary"]
        self.assertEqual(trend["stock_ma25_direction"], "up")
        self.assertEqual(trend["sector_ma25_direction"], "down")
        self.assertTrue(trend["sector_downtrend_alert"])
        self.assertIn("上向き／下向き", data["trend_table_markdown"])
        self.assertIn("前日比 +0.50%", data["trend_table_markdown"])

    def test_missing_or_inconsistent_stock(self):
        for key, value in (("ma25_direction", None), ("ma25_direction", "down"),
                           ("ma25_previous", None), ("ma25_slope", 99), ("base_date", "2026-12-22")):
            with self.subTest(key=key, value=value):
                data, _ = example()
                data["results"][0]["metrics"][key] = value
                with self.assertRaises(ValueError):
                    validate_ranking_trends(data, True)

    def test_missing_or_wrong_sector(self):
        for key, value in (("ma25_direction", None), ("ma25_direction", "up"),
                           ("sector_base_date", "2026-12-22"), ("return_5d_pct", None),
                           ("sector", "別業種")):
            with self.subTest(key=key, value=value):
                data, _ = example()
                data["results"][0]["sector_evaluation"][key] = value
                with self.assertRaises(ValueError):
                    validate_ranking_trends(data, True)

    def test_source_disagreement(self):
        data, source = example()
        source["return_1d_pct"] = 7
        with self.assertRaises(ValueError):
            validate_ranking_trends(data, True, {"銀行": source})

    def test_unavailable_is_explicit_and_not_official(self):
        data, _ = example(True)
        validate_ranking_trends(data, False)
        trend = data["results"][0]["trend_summary"]
        self.assertIsNone(trend["sector_ma25_direction"])
        self.assertIn("未確認", trend["ma25_display"])
        self.assertIn("history_gap", trend["sector_move_display"])
        self.assertFalse(trend["sector_downtrend_alert"])
        with self.assertRaises(ValueError):
            validate_ranking_trends(data, True)

    def test_summary_or_table_missing(self):
        for field in ("trend_summary", "ma25_display", "trend_table_markdown"):
            data, _ = example()
            if field == "trend_summary":
                del data["results"][0][field]
            elif field == "trend_table_markdown":
                del data[field]
            else:
                del data["results"][0]["trend_summary"][field]
            with self.assertRaises(ValueError):
                validate_ranking_trends(data, True)

    def test_18_sector_gate(self):
        _, source = example()
        data = dict(latest_base_date=DAY, sector_count=18, processed_count=18,
                    failure_count=0, results=[dict(source, sector=str(i)) for i in range(18)])
        self.assertEqual(len(verify_sector_snapshot(data, DAY)), 18)
        for bad in ({"ma25_direction": None}, {"base_date": "2026-12-22"},
                    {"sector": "0"}):
            damaged = copy.deepcopy(data)
            damaged["results"][-1].update(bad)
            with self.assertRaises(ValueError):
                verify_sector_snapshot(damaged, DAY)

    def test_estimated_sector_flag(self):
        data, _ = example()
        row = data["results"][0]
        row["trend_summary"] = build_summary(row, DAY, True, estimated=True)
        data["trend_table_markdown"] = trend_table([row])
        validate_ranking_trends(data, True, estimated=True)
        self.assertEqual(row["trend_summary"]["sector_direction_status"], "estimated")
        self.assertIn("参考", row["trend_summary"]["ma25_display"])
        with self.assertRaises(ValueError):
            validate_ranking_trends(data, True)


if __name__ == "__main__":
    unittest.main()
