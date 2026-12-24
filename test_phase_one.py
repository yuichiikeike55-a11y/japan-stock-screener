from datetime import datetime
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import phase_one as p

ORDER = {"buy":100,"stop":95,"target1":110,"target2":125}
BAR = [101,104,99,103,1000]


class Simulation(unittest.TestCase):
    def test_skip_gap_and_no_touch(self):
        for bar, reason in [([94,99,92,95,1],"gap_below_stop"),([105,111,101,108,1],"unfilled")]:
            self.assertEqual(p.outcome(ORDER,[bar],"target1")["state"],reason)

    def test_path_uncertainty(self):
        for bar in ([103,111,96,103,1],[100,111,94,102,1]):
            self.assertEqual(p.outcome(ORDER,[bar],"target1")["state"],"ambiguous")
        self.assertEqual(p.outcome(ORDER,[[103,111,96,110,1]],"target1")["state"],"target")

    def test_overnight_gap(self):
        self.assertEqual(p.outcome(ORDER,[BAR,[90,92,85,89,1]],"target1")["return_pct"],-10)
        self.assertEqual(p.outcome(ORDER,[BAR,[113,115,90,100,1]],"target1")["return_pct"],13)

    def test_horizons(self):
        days = [BAR,[103,112,101,110,1],[109,111,108,109,1]]
        self.assertEqual(p.outcome(ORDER,days,"target1")["state"],"target")
        self.assertEqual(p.outcome(ORDER,days,"target2")["state"],"mark")
        self.assertEqual(p.outcome(ORDER,[BAR,None],"target2")["state"],"missing")

    def test_ambiguous_excluded(self):
        rows = [{"target1":{"state":"ambiguous","entry":100}}, {"target1":p.outcome(ORDER,[BAR],"target1")}]
        s = p.summarize(rows,"target1")
        self.assertEqual((s["ambiguous"],s["resolved"],s["win_pct"],s["expectancy_pct"]),(1,1,100,3))
        self.assertIsNone(p.summarize([],"target1")["win_pct"])

    def test_coverage(self):
        b = {"method":"prime_sector17_equal_weight","results":[
            dict(sector=str(i),valid_count=8,universe_count=10,status="reference",
                 above_ma25_pct=100,ma25_rising_pct=100,advancing_pct=100,volume_increasing_pct=100)
            for i in range(17)]}
        self.assertEqual(p.shadow(b)["0"],25)
        b["results"][0]["valid_count"]=7
        self.assertIsNone(p.shadow(b)["0"])

    def test_snapshots(self):
        cwd = Path.cwd()
        with TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                dates = ["2026-12-"+str(i) for i in [17,18,21,22,23,24,25,28,29,30]]
                def simulate(i,hour,mode):
                    day=dates[i]
                    p.write(Path(".phase_inputs.json"),dict(base_date=day,sessions=dates,
                        bars={"1234":{d:BAR for d in dates[:i+1]}},atr={"1234":1}))
                    p.write(p.ROOT/"sector_breadth_latest.json",dict(base_date=day,results=[],method="n/a"))
                    row=dict(code="1234",name="test",primary_strategy="25MA_pullback",base_date=day,
                        metrics=dict(code="1234",base_date=day,sector17="銀行",ma25=100,ma5=101,
                        close=103,low=97,previous_low=96,high20=110,low20=95),
                        final_evaluation=dict(score_breakdown=dict(strategy_fit=30,technical=12,volume_supply=5,
                            sector=None),multi_strategy_bonus=0,final_score=47,max_score=60,safety={}))
                    p.write(p.ROOT/"strategy_hits_provisional_latest.json",dict(base_date=day,
                        unique_stock_count=1,results=[row],max_score=60,publication_status="provisional",generated_at=day))
                    now = datetime.fromisoformat(dates[i+(mode=="morning")]+"T"+hour+":00:00+09:00")
                    p.execute(day,now,mode,False)
                simulate(1,"19","evening")
                simulate(1,"06","morning")
                saved=p.BOOK/"plans/2026-12-21.json"
                self.assertEqual(p.read(saved)["mode"],"morning")
                frozen=saved.read_bytes()
                simulate(1,"08","morning")
                self.assertEqual(saved.read_bytes(),frozen)
                simulate(2,"10","morning")
                self.assertFalse((p.BOOK/"plans/2026-12-22.json").exists())
                for i in (4,6):
                    simulate(i,"19","evening")
                self.assertEqual(len(list((p.BOOK/"reviews").glob("2026-12-21-*.json"))),3)
                self.assertTrue(p.read(p.BOOK/"summary.json")["groups"])
                v2 = p.read(p.BOOK/"optimizer_v2_latest.json")
                self.assertFalse(v2["official_publication_allowed"])
                self.assertEqual(v2["unique_stock_count"],1)
                self.assertTrue(p.read(p.BOOK/"optimizer_v2_summary.json")["comparison"])
                self.assertIn("optimized_plan",p.read(saved)["rows"][0])
                self.assertIn("v3_rows",p.read(saved))
                v3=p.read(p.BOOK/"optimizer_v3_latest.json")
                self.assertFalse(v3["official_publication_allowed"])
                self.assertEqual(v3["unique_stock_count"],1)
                self.assertEqual(v3["expanded_coverage"],"unavailable")
                self.assertEqual(v3["entry_eligible"],0)
                self.assertTrue(p.read(p.BOOK/"optimizer_v3_summary.json")["comparison"])
                self.assertEqual(len(list((p.BOOK/"v3_reviews").glob("2026-12-21-*.json"))),3)
                v4=p.read(p.BOOK/"optimizer_v4_latest.json")
                self.assertEqual(v4["weights"],{"chart":30,"sector":25,"market":10,"volume_supply":5,"order_fit":30})
                self.assertEqual(v4["unique_stock_count"],1)
                self.assertEqual(v4["complete_evaluations"],0)
                self.assertFalse(v4["official_publication_allowed"])
                self.assertTrue(p.read(p.BOOK/"optimizer_v4_summary.json")["comparison"])
                self.assertIn("v4_evaluation",p.read(saved)["v3_rows"][0])
                self.assertNotIn("v4_evaluation",v3["results"][0])
                v5=p.read(p.BOOK/"optimizer_v5_latest.json")
                self.assertEqual(v5["unique_stock_count"],1)
                self.assertEqual(v5["entry_eligible"],0)
                self.assertFalse(v5["official_publication_allowed"])
                self.assertIn("v5_result",p.read(saved)["v3_rows"][0])
                self.assertNotIn("v5_result",v3["results"][0])
                v6=p.read(p.BOOK/"optimizer_v6_latest.json")
                self.assertEqual(v6["unique_stock_count"],1)
                self.assertEqual(v6["credit_evaluated_count"],0)
                self.assertEqual(v6["entry_eligible"],0)
                self.assertFalse(v6["official_publication_allowed"])
                self.assertIn("v6_result",p.read(saved)["v3_rows"][0])
                self.assertNotIn("v6_result",v3["results"][0])
                self.assertTrue(p.read(p.BOOK/"optimizer_v6_summary.json")["comparison"])
                self.assertTrue(p.read(p.BOOK/"optimizer_v5_summary.json")["comparison"])
            finally:
                os.chdir(cwd)


    def test_v3_expanded_cohort_guard(self):
        from test_order_optimizer import V3Optimizer
        import copy
        row,window,atr=V3Optimizer.fixture()
        row.update(code="1234",name="test",base_date="2026-12-23")
        row["metrics"].update(code="1234",base_date=row["base_date"])
        source=dict(base_date=row["base_date"],results=[row])
        inputs=dict(atr={"1234":atr,"5678":atr},windows={"1234":window,"5678":window})
        extra=copy.deepcopy(row)
        extra["code"]="5678";extra["metrics"]["code"]="5678"
        expanded=dict(base_date=row["base_date"],results=[extra])
        rows,coverage=p.make_v3_rows(source,inputs,[{"code":"1234"}],expanded)
        self.assertEqual(coverage,"all_uncapped_25ma_hits")
        self.assertEqual([x["source"] for x in rows],["original","uncapped_25ma"])
        self.assertTrue(all(not x["official_publication_allowed"] for x in rows))
        expanded["base_date"]="2026-12-22"
        rows,coverage=p.make_v3_rows(source,inputs,[{"code":"1234"}],expanded)
        self.assertEqual((len(rows),coverage),(1,"unavailable"))

    def test_uncapped_screen_same_filters(self):
        # Exercise the actual function body without importing data-feed modules.
        import ast
        import pandas as pd
        import numpy as np
        source=ast.parse(Path("screener.py").read_text())
        names=("PRICE_MIN","PRICE_MAX","HIGH52_GAP_MIN","HIGH52_GAP_MAX",
               "AVG_TURNOVER_5D_MIN","VOLUME_RATIO_MIN","VOLUME_RATIO_MAX",
               "MA5_GAP_MIN","MA25_GAP_MIN","MA25_GAP_MAX")
        nodes=[node for node in source.body if
               (isinstance(node,ast.FunctionDef) and node.name=="apply_screen") or
               (isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id in names for t in node.targets))]
        from order_optimizer import screen_frame
        ns={"pd":pd,"np":np,"screen_frame":screen_frame};exec(compile(ast.Module(body=nodes,type_ignores=[]),"screener.py","exec"),ns)
        df=pd.DataFrame([dict(code=str(i),close=2000,high52_gap_pct=-5,avg_turnover_5d=2e9+i,
                              volume_ratio_20d=1.5,ma5_gap_pct=1,ma25_gap_pct=1) for i in range(15)])
        df.loc[0,"volume_ratio_20d"]=0.2
        limited=ns["apply_screen"](df)
        expanded=ns["apply_screen"](df,limit=None)
        self.assertEqual(len(limited),10)
        self.assertEqual(len(expanded),14)
        self.assertNotIn("0",set(expanded["code"]))
        self.assertEqual(limited["code"].tolist(),expanded.head(10)["code"].tolist())

    def test_etf_cache_requires_guarded_same_session(self):
        from unittest.mock import patch
        import sector_indices as si
        cwd = Path.cwd()
        with TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                rows = [dict(sector=r["sector"], symbol=r["symbol"], base_date="2026-12-22",
                             close=100, data_quality_status="ok") for r in si.SECTORS]
                payload = dict(latest_base_date="2026-12-22", sector_count=18,
                               processed_count=18, failure_count=0, results=rows)
                path = p.ROOT / "sector_indices_latest.json"
                with patch.dict(os.environ, BASE_DATE="2026-12-22"):
                    p.write(path, payload)
                    with self.assertRaises(ValueError):
                        p.reuse_etf()
                    for row in rows:
                        row["history_validation"] = "xtks_consecutive_v1"
                    p.write(path, payload)
                    p.reuse_etf()
                    self.assertTrue(Path(".phase_cached").exists())
                    rows[0]["base_date"] = "2026-12-21"
                    p.write(path, payload)
                    with self.assertRaises(ValueError):
                        p.reuse_etf()
            finally:
                os.chdir(cwd)
