import unittest,copy,json,tempfile
from pathlib import Path
from datetime import datetime
from gate_research import *

DATES=['2026-12-24','2026-12-25','2026-12-28','2026-12-29','2026-12-30','2027-01-04','2027-01-05']
BASE='2026-12-24'; DAY='2026-12-25'; GENERATED=DAY+'T07:17:00+09:00'; NOW=DAY+'T07:30:00+09:00'
W=dict(chart=30,sector=25,market=10,credit=5,order_fit=30)
def source():
    p=dict(model='support_resistance_v3',official_publication_allowed=False,order='skip',reason='atr_below_0.75',buy=100,stop=95,target1=110,target2=120,atr14=10,atr_ratio=.5,rr1=2,rr2=4,risk=5,entry_anchor=100,stop_anchor=96,target1_anchor=111,target2_anchor=121)
    ev=dict(model=SOURCE,official_publication_allowed=False,weights=W,screen_contract={'matched':True},components=dict(chart=25,sector=None,market=None,credit=None,order_fit=15),missing_components=['sector','market','credit'],entry_decision='skip',chart_breakdown={'entry_confirmed':False},score=None,rank=None,cap_reasons=['order_not_eligible'])
    a=dict(strategy=STRATEGIES[0],plan=p,evaluation=ev)
    b=copy.deepcopy(a);b['strategy']=STRATEGIES[1]
    row=dict(code='1234',close=102,trend_summary=dict(base_date=BASE,stock_ma25_direction='up',sector_ma25_direction=None),official_publication_allowed=False,**a,alternatives=[a,b])
    return dict(model=SOURCE,evaluation_status='paper_trial',official_publication_allowed=False,source_ref='a'*40,base_date=BASE,generated_at=GENERATED,weights=W,unique_stock_count=1,results=[row])
def frozen(s=None): return freeze(s or source(),DAY,NOW,DATES,'morning',{'kind':'test','id':'run'})
def bars(seq): return {'1234':{BASE:[102,104,100,102,1000],**dict(zip(DATES[1:],seq))}}
class GateTests(unittest.TestCase):
    def test_freeze_selected_and_alternative(self):
        s=frozen();self.assertEqual(len(s['rows']),2);self.assertEqual(sum(r['selected'] for r in s['rows']),1);self.assertFalse(s['official_publication_allowed'])
    def test_unmatched_source_is_counted_without_hypothetical_order(self):
        s=source();r=s['results'][0];r['alternatives']=[];r['plan']={'order':'skip','reason':'no_matching_screen'}
        v=frozen(s);self.assertEqual(v['rows'],[]);self.assertEqual(v['excluded_unmatched'],[{'code':'1234','reason':'no_matching_screen'}])
    def test_late_freeze_rejected(self):
        with self.assertRaises(ValueError): freeze(source(),DAY,DAY+'T09:00:00+09:00',DATES,'morning',{'kind':'test','id':'x'})
    def test_wrong_date_and_ref(self):
        s=source();s['source_ref']='x';self.assertRaises(ValueError,frozen,s)
        with self.assertRaises(ValueError): freeze(source(),DATES[2],NOW,DATES,'morning',{'kind':'test','id':'x'})
    def test_duplicate_alternative(self):
        s=source();s['results'][0]['alternatives'].append(s['results'][0]['alternatives'][0]);self.assertRaises(ValueError,frozen,s)
    def test_price_math_mismatch_is_no_price(self):
        s=source();s['results'][0]['plan']['rr1']=999;self.assertIsNone(frozen(s)['rows'][0]['price'])
    def test_missing_anchor_no_price_not_fabricated(self):
        s=source();s['results'][0]['plan'].pop('entry_anchor');self.assertIsNone(frozen(s)['rows'][0]['price'])
    def test_gate_counterfactual_only(self):
        x=frozen()['rows'][0];self.assertFalse(gate_pass(x['price'],VARIANTS['baseline']));self.assertTrue(gate_pass(x['price'],VARIANTS['atr_050']));self.assertEqual(x['original_decision'],'skip')
    def test_watch_is_a_separate_original_decision_cohort(self):
        f=frozen(); f['rows'][0]['original_decision']='watch'
        d=review(f,bars([[102,111,101,109,1000]]),DATES,1,DAY)
        g=grouped([d],DAY)['groups'][0]['cohorts']
        self.assertEqual(g['all']['target1']['candidates'],1)
        self.assertEqual(g['original_watch']['target1']['candidates'],1)
        self.assertEqual(g['original_skip']['target1']['candidates'],0)
        self.assertEqual(g['original_eligible']['target1']['candidates'],0)
        self.assertEqual(g['original_watch']['target1']['unfilled_diagnostics']['first_day_target_hits'],1)

    def test_unmatured(self): self.assertIsNone(review(frozen(),{},DATES,3,DAY))
    def test_unfilled(self): self.assertEqual(replay(frozen()['rows'][0]['price'],[[102,108,101,105,1000]],'target1')['state'],'unfilled')
    def test_gap_cancel(self): self.assertEqual(replay(frozen()['rows'][0]['price'],[[94,110,90,108,1000]],'target1')['state'],'gap_below_stop')
    def test_stop_then_recovery(self):
        r=review(frozen(),bars([[100,104,94,98,1000],[99,115,98,108,1000],[108,112,103,111,1000]]),DATES,3,DATES[3]); x=r['rows'][0];self.assertEqual(x['outcomes']['target1']['state'],'stop');self.assertTrue(x['stop_followup']['target1']['later_target_hit']);self.assertTrue(x['stop_followup']['target1']['recovered_to_entry'])
    def test_ambiguous_not_win(self):
        r=review(frozen(),bars([[100,111,94,108,1000]]),DATES,1,DAY);x=r['rows'][0];self.assertEqual(x['outcomes']['target1']['state'],'ambiguous');v=stats([(DAY,x)],'target1');self.assertIsNone(v['win_pct']);self.assertEqual(v['ambiguous'],1)
    def test_adjusted_or_missing_base(self):
        b=bars([[100,111,98,109,1000]]);b['1234'][BASE][3]=101;r=review(frozen(),b,DATES,1,DAY);self.assertEqual(r['rows'][0]['outcomes']['target1']['state'],'missing')
    def test_no_unknown_zero(self):
        r=review(frozen(),{},DATES,1,DAY);v=stats([(DAY,r['rows'][0])],'target1');self.assertIsNone(v['opportunity_expectancy_pct']);self.assertIsNone(v['win_pct'])
    def test_preserve_resolved(self):
        old=review(frozen(),bars([[100,104,94,98,1000]]),DATES,1,DAY);new=review(frozen(),bars([[100,112,98,111,1000]]),DATES,1,DAY);m=merge_review(old,new);self.assertEqual(m['rows'][0]['outcomes']['target1']['state'],'stop')
    def test_no_pooling_or_future(self):
        r=review(frozen(),bars([[100,104,94,98,1000]]),DATES,1,DAY);g=grouped([r],DAY)['groups'];self.assertEqual(g[0]['cohorts']['original_skip']['target1']['candidates'],1);self.assertEqual(g[1]['cohorts']['original_skip']['target1']['candidates'],1);self.assertFalse(g[0]['cohorts']['all']['target1']['comparison_ready']);self.assertRaises(ValueError,grouped,[r,r],DAY);self.assertRaises(ValueError,grouped,[r],BASE)
    def test_run_freezes_before_open_then_reviews_without_overwriting(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);out=run(root,source(),dict(sessions=DATES,bars={}),BASE,datetime.fromisoformat(NOW),'morning');self.assertEqual(out['plan_count'],1);self.assertEqual(out['review_count'],0)
            s2=source();s2['base_date']=DAY;s2['generated_at']=DAY+'T16:00:00+09:00';s2['results'][0]['trend_summary']['base_date']=DAY
            out=run(root,s2,dict(sessions=DATES,bars=bars([[100,104,94,98,1000]])),DAY,datetime.fromisoformat(DAY+'T16:01:00+09:00'),'evening')
            self.assertEqual(out['plan_count'],2);self.assertEqual(out['review_count'],1)
            self.assertEqual(out['groups'][0]['cohorts']['original_skip']['target1']['stop_pct'],100)
            saved=read(root/'plans'/f'{DAY}.json');self.assertEqual(saved['strategy_day'],DAY)
class ExcursionTests(unittest.TestCase):
    def setUp(self):
        self.price=frozen()["rows"][0]["price"]

    def metric(self, series, target="target1"):
        return replay(self.price, series, target)["excursion"]

    def test_full_bar_exact(self):
        self.assertEqual(self.metric([[100,108,97,103,1000]]),
            dict(method="daily_ohlc_holding_bounds_v1",
                 mfe_pct_min=8,mfe_pct_max=8,mae_pct_min=-3,mae_pct_max=-3))

    def test_intraday_entry_high_may_precede_fill(self):
        x=self.metric([[105,109,98,102,1000]])
        self.assertEqual((x["mfe_pct_min"],x["mfe_pct_max"],x["mae_pct_min"],x["mae_pct_max"]),(2,9,-2,-2))

    def test_stop_day_high_may_follow_exit(self):
        x=self.metric([[100,107,93,99,1000]])
        self.assertEqual((x["mfe_pct_min"],x["mfe_pct_max"],x["mae_pct_min"],x["mae_pct_max"]),(0,7,-5,-5))

    def test_target_day_low_may_follow_exit(self):
        x=self.metric([[100,114,97,111,1000]])
        self.assertEqual((x["mfe_pct_min"],x["mfe_pct_max"],x["mae_pct_min"],x["mae_pct_max"]),(10,10,-3,0))

    def test_open_gap_exit_ignores_rest_of_bar_and_later_days(self):
        x=self.metric([[100,105,98,103,1000],[90,150,70,120,1000],[120,150,88,120,1000]])
        self.assertEqual((x["mfe_pct_min"],x["mfe_pct_max"],x["mae_pct_min"],x["mae_pct_max"]),(5,5,-10,-10))

    def test_unknown_missing_no_fill_do_not_get_excursions(self):
        for series in ([[100,111,94,108,1000]], [[102,108,101,105,1000]], [[94,110,90,108,1000]], [[100,104,99,102,1000],None]):
            self.assertNotIn("excursion",replay(self.price,series,"target1"))

    def test_legacy_resolved_preserved_and_explicitly_unknown(self):
        d=review(frozen(),bars([[100,108,97,103,1000]]),DATES,1,DAY)
        new=copy.deepcopy(d)
        for row in d["rows"]:
            for e in row["outcomes"].values():
                e.pop("excursion")
        m=merge_review(d,new)
        x=stats([(DAY,m["rows"][0])],"target1")["excursions"]
        self.assertEqual((x["resolved"],x["known"],x["unavailable"]),(1,0,1))
        self.assertIsNone(x["mean_mfe_pct_min"])

    def test_summary_known_bound_exact_counts(self):
        from limit_depth_research import excursion_summary
        a=replay(self.price,[[100,108,97,103,1000]],"target1")
        b=replay(self.price,[[105,109,98,102,1000]],"target1")
        legacy={"state":"mark"}
        amb={"state":"ambiguous"}
        x=excursion_summary([a,b,legacy,amb])
        self.assertEqual((x["resolved"],x["known"],x["exact"],x["bounded"],x["unavailable"]),(3,2,1,1,1))
        self.assertEqual((x["mean_mfe_pct_min"],x["mean_mfe_pct_max"]),(5,8.5))

class PostTargetTests(unittest.TestCase):
    def setUp(self):
        self.price=frozen()["rows"][0]["price"]

    def test_same_day_high_excluded_and_negative_later_path(self):
        event=replay(self.price,[[100,125,98,112,1000],[107,109,96,105,1000]],"target1")
        x=event["post_target"]
        self.assertEqual(event["state"],"target")
        self.assertEqual(x["status"],"observed")
        self.assertEqual(x["later_sessions"],1)
        self.assertEqual(x["later_high_vs_exit_pct"],-.9091)
        self.assertEqual(x["later_low_vs_exit_pct"],-12.7273)
        self.assertEqual(x["horizon_close_vs_exit_pct"],-4.5455)
        self.assertFalse(x["target2_later_hit"])

    def test_later_target2_reached_not_realized_return(self):
        x=replay(self.price,[[100,111,98,108,1000],[111,121,105,117,1000]],"target1")["post_target"]
        self.assertTrue(x["target2_later_hit"])
        self.assertEqual(x["later_high_vs_exit_pct"],10)
        self.assertEqual(x["horizon_close_vs_exit_pct"],6.3636)

    def test_gap_exit_already_beyond_target2_not_later_hit(self):
        e=replay(self.price,[[100,105,97,104,1000],[125,130,123,128,1000],[130,135,120,125,1000]],"target1")
        self.assertEqual(e["exit"],125)
        x=e["post_target"]
        self.assertTrue(x["target2_already_at_exit"])
        self.assertIsNone(x["target2_later_hit"])
        self.assertEqual(x["later_high_vs_exit_pct"],8)

    def test_target2_exit_has_no_target2_followup_indicator(self):
        x=replay(self.price,[[100,123,98,119,1000],[121,125,115,120,1000]],"target2")["post_target"]
        self.assertEqual(x["status"],"observed")
        self.assertIsNone(x["target2_already_at_exit"])
        self.assertIsNone(x["target2_later_hit"])

    def test_no_tail_or_missing_tail_is_not_a_negative_result(self):
        a=replay(self.price,[[100,115,98,112,1000]],"target1")
        b=replay(self.price,[[100,115,98,112,1000],None,[110,130,103,123,1000]],"target1")
        for e,status in ((a,"no_later_session"),(b,"missing_later_bar")):
            self.assertEqual(e["state"],"target")
            self.assertEqual(e["post_target"]["status"],status)
            self.assertIsNone(e["post_target"]["target2_later_hit"])
            self.assertIsNone(e["post_target"]["later_high_vs_exit_pct"])
        x=post_target_summary([a,b])
        self.assertEqual((x["target_exits"],x["observed"],x["no_later_session"],x["missing_later_bar"]),(2,0,1,1))
        self.assertIsNone(x["target2_later_hit_pct"])
        self.assertIsNone(x["mean_later_high_vs_exit_pct"])

    def test_non_target_events_excluded_and_legacy_unavailable(self):
        events=[replay(self.price,[[100,115,98,112,1000],[112,125,107,121,1000]],"target1"),
                {"state":"target"},{"state":"stop"},{"state":"ambiguous"},{"state":"unfilled"}]
        x=post_target_summary(events)
        self.assertEqual((x["target_exits"],x["observed"],x["unavailable"],x["target2_later_known"],x["target2_later_hits"]),(2,1,1,1,1))
        self.assertEqual(x["target2_later_hit_pct"],100)

    def test_preserve_legacy_and_incomplete_followup(self):
        history=bars([[100,115,98,112,1000],[112,125,107,121,1000],[120,124,119,121,1000]])
        old=review(frozen(),history,DATES,3,DATES[3]);new=copy.deepcopy(old)
        for r in old["rows"]:
            for e in r["outcomes"].values():e.pop("post_target",None)
        m=merge_review(old,new)
        x=stats([(DAY,m["rows"][0])],"target1")["post_target"]
        self.assertEqual((x["target_exits"],x["observed"],x["unavailable"]),(1,0,1))

    def test_group_and_paired_report_include_followup(self):
        d=review(frozen(),bars([[100,115,98,112,1000],[112,125,107,121,1000],[120,124,119,121,1000]]),DATES,3,DATES[3])
        g=next(x for x in grouped([d],DATES[3])["groups"] if x["horizon"]==3 and x["scope"]=="selected_stock")
        self.assertEqual(g["cohorts"]["all"]["target1"]["post_target"]["target2_later_hits"],1)
        self.assertIn("post_target",g["limit_depth"]["all_research_pairs"]["shallower_010"]["target1"]["baseline"])
        self.assertIn("post_target",g["entry_adjustment"]["strategy_entry"]["price_gate"]["target1"]["baseline"])

class UnfilledOpportunityTests(unittest.TestCase):
    def setUp(self):
        self.price=frozen()["rows"][0]["price"]

    def test_open_beyond_target_and_gap(self):
        e=replay(self.price,[[112,115,111,114,1000]],"target1")
        self.assertEqual(e["state"],"unfilled")
        x=e["unfilled_observation"]
        self.assertTrue(x["first_day_target_hit"])
        self.assertTrue(x["opened_at_or_above_target"])
        self.assertEqual((x["first_day_gap_pct"],x["first_day_gap_atr"]),(11,1.1))
        self.assertTrue(x["horizon_target_hit"])
        self.assertNotIn("return_pct",e)

    def test_later_touch_is_not_a_same_day_miss_or_delayed_entry(self):
        e=replay(self.price,[[102,109,101,105,1000],[100,111,98,108,1000]],"target1")
        x=e["unfilled_observation"]
        self.assertFalse(x["first_day_target_hit"])
        self.assertTrue(x["horizon_target_hit"])
        self.assertEqual(e["state"],"unfilled")

    def test_incomplete_path_and_legacy_excluded_from_denominators(self):
        e=replay(self.price,[[102,111,101,109,1000],None],"target1")
        self.assertFalse(e["unfilled_observation"]["horizon_complete"])
        self.assertIsNone(e["unfilled_observation"]["horizon_target_hit"])
        from limit_depth_research import unfilled_summary
        x=unfilled_summary([e,{"state":"unfilled"},{"state":"gap_below_stop"},
                            {"state":"mark"},{"state":"ambiguous"},{"state":"missing"}])
        self.assertEqual((x["unfilled"],x["known"],x["unavailable"],x["horizon_known"],x["horizon_missing"]),(2,1,1,0,1))
        self.assertEqual((x["first_day_target_hits"],x["first_day_intraday_target_hits"],x["first_day_target_hit_pct"]),(1,1,100))
        self.assertEqual((x["first_day_known_opportunities"],x["first_day_missed_target_opportunity_pct"]),(4,25))
        self.assertEqual(x["horizon_known_opportunities"],3)
        self.assertIsNone(x["horizon_target_hit_pct"])

    def test_legacy_unfilled_review_is_not_rewritten(self):
        old=review(frozen(),bars([[102,111,101,109,1000]]),DATES,1,DAY)
        new=copy.deepcopy(old)
        for r in old["rows"]:
            for e in r["outcomes"].values():e.pop("unfilled_observation")
        m=merge_review(old,new)
        x=stats([(DAY,m["rows"][0])],"target1")["unfilled_diagnostics"]
        self.assertEqual((x["unfilled"],x["known"],x["unavailable"]),(1,0,1))
        self.assertIsNone(x["first_day_target_hit_pct"])
        self.assertIsNone(x["first_day_missed_target_opportunity_pct"])

    def test_targets_independent_and_grouped(self):
        d=review(frozen(),bars([[112,115,111,114,1000]]),DATES,1,DAY)
        g=grouped([d],DAY)["groups"][0]["cohorts"]["all"]
        self.assertEqual(g["target1"]["unfilled_diagnostics"]["first_day_target_hits"],1)
        self.assertEqual(g["target2"]["unfilled_diagnostics"]["first_day_target_hits"],0)
        self.assertEqual(g["target1"]["filled"],0)
        self.assertEqual(g["target1"]["opportunity_expectancy_pct"],0)
        self.assertIsNone(g["target1"]["win_pct"])

class EntryAdjustmentTests(unittest.TestCase):
    def source_with_shadow(self):
        s=source();r=s["results"][0];a=r["alternatives"][0]
        p=copy.deepcopy(a["plan"]);e=copy.deepcopy(a["evaluation"])
        p.update(stop=92,target1=115,target2=120,risk=8,atr_ratio=.8,rr1=1.875,rr2=2.5,
                 order="paper",reason="",stop_anchor=93,target1_anchor=116,
                 strategy_entry={"status":"evaluated"})
        e["components"]["order_fit"]=25
        v=dict(strategy=a["strategy"],model="strategy_observed_entry_v1",official_publication_allowed=False,
               baseline_decision="skip",baseline_price_eligible=False,trial_decision="skip",
               price_eligible=True,plan=p,evaluation=e)
        r["strategy_entry_research"]=dict(model="strategy_observed_entry_v1",
                                            official_publication_allowed=False,alternatives=[v])
        return s

    def test_prospective_shadow_observed_and_no_order_not_missing(self):
        f=frozen(self.source_with_shadow());r=f["rows"][0]
        self.assertEqual(r["shadow_variants"]["strategy_entry"]["status"],"observed")
        self.assertEqual(r["price"]["order"],"skip")
        d=review(f,bars([[102,108,99,105,1000]]),DATES,1,DAY)
        row=d["rows"][0]
        x=shadow_comparison([(DAY,row)],"strategy_entry","target1","price_gate")
        self.assertEqual(x["paired"],1)
        self.assertEqual(x["baseline"]["no_order"],1)
        self.assertEqual(x["baseline"]["opportunity_pct"],0)
        self.assertEqual(x["alternative"]["opportunity_pct"],5)
        self.assertEqual(x["net_opportunity_delta_pct"],4.9)
        self.assertFalse(x["comparison_ready"])
        self.assertFalse(x["auto_apply"])
        self.assertEqual(shadow_comparison([(DAY,row)],"strategy_entry","target1","entry_decision")["paired"],0)

    def test_old_frozen_not_backfilled_and_invalid_shadow_fails_closed(self):
        d=review(frozen(),bars([[102,108,99,105,1000]]),DATES,1,DAY)
        self.assertNotIn("shadow_outcomes",d["rows"][0])
        s=self.source_with_shadow()
        s["results"][0]["strategy_entry_research"]["alternatives"][0]["evaluation"]["components"]["market"]=5
        self.assertEqual(frozen(s)["rows"][0]["shadow_variants"]["strategy_entry"]["status"],"unavailable")

    def test_missing_ambiguous_and_immutable(self):
        f=frozen(self.source_with_shadow())
        missing=review(f,{},DATES,1,DAY)
        self.assertEqual(shadow_comparison([(DAY,missing["rows"][0])],"strategy_entry","target1","price_gate")["missing_pairs"],1)
        d=review(f,bars([[102,116,91,105,1000]]),DATES,1,DAY)
        self.assertEqual(shadow_comparison([(DAY,d["rows"][0])],"strategy_entry","target1","price_gate")["ambiguous_pairs"],1)
        later=review(f,bars([[102,108,99,105,1000]]),DATES,1,DAY)
        merged=merge_review(d,later)
        self.assertEqual(merged["rows"][0]["shadow_outcomes"]["strategy_entry"]["target1"]["state"],"ambiguous")

    def test_thresholds_and_no_auto_application(self):
        def pair(day,i):
            a=dict(state="mark",return_pct=.3)
            b=dict(state="mark",return_pct=.6)
            return (day,dict(price={"order":"paper","buy":100},
                original_decision="eligible",outcomes={"target1":a},
                shadow_variants={"strategy_entry":{"status":"observed","price":{"order":"paper","buy":101},"decision":"eligible"}},
                shadow_outcomes={"strategy_entry":{"target1":b}}))
        rows=[pair(str(i//6),i) for i in range(30)]
        x=shadow_comparison(rows,"strategy_entry","target1","price_gate")
        self.assertTrue(x["comparison_ready"])
        self.assertEqual(x["review_status"],"candidate_for_forward_validation")
        self.assertFalse(x["auto_apply"])
        self.assertFalse(shadow_comparison(rows[:-1],"strategy_entry","target1","price_gate")["comparison_ready"])


if __name__=='__main__': unittest.main()


class MarketRegimeGateTests(unittest.TestCase):
    def source_regime(self):
        from test_market_internal import ranking_fixture
        from market_internal import evidence_from_ranking,combined_evidence_from_ranking
        r=ranking_fixture();r.update(base_date=BASE,generated_at=BASE+'T18:30:00+09:00')
        for row in r['results']:
            row['base_date']=BASE;row['metrics']['base_date']=BASE
            row['market_evaluation']['market_internal']['base_date']=BASE
        src=source();i=evidence_from_ranking(r,BASE,GENERATED)
        src.update(source_ranking_status='provisional',market_internal_evidence=i,
                   combined_market_evidence=combined_evidence_from_ranking(r,BASE,GENERATED,i))
        return src
    def test_freeze_and_group_stratifies_verified_internal_only(self):
        f=frozen(self.source_regime())
        self.assertEqual(f['market_regimes']['domestic9']['regime'],'neutral')
        self.assertEqual(f['market_regimes']['combined15']['regime'],'unknown')
        d=review(f,bars([[102,111,101,109,1000]]),DATES,1,DAY)
        g=grouped([d],DAY)['groups'][0]['market_regime_research']['basis']
        self.assertEqual((g['domestic9']['known_candidates'],g['combined15']['unknown_candidates']),(1,1))
        self.assertEqual(g['domestic9']['strata'][0]['regime'],'neutral')
        self.assertIsNone(g['domestic9']['strata'][0]['best_depth_for_forward_validation'])
    def test_legacy_missing_does_not_backfill_or_become_neutral(self):
        f=frozen(); f.pop('market_regimes')
        d=review(f,bars([[102,111,101,109,1000]]),DATES,1,DAY)
        g=grouped([d],DAY)['groups'][0]['market_regime_research']['basis']
        self.assertEqual(g['domestic9']['known_candidates'],0)
        self.assertEqual(g['domestic9']['strata'][0]['review_status'],'unknown_regime')
    def test_future_regime_rejected(self):
        f=frozen(self.source_regime())
        d=review(f,bars([[102,111,101,109,1000]]),DATES,1,DAY)
        d['market_regimes']['domestic9']['source_ranking_generated_at']=DAY+'T16:00:00+09:00'
        with self.assertRaises(ValueError):grouped([d],DAY)
    def test_primary_gate_and_sample(self):
        def arm(net,stop=20):
            return dict(fills=20,fill_pct=66.67,win_pct=60,stop_pct=stop,opportunity_after_hypothetical_010pct_cost=net)
        p=dict(paired=30,paired_sessions=5,candidate_pairs=30,missing_pairs=0,ambiguous_pairs=0,
               baseline=arm(.1),alternative=arm(.2))
        fn=lambda p,h=3,t='target1',scope='both_price_gate_pass',reg='strong':compact_regime_pair(p,h,t,scope,reg)
        self.assertEqual(fn(p)['review_status'],'candidate_for_forward_validation')
        self.assertEqual(fn(p,h=1)['review_status'],'descriptive_only')
        self.assertEqual(fn(p,reg='unknown')['review_status'],'unknown_regime')
        self.assertEqual(fn(dict(p,paired_sessions=4))['review_status'],'insufficient_evidence')
        self.assertEqual(fn(dict(p,alternative=arm(.2,30)))['review_status'],'retain_baseline')
        self.assertFalse(fn(p)['auto_apply'])

class BinaryEntryFreezeTests(unittest.TestCase):
    def test_new_binary_source_never_accepts_watch(self):
        s=source();s['decision_policy']='binary_entry_v1'
        for a in s['results'][0]['alternatives']:
            a['evaluation'].update(decision_policy='binary_entry_v1',entry_blockers=['missing:market'],research_reference=True)
        f=frozen(s);self.assertEqual(f['rows'][0]['original_decision'],'skip')
        self.assertTrue(f['rows'][0]['research_reference'])
        d=review(f,bars([[102,111,101,109,1000]]),DATES,1,DAY)
        g=grouped([d],DAY)['groups'][0]['cohorts']
        self.assertEqual(g['original_skip']['target1']['candidates'],1)
        self.assertEqual(g['original_watch']['target1']['candidates'],0)
        self.assertEqual(g['data_blocked_reference']['target1']['candidates'],1)
        s['results'][0]['alternatives'][0]['evaluation']['entry_decision']='watch'
        with self.assertRaises(ValueError):frozen(s)
