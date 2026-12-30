import copy,unittest
from gate_research import *
from test_gate_research import frozen,source,bars,DATES,DAY,BASE
from limit_depth_research import variants,paired

class DepthTests(unittest.TestCase):
    def test_frozen_prices_only(self):
        f=frozen(); r=f['rows'][0]
        self.assertEqual(r['limit_variants']['shallower_010']['buy'],101)
        self.assertEqual(r['limit_variants']['deeper_010']['buy'],99)
        self.assertEqual(r['limit_variants']['deeper_020']['buy'],98)
        self.assertTrue(all(v['stop']==95 and v['target1']==110 for v in r['limit_variants'].values()))
        self.assertFalse(r['limit_variants']['shallower_010']['price_gate_pass'])
        self.assertEqual(r['original_decision'],'skip')
    def test_old_frozen_plan_not_backfilled(self):
        f=frozen(); f.pop('limit_depth_model')
        for r in f['rows']: r.pop('limit_variants')
        doc=review(f,bars([[102,108,99,105,1000]]),DATES,1,DAY)
        self.assertEqual(doc['rows'][0]['limit_outcomes'],{})
        self.assertEqual(paired([(DAY,doc['rows'][0])],'target1','shallower_010')['candidate_pairs'],0)
    def test_equal_opportunity_and_net(self):
        d=review(frozen(),bars([[102,108,100,105,1000]]),DATES,1,DAY)
        r=d['rows'][0]; x=paired([(DAY,r)],'target1','deeper_010')
        self.assertEqual(x['paired'],1); self.assertEqual(x['baseline']['fill_pct'],100)
        self.assertEqual(x['alternative']['fill_pct'],0)
        self.assertEqual(x['baseline']['opportunity_pct'],5)
        self.assertEqual(x['alternative']['opportunity_pct'],0)
        self.assertEqual(x['baseline']['opportunity_after_hypothetical_010pct_cost'],4.9)
        self.assertFalse(x['comparison_ready'])
        self.assertEqual(paired([(DAY,r)],'target1','deeper_010',True)['candidate_pairs'],0)
    def test_unknown_excludes_both(self):
        d=review(frozen(),bars([[102,112,99,105,1000]]),DATES,1,DAY)
        x=paired([(DAY,d['rows'][0])],'target1','shallower_010')
        self.assertEqual(x['ambiguous_pairs'],1); self.assertEqual(x['paired'],0)
        self.assertIsNone(x['baseline']['opportunity_pct'])
    def test_no_cross_close_or_stop(self):
        p=frozen()['rows'][0]['price']
        self.assertNotIn('shallower_010',variants(p,101))
        self.assertEqual(variants({**p,'stop':99},101),{})
    def test_frozen_shallower_recovery_is_paired_not_market_high(self):
        d=review(frozen(),bars([[102,111,101,111,1000]]),DATES,1,DAY)
        r=d['rows'][0]; x=paired([(DAY,r)],'target1','shallower_010')
        self.assertEqual(x['baseline']['unfilled_diagnostics']['first_day_target_hits'],1)
        self.assertEqual(x['alternative']['fills'],1)
        m=x['unfilled_recovery']
        self.assertEqual((m['baseline_unfilled'],m['alternative_fills'],m['alternative_targets'],
                          m['alternative_stops'],m['alternative_net_positive']),(1,1,1,0,1))
        self.assertAlmostEqual(m['mean_alternative_net_opportunity_pct'],8.8109,places=4)
        self.assertFalse(x['comparison_ready'])
        self.assertEqual(paired([(DAY,r)],'target1','shallower_010',True)['unfilled_recovery']['baseline_unfilled'],0)

    def test_recovery_can_stop_and_is_not_profit(self):
        d=review(frozen(),bars([[102,109,101,105,1000],[96,99,94,96,1000],[98,101,96,100,1000]]),DATES,3,DATES[3])
        r=d['rows'][0]; x=paired([(DAY,r)],'target1','shallower_010')
        m=x['unfilled_recovery']
        self.assertEqual((m['baseline_unfilled'],m['alternative_fills'],m['alternative_stops'],
                          m['alternative_net_positive'],m['alternative_net_nonpositive']),(1,1,1,0,1))
        self.assertEqual(x['alternative']['stop_pct'],100)
        self.assertLess(m['mean_alternative_net_opportunity_pct'],0)

    def test_review_immutable(self):
        f=frozen(); old=review(f,bars([[102,108,100,105,1000]]),DATES,1,DAY)
        new=review(f,bars([[102,108,95,105,1000]]),DATES,1,DAY)
        merged=merge_review(old,new)
        self.assertEqual(merged['rows'][0]['limit_outcomes']['deeper_010']['target1']['state'],'unfilled')

if __name__=='__main__':unittest.main()
