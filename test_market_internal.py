import copy
import unittest
from market_internal import evidence_from_ranking,validate_evidence,combined_evidence_from_ranking,frozen_regimes,market_regime
BASE="2026-12-23"
GEN="2026-12-23T18:30:00+09:00"

def ranking_fixture():
    metrics=dict(base_date=BASE,sample_count=1519,above_ma25_ratio=68.73,ma25_up_ratio=55.83,
        advancing_ratio=45.89,valid_counts=dict(above_ma25=1519,ma25_direction=1519,advancing=1519),
        coverage=dict(above_ma25=1,ma25_direction=1,advancing=1))
    e=dict(market_internal=metrics,market_internal_score=5,market_score_breakdown=dict(above_ma25=3,ma25_up=2,advancing=0,internal=5))
    return dict(base_date=BASE,generated_at=GEN,publication_status="provisional",unique_stock_count=1,
                results=[dict(code="1234",base_date=BASE,metrics=dict(base_date=BASE),market_evaluation=e)])

class InternalTest(unittest.TestCase):
    def test_verified_same_date(self):
        r=ranking_fixture()
        e=evidence_from_ranking(r,BASE,GEN)
        self.assertEqual(e["status"],"verified_internal")
        self.assertEqual(validate_evidence(e,BASE,GEN,"provisional")[0],5)
    def test_missing_low_coverage_wrong_score_and_stale(self):
        for field,value in (("market_internal_score",9),("market_internal",None)):
            r=ranking_fixture();r["results"][0]["market_evaluation"][field]=value
            self.assertEqual(evidence_from_ranking(r,BASE,GEN)["status"],"unavailable")
        r=ranking_fixture();r["results"][0]["market_evaluation"]["market_internal"]["valid_counts"]["advancing"]=5
        self.assertEqual(evidence_from_ranking(r,BASE,GEN)["status"],"unavailable")
        self.assertEqual(evidence_from_ranking(ranking_fixture(),"2026-12-24",GEN)["status"],"unavailable")
    def test_duplicate_and_inconsistent(self):
        r=ranking_fixture();r["results"].append(copy.deepcopy(r["results"][0]));r["unique_stock_count"]=2
        self.assertEqual(evidence_from_ranking(r,BASE,GEN)["status"],"unavailable")
        r["results"][1]["code"]="5678"
        e=r["results"][1]["market_evaluation"];e["market_internal"]["advancing_ratio"]=100;e["market_internal_score"]=7;e["market_score_breakdown"].update(advancing=2,internal=7)
        self.assertEqual(evidence_from_ranking(r,BASE,GEN)["status"],"unavailable")
    def test_source_time_and_status(self):
        r=ranking_fixture();e=evidence_from_ranking(r,BASE,GEN)
        with self.assertRaises(ValueError): validate_evidence(e,BASE,GEN,"official")
        with self.assertRaises(ValueError): validate_evidence(e,BASE,"2026-12-23T17:30:00+09:00","provisional")


class RegimeTests(unittest.TestCase):
    def test_scaled_thresholds(self):
        self.assertEqual([market_regime(x,9) for x in (0,1,2,3,4,5,6,7,8,9)],
                         ['very_weak','very_weak','weak','weak','neutral','neutral','positive','positive','strong','strong'])
        self.assertEqual([market_regime(x,15) for x in (0,3,6,9,12,15)],['very_weak','weak','neutral','positive','strong','strong'])
    def fixture(self):
        r=ranking_fixture();e=r['results'][0]['market_evaluation']
        e.update(evaluation_status='ok',official_publication_allowed=True,external_coverage_pct=100,
                 external_missing_components=[],market_score=8.66,external_score_6=3.66,market_condition='neutral')
        e['market_score_breakdown']['external']=3.66
        i=evidence_from_ranking(r,BASE,GEN)
        return r,i
    def test_combined_and_internal_independent(self):
        r,i=self.fixture();c=combined_evidence_from_ranking(r,BASE,GEN,i)
        self.assertEqual(c['status'],'verified_combined')
        s=dict(base_date=BASE,generated_at=GEN,source_ranking_status='provisional',
               market_internal_evidence=i,combined_market_evidence=c,results=[])
        x=frozen_regimes(s);self.assertEqual(x['domestic9']['score'],5);self.assertEqual(x['combined15']['score'],8.66)
        s['combined_market_evidence']=None
        x=frozen_regimes(s);self.assertEqual(x['domestic9']['regime'],'neutral');self.assertEqual(x['combined15']['regime'],'unknown')
        s['market_internal_evidence']=None
        self.assertEqual(frozen_regimes(s)['domestic9']['regime'],'unknown')
    def test_combined_rejects_partial_or_conflict(self):
        for patch in ({'external_coverage_pct':80},{'external_missing_components':['vix']},
                      {'official_publication_allowed':False},{'market_score':15},
                      {'market_condition':'strong'},{'evaluation_status':'stopped'}):
            r,i=self.fixture();r['results'][0]['market_evaluation'].update(patch)
            self.assertEqual(combined_evidence_from_ranking(r,BASE,GEN,i)['status'],'unavailable')
    def test_combined_crosscheck_with_v6(self):
        r,i=self.fixture();c=combined_evidence_from_ranking(r,BASE,GEN,i)
        s=dict(base_date=BASE,generated_at=GEN,source_ranking_status='provisional',
               market_internal_evidence=i,combined_market_evidence=c,
               results=[{'alternatives':[{'evaluation':{'components':{'market':10}}}]}])
        self.assertEqual(frozen_regimes(s)['combined15']['regime'],'unknown')
