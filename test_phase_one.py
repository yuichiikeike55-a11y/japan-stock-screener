from datetime import datetime
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import copy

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
                stats=p.read(p.BOOK/"strategy_performance_latest.json")
                self.assertEqual(len(stats["groups"]),24)
                self.assertEqual(len(list((p.BOOK/"strategy_reviews").glob("2026-12-21-*.json"))),3)
                self.assertFalse(stats["official_publication_allowed"])
                self.assertTrue(all(x["cohorts"]["selected_eligible"]["target1"]["win_pct"] is None for x in stats["groups"]))
                rank_stats=p.read(p.BOOK/"rank_performance_latest.json")
                self.assertFalse(rank_stats["official_publication_allowed"])
                self.assertEqual(len(rank_stats["groups"]),30)
                self.assertEqual(rank_stats["review_count"],stats["review_count"])
                self.assertTrue(all(x["comparison"]["target1"]["ordering"]["win_pct"]=="insufficient_sample"
                                    for x in rank_stats["groups"]))
                comp=p.read(p.BOOK/"component_performance_latest.json")
                self.assertFalse(comp["official_publication_allowed"])
                self.assertEqual(comp["review_count"],stats["review_count"])
                self.assertEqual(comp["group_count"],54)
                self.assertEqual(len(comp["reports"]),6)
                for shard in comp["reports"]:
                    content=p.read(Path(shard["path"]))
                    self.assertEqual(content["as_of"],comp["as_of"])
                    self.assertEqual(len(content["groups"]),9)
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


class StrategyReview(unittest.TestCase):
    @staticmethod
    def fixture():
        def alternative(strategy,decision):
            valid=decision in ("eligible","watch")
            return dict(strategy=strategy,plan=dict(ORDER,order="paper" if valid else "skip"),
                evaluation=dict(screen_contract={"matched":True},entry_decision=decision,
                    rank="B" if decision=="eligible" else None if decision=="watch" else "C",
                    score=75 if decision=="eligible" else None if decision=="watch" else 65,
                    max_score=95 if decision=="watch" else 100,
                    missing_components=["credit"] if decision=="watch" else [],
                    chart_breakdown=dict(entry_confirmed=valid,score=25,weights={"trend":10}),
                    score_cap=100 if valid else 69.9,components={"chart":25,"order_fit":30}))
        first=alternative("25MA_pullback","eligible")
        second=alternative("reacceleration_pullback","eligible")
        skip=alternative("initial_breakout_pullback","skip")
        v5=dict(first,alternatives=[first,second,skip])
        third=alternative("25MA_pullback","watch")
        v6=dict(third,alternatives=[third])
        snapshot=dict(base_date="2026-12-23",v3_rows=[dict(code="1234",source="original",close=100,
            v5_result=v5,v6_result=v6)])
        bars={"1234":{"2026-12-23":[100,103,99,100,1],"2026-12-24":[100,112,96,110,1]}}
        return snapshot,bars,["2026-12-24"]

    def test_binary_reference_preserves_research_but_never_buy(self):
        snapshot,bars,days=self.fixture()
        old=p.strategy_review(snapshot,bars,days)
        legacy=next(r for r in old if r["model"]=="v6")
        self.assertNotIn("research_reference",legacy)
        self.assertEqual(p.preserve_strategy_outcomes(old,p.strategy_review(snapshot,bars,days)),old)
        ev=snapshot["v3_rows"][0]["v6_result"]["alternatives"][0]["evaluation"]
        ev.update(decision_policy="binary_entry_v1",entry_decision="skip",research_reference=True)
        rows=p.strategy_review(snapshot,bars,days)
        ref=next(r for r in rows if r["model"]=="v6")
        self.assertEqual(ref["decision"],"skip")
        self.assertTrue(ref["reference"])
        self.assertTrue(ref["research_reference"])
        self.assertFalse(ref["eligible"])
        self.assertIn("target1",ref["outcomes"])

    def test_multiple_matches_and_reference_only(self):
        snapshot,bars,days=self.fixture()
        rows=p.strategy_review(snapshot,bars,days)
        self.assertEqual(len(rows),4)
        self.assertEqual(len([r for r in rows if r["selected"] and r["eligible"]]),1)
        self.assertEqual(len([r for r in rows if r["eligible"]]),2)
        self.assertEqual(len([r for r in rows if r["reference"]]),3)
        ref=next(r for r in rows if r["model"]=="v6")
        self.assertIsNone(ref["rank"])
        self.assertFalse(ref["eligible"])
        self.assertEqual(ref["outcomes"]["target1"]["r_multiple"],2)
        self.assertEqual(ref["outcomes"]["target2"]["state"],"mark")
        self.assertEqual(ref["planned_rr"]["target2"],5)
        self.assertNotIn("outcomes",next(r for r in rows if not r["reference"]))
        self.assertEqual(p.strategy_review({"v3_rows":[]},bars,days),[])

    def test_wrong_base_and_immutable_completed_outcomes(self):
        snapshot,bars,days=self.fixture()
        completed=p.strategy_review(snapshot,bars,days)
        changed=copy.deepcopy(bars);changed["1234"][days[0]]=[100,101,94,95,1]
        new=p.strategy_review(snapshot,changed,days)
        self.assertEqual(p.preserve_strategy_outcomes(completed,new),completed)
        changed["1234"]["2026-12-23"][3]=101
        missing=p.strategy_review(snapshot,changed,days)
        self.assertTrue(all(r["outcomes"]["target1"]["state"]=="missing" for r in missing if r["reference"]))
        self.assertEqual(p.preserve_strategy_outcomes(missing,copy.deepcopy(completed)),completed)

    def test_reject_duplicate_strategy_or_changed_frozen_metadata(self):
        snapshot,bars,days=self.fixture()
        rows=p.strategy_review(snapshot,bars,days)
        modified=copy.deepcopy(rows);modified[0]["rank"]="S"
        with self.assertRaises(ValueError):
            p.preserve_strategy_outcomes(rows,modified)
        snapshot["v3_rows"][0]["v5_result"]["alternatives"].append(snapshot["v3_rows"][0]["v5_result"]["alternatives"][0])
        with self.assertRaises(ValueError):
            p.strategy_review(snapshot,bars,days)

    def test_stats_fill_win_and_risk_denominators(self):
        events=[p.outcome(ORDER,[[100,112,96,110,1]],"target1"),
            p.outcome(ORDER,[[100,101,94,95,1]],"target1"),
            p.outcome(ORDER,[[100,111,94,100,1]],"target1"),
            p.outcome(ORDER,[[105,111,101,108,1]],"target1"),
            {"state":"missing"}, {"state":"gap_below_stop"}]
        events[0]["r_multiple"]=2;events[1]["r_multiple"]=-1
        stat=p.strategy_stats([{"outcomes":{"target1":e},"planned_rr":{"target1":2}} for e in events],"target1")
        self.assertEqual((stat["candidates"],stat["assessed"],stat["filled"],stat["resolved"]),(6,5,3,2))
        self.assertEqual((stat["fill_pct"],stat["win_pct"],stat["expectancy_pct"],stat["mean_r_multiple"]),(60,50,2.5,.5))
        self.assertEqual((stat["payoff_ratio"],stat["profit_factor"],stat["missing"],stat["ambiguous"]),(2,2,1,1))
        self.assertEqual(stat["ambiguous_win_bounds_pct"],[33.33,66.67])
        self.assertEqual(stat["sample_status"],"small_sample")
        self.assertIsNone(p.strategy_stats([],"target1")["win_pct"])

    def test_aggregate_cohorts_and_empty_groups(self):
        snapshot,bars,days=self.fixture()
        rows=p.strategy_review(snapshot,bars,days)
        cwd=Path.cwd()
        with TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                p.write(p.BOOK/"strategy_reviews/2026-12-24-1.json",
                    dict(sessions=1,strategy_day="2026-12-24",rows=rows))
                groups=p.strategy_performance()["groups"]
                self.assertEqual(len(groups),24)
                lookup={(r["model"],r["strategy"],r["sessions"]):r for r in groups}
                a=lookup[("v5","25MA_pullback",1)]
                b=lookup[("v5","reacceleration_pullback",1)]
                c=lookup[("v6","25MA_pullback",1)]
                self.assertEqual(a["cohorts"]["selected_eligible"]["orders"],1)
                self.assertEqual(b["cohorts"]["selected_eligible"]["orders"],0)
                self.assertEqual(b["cohorts"]["independent_eligible"]["target1"]["wins"],1)
                self.assertEqual(c["cohorts"]["reference_confirmed"]["target1"]["wins"],1)
                self.assertEqual(c["cohorts"]["independent_eligible"]["orders"],0)
                self.assertIsNone(lookup[("v6","volume_initial_catch",5)]["cohorts"]["reference_confirmed"]["target2"]["win_pct"])
            finally:
                os.chdir(cwd)


class RankReview(unittest.TestCase):
    @staticmethod
    def row(code,rank="B",model="v5",strategy="25MA_pullback",selected=True,event=None):
        score={"S":95,"A":85,"B":75,"C":65,"D":55,"E":45,None:None}[rank]
        eligible=rank in ("S","A","B")
        r=dict(code=code,model=model,strategy=strategy,selected=selected,reference=eligible or rank is None,
            rank=rank,score=score,max_score=95 if rank is None else 100,
            missing_components=["credit"] if rank is None else [],eligible=eligible,
            decision="eligible" if eligible else "watch" if rank is None else "skip")
        if eligible:
            r["planned_rr"]={"target1":2,"target2":5}
            r["outcomes"]={t:copy.deepcopy(event or {"state":"missing"}) for t in p.STRATEGY_TARGETS}
        return r

    @staticmethod
    def save(day,rows,n=1,end=None):
        p.write(p.BOOK/"strategy_reviews"/f"{day}-{n}.json",
            dict(model=p.STRATEGY_REVIEW_MODEL,strategy_day=day,end_date=end or day,sessions=n,rows=rows))

    @staticmethod
    def selected(report,model="v5",n=1):
        return next(x for x in report["groups"] if x["scope"]=="selected_stock" and x["model"]==model and x["sessions"]==n)

    def setUp(self):
        self.cwd=Path.cwd();self.tmp=TemporaryDirectory();os.chdir(self.tmp.name)
        self.addCleanup(self.tmp.cleanup);self.addCleanup(os.chdir,self.cwd)

    def test_empty_bands_and_comparison(self):
        report=p.rank_performance("2026-12-24")
        self.assertEqual(len(report["groups"]),30)
        self.assertEqual(report["review_count"],0)
        item=self.selected(report)
        self.assertEqual(set(item["bands"]),set(p.RANK_BANDS))
        self.assertIsNone(item["bands"]["S"]["target1"]["win_pct"])
        self.assertEqual(item["comparison"]["target1"]["ordering"]["win_pct"],"insufficient_sample")

    def test_rank_counts_and_no_hypothetical_lower_grade_orders(self):
        rows=[self.row(str(i).zfill(4),rank) for i,rank in enumerate(("S","A","B","C","D","E",None))]
        # A watch-only reference might have a paper outcome, never count as a buy.
        rows[-1]["outcomes"]={"target1":{"state":"target","entry":100,"return_pct":10}}
        self.save("2026-12-24",rows)
        item=self.selected(p.rank_performance("2026-12-24"))
        for rank in p.RANK_BANDS:
            band=item["bands"][rank];self.assertEqual(band["candidates"],1)
            self.assertEqual(band["orders"],int(rank in ("S","A","B")))
        self.assertEqual(item["bands"]["unranked"]["target1"]["resolved"],0)
        self.assertIsNone(item["bands"]["C"]["target1"]["expectancy_pct"])

    def test_strategy_model_and_horizon_not_pooled(self):
        first=self.row("1234","A",event=p.outcome(ORDER,[[100,112,96,110,1]],"target1"))
        second=self.row("1234","B",strategy="reacceleration_pullback",selected=False,
                        event=p.outcome(ORDER,[[100,101,94,95,1]],"target1"))
        third=self.row("1234",None,model="v6")
        self.save("2026-12-24",[first,second,third])
        self.save("2026-12-24",[first],n=3,end="2026-12-28")
        report=p.rank_performance("2026-12-28")
        sel=self.selected(report)
        self.assertEqual(sel["bands"]["A"]["target1"]["win_pct"],100)
        self.assertEqual(sel["bands"]["B"]["orders"],0)
        ind=next(x for x in report["groups"] if x["model"]=="v5" and x["sessions"]==1 and x["strategy"]=="reacceleration_pullback")
        self.assertEqual(ind["bands"]["B"]["target1"]["win_pct"],0)
        self.assertEqual(self.selected(report,"v6")["bands"]["unranked"]["candidates"],1)
        self.assertEqual(self.selected(report,n=3)["bands"]["A"]["orders"],1)

    def test_expected_return_per_order_and_missing(self):
        events=[p.outcome(ORDER,[[100,112,96,110,1]],"target1"),
                p.outcome(ORDER,[[100,101,94,95,1]],"target1"),
                {"state":"unfilled"},{"state":"gap_below_stop"},{"state":"missing"},
                {"state":"ambiguous","entry":100}]
        self.save("2026-12-24",[self.row(f"{i:04d}","B",event=e) for i,e in enumerate(events)])
        a=self.selected(p.rank_performance("2026-12-24"))["bands"]["B"]["target1"]
        self.assertEqual((a["resolved"],a["win_pct"],a["expectancy_pct"],a["opportunity_expectancy_pct"]),(2,50,2.5,1.25))
        self.assertEqual((a["opportunity_assessed"],a["opportunity_unknown"],a["resolved_sessions"]),(4,2,1))
        self.assertFalse(a["rank_comparison_ready"])

    def test_30_trades_one_day_not_enough(self):
        evt=p.outcome(ORDER,[[100,112,96,110,1]],"target1")
        self.save("2026-12-24",[self.row(f"{i:04d}","S",event=evt) for i in range(30)])
        a=self.selected(p.rank_performance("2026-12-24"))["bands"]["S"]["target1"]
        self.assertEqual(a["resolved"],30)
        self.assertEqual(a["resolved_sessions"],1)
        self.assertFalse(a["rank_comparison_ready"])

    def test_adjacent_ordering_and_inversion(self):
        win=p.outcome(ORDER,[[100,112,96,110,1]],"target1")
        lose=p.outcome(ORDER,[[100,101,94,95,1]],"target1")
        for day in ("2026-12-18","2026-12-21","2026-12-22","2026-12-23","2026-12-24"):
            rows=[]
            for rank_i,(rank,wins) in enumerate([("S",4),("A",6),("B",2)]):
                rows.extend(self.row(f"{rank_i}{i:03d}",rank,event=win if i<wins else lose) for i in range(6))
            self.save(day,rows)
        out=self.selected(p.rank_performance("2026-12-24"))
        comp=out["comparison"]["target1"]
        self.assertEqual(comp["ordering"]["win_pct"],"inversion_observed")
        self.assertEqual(comp["ordering"]["expectancy_pct"],"inversion_observed")
        self.assertEqual(comp["adjacent"][0]["metrics"]["win_pct"]["status"],"inverted")
        self.assertEqual(comp["adjacent"][1]["metrics"]["win_pct"]["status"],"higher")

    def test_rank_inconsistency_rejected(self):
        for changes in ({"rank":"S"},{"eligible":False},{"max_score":95},{"missing_components":["credit"]},
                        {"reference":False},{"decision":"watch"}):
            r=self.row("1234","B");r.update(changes)
            self.save("2026-12-24",[r])
            with self.assertRaises(ValueError): p.rank_performance("2026-12-24")

    def test_duplicate_selected_or_identical_rows_rejected(self):
        row=self.row("1234")
        for other in (row,self.row("1234",strategy="reacceleration_pullback")):
            self.save("2026-12-24",[row,other])
            with self.assertRaises(ValueError): p.rank_performance("2026-12-24")

    def test_future_or_wrong_review_identity_rejected(self):
        self.save("2026-12-24",[self.row("1234","S")],3,"2026-12-28")
        report=p.rank_performance("2026-12-24")
        self.assertEqual(report["review_count"],0)
        self.assertEqual(report["future_reviews_excluded"],1)
        self.assertEqual(self.selected(report,n=3)["bands"]["S"]["orders"],0)
        self.save("2026-12-24",[],3,"2026-12-24")
        with self.assertRaises(ValueError): p.rank_performance("2026-12-24")


class ComponentReview(unittest.TestCase):
    def setUp(self):
        self.cwd=Path.cwd();self.tmp=TemporaryDirectory();os.chdir(self.tmp.name)
        self.addCleanup(self.tmp.cleanup);self.addCleanup(os.chdir,self.cwd)

    @staticmethod
    def row(code="1234", model="v6", credit=3, sector=15, watch=False, event=None,
            strategy="25MA_pullback",selected=True):
        weights=p.component_weights(model,strategy)
        parts={"chart":24,"sector":sector,"market":8,"order_fit":30,
                "credit" if model=="v6" else "volume_supply":credit}
        if model=="v6":
            # Construct leaves from actual strategy-specific maximums.
            ch=p.V6_CHART_WEIGHTS[strategy]
            leaf=dict(trend=ch["trend"]*.8,pattern=ch["pattern"]*.8,momentum=ch["momentum"]*.8,
                      volume_liquidity=ch["volume_liquidity"]*.8)
            vol=dict(screen_volume_ratio=weights["chart_volume_growth"]*.8,liquidity_turnover=1.6)
        else:
            t,a,b=p.V5_CHART_WEIGHTS[strategy];ch=dict(trend=t,pattern=a,momentum=b)
            leaf=dict(trend=t*.8,pattern=a*.8,momentum=b*.8,volume_liquidity=None);vol=None
        raw=sum(v for v in parts.values() if v is not None)
        watch=watch or credit is None
        score=None if watch else raw
        rank=None if watch else next(l for c,l in zip((90,80,70,60,50,0),"SABCDE") if score>=c)
        r=RankReview.row(code,rank,model,strategy,selected,event)
        r.update(components=parts,max_score=sum(weights[k] for k,v in parts.items() if v is not None),
                 score=score,chart_score=24,chart_weights=ch,chart_subscores=leaf,volume_breakdown=vol,
                 missing_components=[k for k,v in parts.items() if v is None],reference=True,
                 eligible=not watch,decision="watch" if watch else "eligible")
        r["outcomes"]={t:copy.deepcopy(event or {"state":"missing"}) for t in p.STRATEGY_TARGETS}
        return r

    @staticmethod
    def group(out,model="v6",scope="independent_eligible",strategy="25MA_pullback",n=1):
        return next(g for g in out["groups"] if (g["model"],g["scope"],g["strategy"],g["sessions"])==(model,scope,strategy,n))

    def test_valid_leaf_scores_and_model_separation(self):
        for model in p.STRATEGY_MODELS:
            for strategy in p.SCREEN_RULES:
                r=self.row(model=model,strategy=strategy)
                values,errors=p.component_values(r)
                self.assertEqual(errors,[])
                self.assertAlmostEqual(sum(v for k,v in values.items() if k.startswith("chart_")),24)
                if model=="v6":
                    self.assertIn("credit",values);self.assertNotIn("volume_supply",values)
                    self.assertIn("chart_volume_growth",values);self.assertIn("chart_turnover",values)
                else:
                    self.assertNotIn("credit",values);self.assertIn("volume_supply",values)
                    self.assertNotIn("chart_volume_growth",values)

    def test_real_scoring_fixture_matches_frozen_component_contract(self):
        from test_order_optimizer import V6VolumeCredit
        from order_optimizer import evaluate_v5_strategies,evaluate_v6_strategies,authorized_credit_scores
        row,window,atr=V6VolumeCredit.fixture()
        old=evaluate_v5_strategies(row,atr,window,15)
        credit,dates,now=V6VolumeCredit.credit_fixture()
        verified,_=authorized_credit_scores(credit,"2026-12-23",dates,now)
        new=evaluate_v6_strategies(row,atr,window,old,verified["1234"])
        frozen=dict(base_date="2026-12-23",v3_rows=[dict(code="1234",source="original",close=100,
                   v5_result=old,v6_result=new)])
        reviews=p.strategy_review(frozen,{},["2026-12-24"])
        self.assertEqual(len(reviews),8)
        for r in reviews:
            values,errors=p.component_values(r)
            self.assertEqual(errors,[],(r["model"],r["strategy"]))
            self.assertAlmostEqual(sum(v for k,v in values.items() if k.startswith("chart_")),values["chart"])

    def test_missing_credit_not_zero_watch_not_buy(self):
        zero=self.row(code="1234",credit=0)
        missing=self.row(code="2345",credit=None)
        RankReview.save("2026-12-24",[zero,missing])
        out=p.component_performance("2026-12-24")
        a=self.group(out);b=self.group(out,scope="independent_watch_reference")
        self.assertEqual(a["items"]["credit"]["bands"]["low"]["n"],1)
        self.assertEqual(a["items"]["credit"]["missing"],0)
        self.assertEqual(b["items"]["credit"]["missing"],1)
        self.assertEqual(b["items"]["credit"]["bands"]["low"]["n"],0)
        self.assertEqual(b["items"]["sector"]["known"],1)
        self.assertEqual(self.group(out,scope="selected_eligible",strategy=None)["orders"],1)

    def test_fixed_bands_exact_boundaries(self):
        self.assertEqual([p.component_band(x,20) for x in (0,9.999,10,14.999,15,20)],
                         ["low","low","middle","middle","high","high"])

    def test_missing_or_corrupt_breakdowns_fail_closed(self):
        r=self.row();r["components"]["credit"]=6
        vals,err=p.component_values(r)
        self.assertTrue(all(v is None for v in vals.values()));self.assertEqual(err,["invalid_root_components"])
        r=self.row();r["volume_breakdown"]["screen_volume_ratio"]=999
        vals,err=p.component_values(r)
        self.assertEqual(err,["invalid_chart_breakdown"])
        self.assertEqual(vals["credit"],3);self.assertIsNone(vals["chart_volume_growth"])
        r=self.row();r["max_score"]=95
        self.assertEqual(p.component_values(r)[1],["invalid_root_components"])

    def test_outcome_denominator_and_unknown_excluded(self):
        events=[p.outcome(ORDER,[[100,112,96,110,1]],"target1"),{"state":"unfilled"},
                {"state":"ambiguous","entry":100},{"state":"missing"}]
        RankReview.save("2026-12-24",[self.row(str(i).zfill(4),event=e) for i,e in enumerate(events)])
        band=self.group(p.component_performance("2026-12-24"))["items"]["credit"]["bands"]["middle"]["target1"]
        self.assertEqual((band["orders"],band["resolved"],band["win_pct"],band["expectancy_pct"]),(4,1,100,10))
        self.assertEqual((band["opportunity_assessed"],band["opportunity_unknown"],band["opportunity_expectancy_pct"]),(2,2,5))
        self.assertFalse(band["comparison_ready"])

    def test_correlation_gates_and_no_parent_child(self):
        self.assertEqual(p.component_association([("2026-12-24",i,i) for i in range(30)])["status"],"insufficient_sample")
        pairs=[(f"d{i//6}",i,2*i) for i in range(30)]
        self.assertEqual(p.component_association(pairs)["r"],1)
        self.assertEqual(p.component_association([(d,x,1) for d,x,_ in pairs])["status"],"constant_input")
        r=self.row();values,_=p.component_values(r)
        overlap=p.component_overlap([("2026-12-24",r,values)],p.component_weights("v6","25MA_pullback"))
        self.assertFalse(any("chart" in (x["a"],x["b"]) and any(k.startswith("chart_") for k in (x["a"],x["b"])) for x in overlap))
        self.assertTrue(any(set((x["a"],x["b"]))=={"chart_volume_growth","chart_turnover"} for x in overlap))

    def test_score_performance_and_overlap_on_adequate_sample(self):
        win=p.outcome(ORDER,[[100,112,96,110,1]],"target1")
        loss=p.outcome(ORDER,[[100,101,94,95,1]],"target1")
        for day in ("2026-12-18","2026-12-21","2026-12-22","2026-12-23","2026-12-24"):
            rows=[self.row(f"{i:04d}",credit=0,sector=10,event=loss) for i in range(6)]
            rows.extend(self.row(f"{i+6:04d}",credit=5,sector=25,event=win) for i in range(6))
            RankReview.save(day,rows)
        out=self.group(p.component_performance("2026-12-24"))
        c=out["items"]["credit"]
        self.assertEqual(c["high_minus_low"]["target1"]["win_pct"],100)
        self.assertEqual(c["high_minus_low"]["target1"]["expectancy_pct"],15)
        self.assertEqual(c["association"]["target1"]["resolved_return"]["r"],1)
        pair=next(x for x in out["score_overlap"] if {x["a"],x["b"]}=={"credit","sector"})
        self.assertEqual((pair["r"],pair["n"],pair["sessions"]),(1,60,5))

    def test_sparse_shards_and_future_exclusion(self):
        RankReview.save("2026-12-24",[self.row()],3,"2026-12-28")
        p.write_component_performance("2026-12-24",datetime.fromisoformat("2026-12-24T18:30:00+09:00"))
        idx=p.read(p.BOOK/"component_performance_latest.json")
        self.assertEqual((idx["review_count"],idx["future_reviews_excluded"],idx["group_count"]),(0,1,54))
        self.assertEqual(len(idx["reports"]),6)
        for i in idx["reports"]:
            file=Path(i["path"]);data=p.read(file)
            self.assertLess(file.stat().st_size,1_000_000)
            self.assertEqual(len(data["groups"]),9)
            self.assertEqual(data["as_of"],idx["as_of"])
