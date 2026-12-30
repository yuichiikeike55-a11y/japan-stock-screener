import copy
import unittest
from unittest.mock import patch
import order_optimizer as optimizer_module
from order_optimizer import *

def sample():
    # Synthetic levels: baseline stop 98, confirmed lower band 94–98.
    return dict(code="1234",primary_strategy="25MA_pullback",
        metrics=dict(close=102,ma25=100,ma5=101,previous_low=99,low=99,
            low20=92,high20=113,high52=120,
            daily_volume_profile=dict(method="daily_typical_price_estimate",window_sessions=20,
                band_width=4,bands=[
                    dict(lower=90,upper=94,sessions=3,volume=3),
                    dict(lower=94,upper=98,sessions=8,volume=10),
                    dict(lower=98,upper=102,sessions=5,volume=5),
                    dict(lower=106,upper=110,sessions=4,volume=4)])),
        trend_summary=dict(stock_ma25_direction="up",sector_ma25_direction="up",sector_direction_status="verified"),
        final_evaluation=dict(safety={},multi_strategy_bonus=0,
            score_breakdown=dict(strategy_fit=35,sector=25,technical=15,market=15,volume_supply=10)))

class OrderOptimizer(unittest.TestCase):
    def test_anchor_not_atr_generated(self):
        row=sample()
        # Remove overhead peak so high20 caps the first target. A 7-yen stop
        # under the 94–98 band clears ATR and RR.
        m=row["metrics"]
        m["daily_volume_profile"]["bands"][-1]["volume"]=1
        # Last isolated band is itself a peak; use a confirmed pivot below basis
        # instead and make the profile absent. The stop remains anchored.
        m.pop("daily_volume_profile")
        p=plan_v2(row,5,{"lows":[94],"highs":[]})
        self.assertEqual(p["order"],"paper")
        self.assertEqual((p["buy"],p["stop"]),(100,93))
        self.assertEqual(p["stop_anchor"],94)
        self.assertGreaterEqual(p["rr1"],1.5)
        self.assertGreaterEqual(p["atr_ratio"],1)
        self.assertLessEqual(p["atr_ratio"],1.5)
        self.assertEqual(p["order_fit"],15)

    def test_first_resistance_not_skipped(self):
        p=plan_v2(sample(),5,{"lows":[],"highs":[100.5]})
        self.assertLessEqual(p["target1"],100)
        self.assertEqual(p["order"],"skip")

    def test_hard_original_basis_and_negation(self):
        for flag in ("basis","negated"):
            row=sample()
            if flag=="basis": row["metrics"]["ma25"]=row["metrics"]["close"]
            else: row["final_evaluation"]["safety"]["strategy_negated"]=True
            p=plan_v2(row,5,{"lows":[94],"highs":[]})
            self.assertEqual(p["order"],"skip")
            self.assertNotIn("buy",p)
            self.assertEqual(p["order_fit"],0)

    def test_missing_atr_is_not_zero(self):
        p=plan_v2(sample(),None)
        self.assertIsNone(p["order_fit"])
        self.assertIsNone(score_v2(sample(),p)["rank"])
        self.assertIn("order_fit",score_v2(sample(),p)["missing_components"])

    def test_atr_stages(self):
        self.assertEqual([atr_points(x) for x in (.49,.5,.749,.75,.99,1)], [0,1,1,3,3,5])

    def test_score_caps_and_missing(self):
        row=sample()
        p=plan_v2(row,5,{"lows":[94],"highs":[100.5]})
        self.assertEqual(score_v2(row,p)["rank"],"C")
        row["metrics"].pop("daily_volume_profile")
        p=plan_v2(row,8,{"lows":[94],"highs":[]})
        self.assertEqual(p["order"],"paper")
        self.assertEqual(score_v2(row,p)["rank"],"A")
        p=plan_v2(row,5,{"lows":[94],"highs":[]})
        self.assertEqual(score_v2(row,p)["rank"],"S")
        row["trend_summary"].update(stock_ma25_direction="down",sector_ma25_direction="down")
        self.assertEqual(score_v2(row,p)["rank"],"C")
        row["trend_summary"]["sector_ma25_direction"]=None
        self.assertIsNone(score_v2(row,p)["rank"])
        row["final_evaluation"]["score_breakdown"]["market"]=None
        r=score_v2(row,p)
        self.assertIsNone(r["rank"])
        self.assertEqual(r["max_score"],85)

    def test_preexisting_warning_cap(self):
        row=sample()
        row["final_evaluation"]["safety"]["data_quality_warning"]=True
        row["metrics"].pop("daily_volume_profile")
        p=plan_v2(row,5,{"lows":[94],"highs":[]})
        self.assertEqual(score_v2(row,p)["rank"],"B")

    def test_forged_s_approval_rejected(self):
        row=sample()
        self.assertIsNone(score_v2(row,dict(order="paper",order_fit=15,atr_ratio=1))["rank"])
        row["metrics"].pop("daily_volume_profile")
        p=plan_v2(row,5,{"lows":[94],"highs":[]})
        p["stop"]=p["buy"]-1
        self.assertIsNone(score_v2(row,p)["rank"])

    def test_no_artificial_target_or_stop(self):
        row=sample()
        row["metrics"].pop("daily_volume_profile")
        row["metrics"]["low20"]=50
        p=plan_v2(row,10)
        self.assertEqual(p["order"],"skip")
        if "stop" in p:
            self.assertEqual(p["stop"],98)
            self.assertLessEqual(p["target1"],113)

    def test_no_mutation(self):
        r=sample(); saved=copy.deepcopy(r)
        plan_v2(r,5)
        self.assertEqual(r,saved)

    def test_pivot_only_confirmed(self):
        w=[[100,101,99,100,1] for _ in range(20)]
        w[5]=[100,112,89,100,1]
        w[-1]=[100,120,80,100,1]
        levels=confirmed_pivots(w,4)
        self.assertEqual(levels,{"lows":[89],"highs":[112]})
        self.assertEqual(confirmed_pivots(w[:-1],4),{"lows":[],"highs":[]})

    def test_profile_invalid_coverage(self):
        p=sample()["metrics"]["daily_volume_profile"]
        p["bands"][0]["sessions"]=2
        self.assertEqual(profile_peaks(p),[])


class V3Optimizer(unittest.TestCase):
    @staticmethod
    def fixture():
        # Completed synthetic candles; two separated supports and overhead highs.
        w=[[100,104,98,102,1000] for _ in range(20)]
        w[4]=[100,104,94,102,1000]
        w[8]=[103,114,102,104,1000]
        w[13]=[101,108,95,103,1000]
        w[16]=[103,109,101,104,1000]
        w[18]=[103,105,99,104,1000]
        w[19]=[104,106,100,105,1000]
        r=sample()
        r["metrics"].pop("daily_volume_profile")
        r["metrics"].update(close=105,low=100,previous_low=99,low20=94,high20=114,
                            ma25=100,ma5=103,high52=125)
        atr=sum(max(b[1],a[3])-min(b[2],a[3]) for a,b in zip(w[-15:],w[-14:]))/14
        return r,w,atr

    def test_missing_and_misaligned_dates_fail_closed(self):
        r,w,a=self.fixture()
        self.assertIsNone(plan_v3(r,a,w[:-1])["order_fit"])
        changed=copy.deepcopy(w);changed[-1][3]+=1
        self.assertEqual(plan_v3(r,a,changed)["reason"],"unconfirmed_aligned_daily_window")
        self.assertEqual(plan_v3(r,a+1,w)["reason"],"unconfirmed_aligned_daily_window")

    def test_expanded_search_preserves_risk_constraints_and_anchors(self):
        r,w,a=self.fixture()
        p=plan_v3(r,a,w)
        self.assertGreater(p["candidate_count"],0)
        self.assertFalse(p["official_publication_allowed"])
        if "buy" in p:
            self.assertLess(p["stop"],p["stop_anchor"])
            self.assertLess(p["stop"],p["buy"])
            self.assertLess(p["buy"],r["metrics"]["close"])
            self.assertLessEqual(p["buy"],p["basis"])
            self.assertLessEqual(p["atr_ratio"],MAX_ATR)
            self.assertEqual(p["order"]=="paper",p["atr_ratio"]>=MIN_ATR and p["rr1"]>=MIN_RR)
            self.assertTrue(all(x["strength"]=="weak" and x["reclaimed"] for x in p["reclaimed_weak_resistances"]))
            self.assertTrue(all(not x["blocking"] or x["level"]<=p["buy"] or
                                below(x["level"])>=p["target1"] for x in p["resistance_evidence"]))
        self.assertEqual(p,plan_v3(r,a,w))
        self.assertEqual(score_v3(r,p)["model"],V3_MODEL)

    def test_no_bypass_of_unreclaimed_or_strong_pivots(self):
        w=[[100,101,99,100,100] for _ in range(20)]
        w[5]=[100,102,99,100,100]
        w[10]=[100,107,99,100,100]
        r=resistance_map(w,4,[])
        self.assertTrue(any(x["level"]==107 and x["strength"]=="strong" and x["blocking"] for x in r))
        self.assertTrue(any(x["level"]==102 and x["blocking"] for x in r))
        # Weak, non-prominent once-tested band reclaimed by two closes.
        w[-2]=[103,104,102,103,100]
        w[-1]=[103,104,102,103,100]
        q=resistance_map(w,4,[(102,103)])
        self.assertTrue(any(x["level"]==102 and x["strength"]=="weak" and x["reclaimed"] for x in q))
        self.assertTrue(any(x["level"]==107 and x["blocking"] for x in q))

    def test_breakout_basis_above_close_searches_retest_only(self):
        r,w,a=self.fixture()
        r["primary_strategy"]="initial_breakout_pullback"
        r["metrics"]["ma5"]=106
        self.assertEqual(plan_v2(r,a)["reason"],"basis_at_or_above_close")
        p=plan_v3(r,a,w)
        self.assertNotEqual(p["reason"],"basis_at_or_above_close")
        if "buy" in p:
            self.assertLess(p["buy"],105)
            self.assertGreaterEqual(p["buy"],r["metrics"]["ma25"])
        r["final_evaluation"]["safety"]["strategy_negated"]=True
        self.assertEqual(plan_v3(r,a,w)["reason"],"strategy_negated")

    def test_no_S_without_eligible_order_and_verified_trend(self):
        r,w,a=self.fixture()
        p=plan_v3(r,a,w[:-1])
        self.assertIsNone(score_v3(r,p)["rank"])
        p=plan_v3(r,a,w)
        r["trend_summary"].update(stock_ma25_direction="down",sector_ma25_direction="down")
        self.assertIn(score_v3(r,p)["rank"],(None,"C","D","E"))


class V4Score(unittest.TestCase):
    @staticmethod
    def full_row():
        row=sample()
        row["metrics"].update(ma25_direction="up",ma75=95,rsi14=60,touched_ma25=True,recovered_ma25=True)
        return row

    @staticmethod
    def valid_plan(atr=5,rr=2):
        b,s=100,95
        ratio=(b-s)/atr
        eligible=ratio>=MIN_ATR and rr>=MIN_RR
        return dict(model=V3_MODEL,buy=b,stop=s,target1=b+rr*(b-s),target2=120,
                    atr14=atr,atr_ratio=ratio,rr1=rr,
                    order_fit=5+5*int(rr>=MIN_RR)+atr_points(ratio),
                    order="paper" if eligible else "skip")

    def test_merged_30_no_legacy_duplicate_points(self):
        r=self.full_row();p=self.valid_plan()
        out=score_v4(r,p)
        self.assertEqual(sum(V4_WEIGHTS.values()),100)
        self.assertEqual(out["chart_breakdown"]["score"],30)
        self.assertEqual(out["score"],100)
        self.assertEqual(out["entry_decision"],"eligible")
        r["final_evaluation"]["score_breakdown"].update(strategy_fit=0,technical=0)
        r["metrics"].update(volume_ratio_prev=99,volume_ratio_20d=99)
        r["final_evaluation"].update(multi_strategy_bonus=3,consecutive_hit_bonus=2)
        self.assertEqual(out,score_v4(r,p))
        self.assertNotIn("strategy_fit",out["components"])
        self.assertNotIn("technical",out["components"])

    def test_failed_atr_and_rr_no_B_or_better(self):
        r=self.full_row()
        for p in (self.valid_plan(atr=10),self.valid_plan(rr=.5)):
            out=score_v4(r,p)
            self.assertEqual(out["entry_decision"],"skip")
            self.assertLess(out["score"],70)
            self.assertIn(out["rank"],("C","D","E"))
        self.assertEqual(order_score_30(self.valid_plan(atr=10))["atr"],0)
        self.assertEqual(order_score_30(self.valid_plan(rr=.5))["rr"],0)
        self.assertEqual(order_score_30(self.valid_plan(atr=6))["score"],27)

    def test_score_rank_both_down_and_estimate_caps(self):
        r=self.full_row();p=self.valid_plan()
        r["metrics"]["ma25_direction"]="down"
        r["trend_summary"].update(stock_ma25_direction="down",sector_ma25_direction="down")
        out=score_v4(r,p)
        self.assertEqual(out["chart_breakdown"]["trend_breakdown"]["ma25_direction"],0)
        self.assertEqual(out["score"],69.9)
        self.assertEqual(out["rank"],"C")
        self.assertEqual(out["entry_decision"],"skip")
        r["metrics"]["ma25_direction"]="up"
        r["trend_summary"].update(stock_ma25_direction="up",sector_ma25_direction="up",
                                  sector_direction_status="estimated")
        self.assertEqual(score_v4(r,p)["score"],79.9)
        self.assertEqual(score_v4(r,p)["rank"],"B")

    def test_missing_parts_no_full_score_and_forged_order(self):
        r=self.full_row();p=self.valid_plan()
        r["final_evaluation"]["score_breakdown"]["market"]=None
        out=score_v4(r,p)
        self.assertEqual(out["max_score"],90)
        self.assertIsNone(out["score"])
        self.assertIsNone(out["rank"])
        self.assertEqual(out["entry_decision"],"watch")
        p["rr1"]=100
        out=score_v4(r,p,15)
        self.assertIsNone(out["score"])
        self.assertIn("order_fit",out["missing_components"])
        self.assertNotEqual(out["entry_decision"],"eligible")

    def test_missing_chart_fields_no_zero_or_grade(self):
        r=self.full_row()
        r["metrics"].pop("ma25_direction")
        out=score_v4(r,self.valid_plan())
        self.assertIn("chart",out["missing_components"])
        self.assertIsNone(out["rank"])

    def test_all_strategy_pattern_points_bounded(self):
        r=self.full_row()
        r["metrics"].update(previous_close=101,high=110,low=98)
        for name in ("25MA_pullback","reacceleration_pullback","initial_breakout_pullback","volume_initial_catch"):
            r["primary_strategy"]=name
            c=chart_score_30(r)
            self.assertIsNotNone(c)
            self.assertTrue(0<=c["pattern"]<=12 and 0<=c["score"]<=30)


class V5Aligned(unittest.TestCase):
    @staticmethod
    def fixture():
        r,w,_=V3Optimizer.fixture()
        w=[[v*10 for v in b[:4]]+[2_000_000] for b in w]
        w[-2][4]=1_500_000
        w[-1]=[1040,1120,1000,1100,2_400_000]
        m=r["metrics"]
        m.update(close=1100,open=1040,high=1120,low=1000,volume=2_400_000,
                 previous_close=w[-2][3],previous_low=w[-2][2],previous_volume=w[-2][4],
                 volume_ratio_prev=1.6,volume_ratio_20d=1.5,
                 low20=min(b[2] for b in w),high20=max(b[1] for b in w),high52=1140,
                 ma25=1080,ma75=900,ma5=1090,ma25_direction="up",rsi14=55,
                 ma25_gap_pct=(1100/1080-1)*100,ma5_gap_pct=(1100/1090-1)*100,
                 high52_gap_pct=(1100/1140-1)*100,
                 avg_turnover_5d=2_000_000_000,touched_ma25=True,recovered_ma25=True)
        a=sum(max(y[1],x[3])-min(y[2],x[3]) for x,y in zip(w[-15:],w[-14:]))/14
        return r,w,a

    def test_rsi_ideal_inside_screen_and_weights(self):
        for strategy,weights in V5_CHART_WEIGHTS.items():
            self.assertEqual(sum(weights),30)
            if "rsi14" in SCREEN_RULES[strategy]:
                lo,hi=SCREEN_RULES[strategy]["rsi14"]
                a,b=V5_RSI_IDEAL[strategy]
                self.assertTrue(lo<=a<=b<=hi)

    def test_four_shared_filters_and_independent_scores(self):
        r,w,a=self.fixture()
        result=evaluate_v5_strategies(r,a,w,15)
        self.assertEqual(set(result["matched_strategies"]),set(SCREEN_RULES))
        self.assertEqual(len(result["alternatives"]),4)
        for alt in result["alternatives"]:
            ev=alt["evaluation"]
            self.assertTrue(ev["screen_contract"]["matched"])
            self.assertIsNotNone(ev["chart_breakdown"],alt["strategy"])
            self.assertEqual(sum(ev["chart_breakdown"]["weights"].values()),30)
            self.assertLessEqual(ev["chart_breakdown"]["score"],30)
            if ev["score"]>=70:
                self.assertEqual(ev["entry_decision"],"eligible")
        r["metrics"]["rsi14"]=61
        result=evaluate_v5_strategies(r,a,w,15)
        self.assertNotIn("volume_initial_catch",result["matched_strategies"])
        self.assertNotIn("reacceleration_pullback",result["matched_strategies"])
        self.assertIn("initial_breakout_pullback",result["matched_strategies"])

    def test_volume_prefilter_not_confirmation(self):
        r,w,a=self.fixture()
        r["primary_strategy"]="volume_initial_catch"
        w[-2][4]=3_000_000
        r["metrics"].update(previous_volume=3_000_000,volume_ratio_prev=.8)
        self.assertTrue(screen_match(r["metrics"],r["primary_strategy"])["matched"])
        chart=chart_score_v5(r,w,a)
        self.assertFalse(chart["entry_confirmation"]["volume_expansion_confirmed"])
        ev=score_v5(r,plan_v3(r,a,w),w,a,15)
        self.assertLess(ev["score"],70)
        self.assertEqual(ev["entry_decision"],"skip")
        self.assertNotIn("volume",chart["pattern_breakdown"])

    def test_breakout_not_retest_and_no_buy(self):
        r,w,a=self.fixture()
        r["primary_strategy"]="initial_breakout_pullback"
        chart=chart_score_v5(r,w,a)
        self.assertFalse(chart["entry_confirmation"]["confirmed_breakout_and_retest"])
        ev=score_v5(r,plan_v3(r,a,w),w,a,15)
        self.assertNotEqual(ev["entry_decision"],"eligible")

    def test_no_screen_match_or_missing_history_never_ranked(self):
        r,w,a=self.fixture()
        r["metrics"]["avg_turnover_5d"]=1
        result=evaluate_v5_strategies(r,a,w,15)
        self.assertFalse(result["matched_strategies"])
        self.assertIsNone(result["evaluation"]["score"])
        self.assertEqual(result["evaluation"]["entry_decision"],"skip")
        r,w,a=self.fixture()
        result=evaluate_v5_strategies(r,a,w[:-1],15)
        self.assertIsNone(result["evaluation"]["score"])
        self.assertIn("chart",result["evaluation"]["missing_components"])

    def test_missing_and_nonfinite_screen_input_fails_closed(self):
        r,w,a=self.fixture()
        r["metrics"]["avg_turnover_5d"]=float("inf")
        self.assertIn("avg_turnover_5d",screen_match(r["metrics"],"25MA_pullback")["missing_fields"])
        self.assertFalse(screen_match(r["metrics"],"25MA_pullback")["matched"])


class V6VolumeCredit(unittest.TestCase):
    @staticmethod
    def fixture():
        r,w,a=V5Aligned.fixture()
        m=r["metrics"]
        m["volume_20d_ago"]=m["volume"]/m["volume_ratio_20d"]
        m["avg_turnover_5d"]=sum(b[3]*b[4] for b in w[-5:])/5
        return r,w,a

    @staticmethod
    def credit_fixture():
        from datetime import datetime
        dates=["2026-12-11","2026-12-14","2026-12-15","2026-12-16","2026-12-17",
               "2026-12-18","2026-12-21","2026-12-22","2026-12-23","2026-12-24"]
        now=datetime.fromisoformat("2026-12-24T07:00:00+09:00")
        credit=dict(schema_version=1,authorized_private_use=True,source_kind="user_provided_authorized",
                    rows=[dict(code="1234",frequency="weekly",current_date="2026-12-18",
                               previous_date="2026-12-11",published_at="2026-12-22T16:30:00+09:00",
                               previous_published_at="2026-12-15T16:30:00+09:00",
                               buy_current=100,sell_current=200,buy_previous=200,sell_previous=200)])
        return credit,dates,now

    def test_screen_aligned_weights_and_missing_credit(self):
        r,w,a=self.fixture()
        old=evaluate_v5_strategies(r,a,w,15)
        new=evaluate_v6_strategies(r,a,w,old)
        self.assertEqual(new["matched_strategies"],old["matched_strategies"])
        self.assertEqual(len(new["alternatives"]),4)
        self.assertEqual(sum(V6_WEIGHTS.values()),100)
        for alt in new["alternatives"]:
            ev=alt["evaluation"];c=ev["chart_breakdown"]
            self.assertIsNotNone(c,alt["strategy"])
            self.assertEqual(sum(c["weights"].values()),30)
            self.assertEqual(c["volume_breakdown"]["screen_volume_ratio"],V6_VOLUME_THRESHOLDS[alt["strategy"]]["max_points"])
            self.assertLessEqual(c["score"],30)
            self.assertNotIn("volume_supply",ev["components"])
            self.assertEqual(ev["max_score"],95)
            self.assertIsNone(ev["score"])
            self.assertIsNone(ev["rank"])
            self.assertEqual(ev["missing_components"],["credit"])
            self.assertNotEqual(ev["entry_decision"],"eligible")

    def test_binary_decision_and_explicit_blockers(self):
        r,w,a=self.fixture()
        old=evaluate_v5_strategies(r,a,w,15)
        new=evaluate_v6_strategies(r,a,w,old)
        for x in new["alternatives"]:
            e=x["evaluation"]
            self.assertEqual(e["entry_decision"],"skip")
            self.assertEqual(e["decision_policy"],"binary_entry_v1")
            self.assertIn("missing:credit",e["entry_blockers"])
            self.assertIsNone(e["rank"])
            self.assertIs(type(e["research_reference"]),bool)
        c,d,n=self.credit_fixture(); credit,status=authorized_credit_scores(c,"2026-12-23",d,n)
        other=evaluate_v6_strategies(r,a,w,old,credit["1234"])
        for x in other["alternatives"]:
            e=x["evaluation"]
            self.assertIn(e["entry_decision"],("eligible","skip"))
            self.assertEqual(bool(e["entry_blockers"]),e["entry_decision"]=="skip")

    def test_no_reuse_of_old_volume_and_valid_credit(self):
        r,w,a=self.fixture()
        c,d,n=self.credit_fixture()
        credit,status=authorized_credit_scores(c,"2026-12-23",d,n)
        old=evaluate_v5_strategies(r,a,w,15)
        out=evaluate_v6_strategies(r,a,w,old,credit["1234"])
        self.assertEqual(out["evaluation"]["max_score"],100)
        self.assertIsNotNone(out["evaluation"]["rank"])
        for x in old["alternatives"]:
            x["evaluation"]["components"]["volume_supply"]=0
        self.assertEqual(out,evaluate_v6_strategies(r,a,w,old,credit["1234"]))

    def test_credit_validation_and_no_raw_balances(self):
        credit,dates,now=self.credit_fixture()
        out,status=authorized_credit_scores(credit,"2026-12-23",dates,now)
        self.assertEqual(status,"authorized_input_validated")
        self.assertEqual(out["1234"]["score"],5)
        self.assertFalse(set(credit["rows"][0])&set(out["1234"])-{"frequency","current_date","previous_date"})
        for field,value in (("published_at","2026-12-25T16:30:00+09:00"),
                            ("buy_current",-1),("frequency","daily"),
                            ("current_date","2026-12-11")):
            bad=copy.deepcopy(credit);bad["rows"][0][field]=value
            out,_=authorized_credit_scores(bad,"2026-12-23",dates,now)
            self.assertIsNone(out["1234"]["score"],field)
        bad=copy.deepcopy(credit);bad["authorized_private_use"]=False
        self.assertEqual(authorized_credit_scores(bad,"2026-12-23",dates,now)[0],{})
        bad=copy.deepcopy(credit);bad["rows"]*=2
        self.assertEqual(authorized_credit_scores(bad,"2026-12-23",dates,now)[0],{})

    def test_volume_initial_gate_and_bad_evidence(self):
        r,w,a=self.fixture()
        r["primary_strategy"]="volume_initial_catch"
        w[-2][4]=3_000_000
        r["metrics"].update(previous_volume=3_000_000,volume_ratio_prev=.8,
                            avg_turnover_5d=sum(b[3]*b[4] for b in w[-5:])/5)
        self.assertTrue(screen_match(r["metrics"],r["primary_strategy"])["matched"])
        c=chart_score_v6(r,w,a)
        self.assertEqual(c["volume_breakdown"]["screen_volume_ratio"],0)
        self.assertFalse(c["entry_confirmed"])
        r["metrics"]["avg_turnover_5d"]*=2
        self.assertIsNone(chart_score_v6(r,w,a))
        r,w,a=self.fixture();r["primary_strategy"]="25MA_pullback"
        r["metrics"]["volume_20d_ago"]*=2
        self.assertIsNone(chart_score_v6(r,w,a))

class PriceFeasibility(unittest.TestCase):
    def test_impossible_fixed_levels(self):
        d=optimizer_module.fixed_price_feasibility(100, 118, 10)
        self.assertEqual(d["status"], "fixed_levels_incompatible")
        self.assertEqual(d["span_shortfall"], .75)
        self.assertGreater(d["continuous_lower"], d["continuous_upper"])
        self.assertEqual(d["tick_ranges"], [])

    def test_exact_boundary_and_tick(self):
        d=optimizer_module.fixed_price_feasibility(100, 115, 8)
        self.assertEqual(d["continuous_lower"], 106)
        self.assertEqual(d["continuous_upper"], 106)
        self.assertEqual(d["tick_ranges"], [{"lower":106, "upper":106, "step":1}])
        self.assertTrue(d["continuous_exists"])
        d=optimizer_module.fixed_price_feasibility(100, 118.75, 10)
        self.assertEqual(d["status"], "no_supported_tick")
        self.assertTrue(d["continuous_exists"])

    def test_grid_crossing(self):
        d=optimizer_module.fixed_price_feasibility(2980, 3100, 20)
        self.assertEqual(d["tick_ranges"], [
            {"lower":2995,"upper":3000,"step":1},
            {"lower":3005,"upper":3010,"step":5}])
        self.assertEqual(optimizer_module.fixed_price_feasibility(4970,5100,40)["tick_ranges"], [
            {"lower":5000,"upper":5000,"step":5},
            {"lower":5010,"upper":5020,"step":10}])

    def test_no_grid_above_max(self):
        self.assertEqual(optimizer_module._grid_interval(30001, 40000), [])

    def test_strategy_and_stop_anchor_bounds(self):
        d=optimizer_module.fixed_price_feasibility(100, 140, 10, 110, 112)
        self.assertEqual(d["entry_limited_tick_ranges"], [{"lower":110,"upper":112,"step":1}])
        self.assertFalse(d["anchor_validated"])
        self.assertFalse(d["resistance_remapped"])
        self.assertEqual(optimizer_module.fixed_price_feasibility(100,140,10,116,120)["status"],
                         "outside_entry_bounds")
        self.assertEqual(optimizer_module.fixed_price_feasibility(100,140,10,112,110)["status"],
                         "outside_entry_bounds")

    def test_invalid_inputs_unavailable(self):
        for args in [(None,140,10),(100,90,10),(100,140,0),(100,140,float("nan")),
                     (100,140,True),(100,40000,10),(100,140,10,109,None)]:
            d=optimizer_module.fixed_price_feasibility(*args)
            self.assertEqual(d["status"],"unavailable")
            self.assertNotIn("tick_ranges",d)

    def test_integration_and_diagnostic_only(self):
        r,w,a=V3Optimizer.fixture()
        initial=copy.deepcopy(r)
        p=optimizer_module.plan_v3(r,a,w)
        d=p.pop("price_feasibility")
        self.assertEqual(r,initial)
        self.assertFalse(d["official_publication_allowed"])
        self.assertEqual(d["price_candidate_count"],p["candidate_count"])
        self.assertEqual(d["price_eligible_count"],p["eligible_count"])
        self.assertLessEqual(d["pairs_with_continuous_room"],d["anchored_pairs_examined"])
        self.assertGreaterEqual(d["stages"]["stop_variants_within_max_atr"],p["candidate_count"])
        self.assertEqual(d["selected_pair"]["stop"],p["stop"])
        with patch.object(optimizer_module,"_price_search_diagnostic",side_effect=ValueError("test failure")):
            q=optimizer_module.plan_v3(r,a,w)
        self.assertEqual(q.pop("price_feasibility")["status"],"unavailable")
        self.assertEqual(q,p)

    def test_missing_window_not_a_price_failure(self):
        r,w,a=V3Optimizer.fixture()
        p=optimizer_module.plan_v3(r,a,w[:-1])
        d=p["price_feasibility"]
        self.assertEqual(d["status"],"not_evaluated")
        self.assertEqual(d["reason"],p["reason"])
        self.assertNotIn("selected_pair",d)

    def test_stage_reasons_and_pairs_scope(self):
        plan=dict(candidate_count=0,eligible_count=0,atr14=10,
                  reason="no_anchored_price_combination")
        keys=("entries_in_bounds","entries_with_target1","entries_with_target2",
              "anchored_stop_variants","stop_variants_within_max_atr")
        reasons=("no_entry_anchor_in_bounds","no_first_target_above_entry",
                 "no_observed_second_target","no_anchored_stop","all_anchored_stops_too_far")
        for i,reason in enumerate(reasons):
            stages={k:int(j<i) for j,k in enumerate(keys)}
            d=optimizer_module._price_search_diagnostic(plan,stages,set(),dict(floor=100,ceiling=120))
            self.assertEqual(d["reason"],reason)
            self.assertNotIn("selected_pair",d)


class RoleReversalResearch(unittest.TestCase):
    @staticmethod
    def fixture():
        w=[[1989,1993,1985,1990,1000] for _ in range(20)]
        w[3]=[1990,2040,1988,1991,1000]
        w[7]=[1990,2000,1988,1993,1000]
        w[9]=[1990,1994,1986,1989,1000]
        w[11]=[1990,1993,1985,1991,1000]
        w[12:]=[[1990,2005,1989,2004,1000],[2004,2007,2003,2006,1000],
                [2006,2008,2000,2006,1000],[2006,2010,2005,2009,1000],
                [2009,2013,2008,2012,1000],[2012,2014,2011,2013,1000],
                [2013,2016,2012,2015,1000],[2014,2014,2012,2013,1000]]
        a=sum(max(b[1],p[3])-min(b[2],p[3]) for p,b in zip(w[-15:],w[-14:]))/14
        r=sample();m=r["metrics"];m.pop("daily_volume_profile")
        m.update(close=w[-1][3],low=w[-1][2],previous_low=w[-2][2],
                 low20=min(b[2] for b in w),high20=max(b[1] for b in w),
                 high52=2070,ma25=2002,ma5=2010)
        return r,w,a

    @staticmethod
    def evidence(w,a,kind="confirmed_daily_pivot_high"):
        return resistance_retest_evidence(w,a,[dict(level=2000,kind=kind,strength="strong")])[0]

    def test_confirmed_retest_adds_anchored_candidate_not_fake_target(self):
        r,w,a=self.fixture()
        saved=copy.deepcopy(r)
        base=plan_v3(r,a,w)
        trial=plan_role_reversal_trial(r,a,w)
        self.assertEqual(base["order"],"skip")
        self.assertEqual(trial["order"],"paper")
        self.assertEqual((trial["buy"],trial["stop"],trial["target1"]),(2000,1990,2039))
        self.assertEqual(trial["entry_kind"],"confirmed_role_reversal_support")
        e=trial["confirmed_role_reversal"]
        self.assertEqual(e["formation_indices"],[7])
        self.assertEqual(e["breakout_indices"],[12,13])
        self.assertEqual(e["retest_index"],14)
        self.assertEqual(e["followthrough_index"],15)
        self.assertGreaterEqual(trial["buy"],e["level"])
        self.assertLess(trial["stop"],e["stop_anchor"])
        self.assertEqual(trial["role_reversal"]["added_eligible_candidates"],1)
        self.assertTrue(MIN_ATR<=trial["atr_ratio"]<=MAX_ATR)
        self.assertGreaterEqual(trial["rr1"],MIN_RR)
        self.assertTrue(all(not x["blocking"] or x["level"]<=trial["buy"]
                            or below(x["level"])>=trial["target1"] for x in trial["resistance_evidence"]))
        self.assertFalse(trial["official_publication_allowed"])
        self.assertEqual(r,saved)
        self.assertEqual(plan_v3(r,a,w),base)

    def test_no_future_confirmation_or_retest_on_breakout_candle(self):
        r,w,a=self.fixture()
        w[14][2]=2005
        self.assertEqual(self.evidence(w,a)["status"],"no_completed_retest_and_followthrough")
        w[-1][2]=2000
        self.assertEqual(self.evidence(w,a)["status"],"no_completed_retest_and_followthrough")

    def test_failed_retest_not_reclassified(self):
        r,w,a=self.fixture()
        w[16][2]=1997
        self.assertEqual(self.evidence(w,a)["status"],"support_breached_after_breakout")
        w[-1]=[1997,2000,1996,1998,1000]
        self.assertEqual(self.evidence(w,a)["status"],"no_confirmed_breakout")

    def test_no_historical_formation(self):
        r,w,a=self.fixture()
        w[7][1]=1997
        self.assertEqual(self.evidence(w,a)["status"],"resistance_not_verified_before_breakout")

    def test_estimated_volume_band_requires_two_actual_separated_rejections(self):
        r,w,a=self.fixture()
        self.assertEqual(self.evidence(w,a,"estimated_volume_resistance")["status"],
                         "resistance_not_verified_before_breakout")
        w[10]=[1990,2000,1989,1995,1000]
        self.assertEqual(self.evidence(w,a,"estimated_volume_resistance")["status"],"confirmed_support")

    def test_limit_below_reclaimed_support_keeps_resistance(self):
        r,w,a=self.fixture()
        r["metrics"]["ma25"]=1999
        p=plan_role_reversal_trial(r,a,w)
        d=p["role_reversal"]
        self.assertEqual(d["entry_variants_in_bounds"],0)
        self.assertEqual(d["added_candidates"],0)
        self.assertTrue(any(x["level"]==2000 and x["blocking"] for x in p["resistance_evidence"]))
        self.assertIsNone(p.get("confirmed_role_reversal"))

    def test_invalid_window_or_negation_cannot_produce_candidate(self):
        r,w,a=self.fixture()
        for bars in (w[:-1],None):
            p=plan_role_reversal_trial(r,a,bars)
            self.assertEqual(p["order"],"skip")
            self.assertEqual(p["role_reversal"]["status"],"not_evaluated")
        r["final_evaluation"]["safety"]["strategy_negated"]=True
        self.assertEqual(plan_role_reversal_trial(r,a,w)["reason"],"strategy_negated")

    def test_v6_shadow_does_not_change_baseline_or_market(self):
        r,w,a=self.fixture()
        r["metrics"].update(high52_gap_pct=-4,avg_turnover_5d=2e9,
            volume_ratio_20d=1.5,ma5_gap_pct=.2,ma25_gap_pct=.5,
            volume_ratio_prev=1.4,volume=2e6,rsi14=52,ma25_direction="up",
            ma75=1900,previous_close=w[-2][3],high=w[-1][1],
            touched_ma25=True,recovered_ma25=True)
        old=evaluate_v5_strategies(r,a,w,market_score=7.5)
        out=evaluate_v6_strategies(r,a,w,old)
        self.assertTrue(out["alternatives"])
        shadow=out["role_reversal_research"]
        self.assertFalse(shadow["official_publication_allowed"])
        self.assertEqual(len(shadow["alternatives"]),len(out["alternatives"]))
        for i,base in enumerate(out["alternatives"]):
            self.assertEqual(base["plan"],old["alternatives"][i]["plan"])
            self.assertEqual(base["evaluation"]["components"]["market"],5)
            tr=shadow["alternatives"][i]
            self.assertEqual(tr["evaluation"]["components"]["market"],5)
            self.assertFalse(tr["official_publication_allowed"])
            self.assertFalse(tr["evaluation"]["official_publication_allowed"])


class StrategyEntryResearch(unittest.TestCase):
    @staticmethod
    def fixture():
        r,w,a=RoleReversalResearch.fixture()
        m=r["metrics"]
        m.update(ma25=2011,high52_gap_pct=-4,avg_turnover_5d=2e9,
                 volume_ratio_20d=1.5,ma5_gap_pct=.2,ma25_gap_pct=.5,
                 volume_ratio_prev=1.4,volume=2e6,rsi14=52,ma25_direction="up",
                 ma75=1900,previous_close=w[-2][3],high=w[-1][1],
                 touched_ma25=True,recovered_ma25=True)
        return r,w,a

    def test_observed_low_above_basis_within_extension(self):
        r,w,a=self.fixture()
        base=plan_v3(r,a,w);q=plan_strategy_entry_trial(r,a,w)
        e=q["strategy_entry"]["evidence"]
        self.assertTrue(e)
        self.assertTrue(all(x["entry_anchor"]==w[x["bar_index"]][2]
                            and base["basis"]<x["entry_price"]<r["metrics"]["close"]
                            and x["extension_atr"]<=.25 for x in e))
        self.assertGreaterEqual(q["candidate_count"],base["candidate_count"])
        self.assertGreaterEqual(q["eligible_count"],base["eligible_count"])
        self.assertEqual(plan_v3(r,a,w),base)

    def test_wide_and_narrow_are_separate(self):
        r,w,a=self.fixture()
        r["metrics"]["ma25"]=2009
        narrow=plan_strategy_entry_trial(r,a,w)["strategy_entry"]
        wide=plan_strategy_entry_wide_trial(r,a,w)["strategy_entry_wide"]
        self.assertEqual(narrow["evidence"],[])
        self.assertTrue(wide["evidence"])
        self.assertTrue(all(x["extension_atr"]<=.60 for x in wide["evidence"]))

    def test_no_matching_screen_or_missing_bars(self):
        r,w,a=self.fixture();r["metrics"]["avg_turnover_5d"]=1
        self.assertEqual(plan_strategy_entry_trial(r,a,w)["strategy_entry"]["evidence"],[])
        q=plan_strategy_entry_trial(r,a,w[:-1])
        self.assertEqual(q["strategy_entry"]["status"],"not_evaluated")
        self.assertEqual(q["order"],"skip")

    def test_shadow_independent_and_no_production(self):
        r,w,a=self.fixture()
        v5=evaluate_v5_strategies(r,a,w,market_score=7.5)
        result=evaluate_v6_strategies(r,a,w,v5)
        self.assertEqual(result["plan"],next(z["plan"] for z in result["alternatives"] if z["strategy"]==result["strategy"]))
        for key in ("strategy_entry_research","strategy_entry_wide_research","role_reversal_research"):
            q=result[key]
            self.assertFalse(q["official_publication_allowed"])
            self.assertEqual(len(q["alternatives"]),len(result["alternatives"]))
            for z in q["alternatives"]:
                self.assertFalse(z["official_publication_allowed"])
                self.assertEqual(z["evaluation"]["components"]["market"],5)


if __name__=="__main__":
    unittest.main()
