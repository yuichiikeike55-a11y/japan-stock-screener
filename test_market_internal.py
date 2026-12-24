import copy
import unittest
from market_internal import evidence_from_ranking,validate_evidence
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
