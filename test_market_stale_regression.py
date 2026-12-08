import ast
import json
import os
import tempfile
import unittest
from pathlib import Path
from datetime import date
from market_data_runner import external_missing, validate_external_market
from unittest.mock import patch
import pandas as pd
import numpy as np

# Execute the actual scoring function without importing downloader side effects.
tree = ast.parse(Path("screener.py").read_text(encoding="utf-8"))
node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "score_market_condition_15")
namespace = dict(pd=pd, np=np, os=os, json=json, Path=Path, date=date, validate_external_market=validate_external_market, external_missing=external_missing)
exec(compile(ast.Module(body=[node], type_ignores=[]), "screener.py", "exec"), namespace)
score = namespace["score_market_condition_15"]

class TestStaleMarket(unittest.TestCase):
    def test_rejections(self):
        metrics = pd.DataFrame(dict(close=[110], previous_close=[100], ma25=[105], ma25_direction=["up"], base_date=["2026-11-27"]))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "market.json"
            data = dict(base_date="2026-11-27", evaluation_status="ok", official_publication_allowed=True, results=[])
            path.write_text(json.dumps(data))
            for mode, failed, reason in [
                ("evening", "0", "market_intentionally_skipped_evening"),
                ("morning", "1", "market_update_or_validation_failed"),
            ]:
                with self.subTest(mode=mode), patch.dict(os.environ, SCREENER_RUN_MODE=mode, SCREENER_MARKET_UPDATE_FAILED=failed):
                    result = score(metrics, path)
                    self.assertIsNone(result["market_score"])
                    self.assertEqual(result["stop_reason"], reason)
            data["base_date"] = "2026-11-26"
            path.write_text(json.dumps(data))
            with patch.dict(os.environ, SCREENER_RUN_MODE="morning", SCREENER_MARKET_UPDATE_FAILED="0"):
                result = score(metrics, path)
                self.assertIsNone(result["market_score"])
                self.assertEqual(result["stop_reason"], "market_data_base_date_mismatch")

    def test_approved_internal_thresholds(self):
        for ratio, expected in [(39,(0,0,0)),(40,(1,1,0)),(50,(2,2,1)),(60,(2,2,2)),(65,(3,3,2)),(70,(4,3,2)),(100,(4,3,2))]:
            metrics = pd.DataFrame(dict(close=[110]*ratio+[90]*(100-ratio), previous_close=[100]*100, ma25=[100]*100, ma25_direction=["up"]*ratio+["down"]*(100-ratio), base_date=["2026-11-27"]*100))
            with self.subTest(ratio=ratio), patch.dict(os.environ, SCREENER_RUN_MODE="evening"):
                result = score(metrics)
                breakdown = result["market_score_breakdown"]
                self.assertEqual(tuple(breakdown[k] for k in ("above_ma25","ma25_up","advancing")), expected)
