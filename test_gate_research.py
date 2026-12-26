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
class ReviewOnlyTests(unittest.TestCase):
    def test_review_only_no_new_plan_or_rank(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); f=frozen(); path=root/'plans'/f'{DAY}.json'; write(path,f)
            out=collect_reviews(root,dict(base_date=DAY,sessions=DATES,bars=bars([[100,104,94,98,1000]])),DAY,aware(DAY+'T16:00:00+09:00'))
            self.assertEqual(out['research_run_mode'],'review_only')
            self.assertEqual(out['plan_count'],1)
            self.assertEqual(read(path),f)
            self.assertEqual(out['groups'][0]['cohorts']['all']['target1']['stop_pct'],100)
    def test_missing_is_not_zero_and_known_result_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); write(root/'plans'/f'{DAY}.json',frozen())
            inputs=dict(base_date=DAY,sessions=DATES,bars={})
            out=collect_reviews(root,inputs,DAY,aware(DAY+'T16:00:00+09:00'))
            k=out['groups'][0]['cohorts']['all']['target1']
            self.assertIsNone(k['opportunity_expectancy_pct']);self.assertEqual(k['missing'],1)
            inputs['bars']=bars([[100,104,94,98,1000]])
            collect_reviews(root,inputs,DAY,aware(DAY+'T17:00:00+09:00'))
            inputs['bars']={}
            out=collect_reviews(root,inputs,DAY,aware(DAY+'T18:00:00+09:00'))
            self.assertEqual(out['groups'][0]['cohorts']['all']['target1']['stop_pct'],100)
    def test_stale_or_intraday_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            self.assertRaises(ValueError,collect_reviews,root,dict(base_date=BASE,sessions=DATES,bars={}),DAY,aware(DAY+'T16:00:00+09:00'))
            self.assertRaises(ValueError,collect_reviews,root,dict(base_date=DAY,sessions=DATES,bars={}),DAY,aware(DAY+'T14:00:00+09:00'))
    def test_archive_persists_beyond_lookback(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); f=frozen(); write(root/'plans'/f'{DAY}.json',f)
            collect_reviews(root,dict(base_date=DAY,sessions=DATES,bars=bars([[100,104,94,98,1000]])),DAY,aware(DAY+'T16:00:00+09:00'))
            new='2027-05-10'; sessions=[new,'2027-05-11']
            out=collect_reviews(root,dict(base_date=new,sessions=sessions,bars={}),new,aware(new+'T16:00:00+09:00'))
            self.assertEqual(out['review_count'],1);self.assertEqual(out['groups'][0]['cohorts']['all']['target1']['stop_pct'],100)
            p=root/'reviews'/f'{DAY}-1.json';v=read(p);v['plan_digest']='bad';write(p,v)
            self.assertRaises(ValueError,collect_reviews,root,dict(base_date=new,sessions=sessions,bars={}),new,aware(new+'T16:00:00+09:00'))
    def test_capture_only_frozen_codes_from_same_job(self):
        import pandas as pd
        import sys,types
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); write(root/'plans'/f'{DAY}.json',frozen())
            frame=pd.DataFrame([[102,104,100,102,1000],[100,105,98,104,1000],[100,105,98,104,1000]],columns=['Open','High','Low','Close','Volume'],index=pd.DatetimeIndex([BASE,DAY,DATES[2]]))
            xcals=types.SimpleNamespace(get_calendar=lambda name:types.SimpleNamespace(sessions_in_range=lambda a,b:pd.DatetimeIndex(DATES)))
            with patch.dict(sys.modules,{'exchange_calendars':xcals}):
                path=root/'inputs.json';capture_review_inputs({'1234.T':frame,'9999.T':frame},DAY,path,root)
            doc=read(path)
            self.assertEqual(doc['source'],'same_job_stock_download_review_only')
            self.assertEqual(set(doc['bars']),{'1234'})
            self.assertEqual(set(doc['bars']['1234']),{BASE,DAY})

if __name__=='__main__': unittest.main()
