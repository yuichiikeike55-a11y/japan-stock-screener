import copy
import json
import tempfile
import unittest
from pathlib import Path
from test_credit_overlay import snapshot,record,payload,DATES,BASE,NOW
from credit_performance import freeze,review,report,_write_new,MODEL

SESSIONS=DATES+["2026-12-28","2026-12-29","2026-12-30"]
END="2026-12-24T15:31:00+09:00"
STRATEGY="25MA_pullback"

def inputs():
    # Explicit artificial threshold-crossing examples, not actual stock prices.
    low=dict(chart=17,sector=15,market=5,credit=None,order_fit=30) # 67/95 control eligible
    high=dict(chart=16,sector=15,market=5,credit=None,order_fit=30) # 66+5 credit eligible
    s=snapshot(components=low);s["results"][0]["close"]=102
    other=snapshot(components=high)["results"][0]
    other.update(code="2345",close=102)
    s["results"].append(other);s["unique_stock_count"]=2
    zero=record(buy=600,sell=100);zero.update(buy_previous=100,sell_previous=50)
    bundle={"daily":dict(payload(zero),rows=[zero,record(code="2345")])}
    return s,bundle

def frozen():
    s,b=inputs()
    return freeze(s,b,SESSIONS,BASE,NOW,"a"*40)

def bars():
    return {"1234":{BASE:[101,103,100,102,1000],"2026-12-24":[100,101,94,95,1000]},
            "2345":{BASE:[101,103,100,102,1000],"2026-12-24":[100,112,99,111,1000]}}

def target(rep):
    return next(x for x in rep["groups"] if x["strategy"]==STRATEGY and x["sessions"]==1)["targets"]["target1"]

class PairedCreditTest(unittest.TestCase):
    def test_same_complete_pairs_switch_both_ways(self):
        s,b=inputs();original=copy.deepcopy(s)
        f=freeze(s,b,SESSIONS,BASE,NOW,"a"*40)
        self.assertEqual(s,original)
        rows={r["code"]:r for r in f["rows"]}
        self.assertEqual(len(rows),2)
        self.assertTrue(rows["1234"]["without_credit"]["eligible"])
        self.assertFalse(rows["1234"]["with_credit"]["eligible"])
        self.assertFalse(rows["2345"]["without_credit"]["eligible"])
        self.assertTrue(rows["2345"]["with_credit"]["eligible"])
        self.assertEqual(rows["1234"]["components"]["credit"],0)
        for k in ("buy_current","sell_current","buy_previous","sell_previous","source_name","period_diagnostics"):
            self.assertNotIn(k,json.dumps(f))
        self.assertFalse(f["official_publication_allowed"])

    def test_paired_return_and_win_rates_same_denominator(self):
        rev=review(frozen(),bars(),SESSIONS,1,END);out=target(report([rev]))
        self.assertEqual(out["decision_changes"],dict(both=0,without_only=1,with_only=1,neither=0))
        self.assertEqual(out["arms"]["without_credit"]["win_pct"],0)
        self.assertEqual(out["arms"]["with_credit"]["win_pct"],100)
        self.assertEqual(out["paired_observed"],2)
        self.assertEqual(out["opportunity_return_pct"],{"without_credit":-2.5,"with_credit":5.0})
        self.assertEqual(out["paired_delta_pct"],7.5)
        self.assertEqual(out["sample_status"],"insufficient_sample")

    def test_missing_credit_and_missing_noncredit_excluded(self):
        s,b=inputs();empty=freeze(s,None,SESSIONS,BASE,NOW,"a"*40)
        self.assertEqual(empty["rows"],[])
        self.assertEqual(empty["excluded"]["missing_verified_credit"],2)
        partial=snapshot(components=dict(chart=30,sector=25,market=None,credit=None,order_fit=30))
        partial["results"][0]["close"]=102
        f=freeze(partial,{"daily":payload(record())},SESSIONS,BASE,NOW,"a"*40)
        self.assertEqual(f["rows"],[])
        self.assertEqual(f["excluded"]["incomplete_noncredit_or_direction"],1)

    def test_caps_never_relaxed(self):
        s=snapshot(cap=69.9,confirmed=False);s["results"][0]["close"]=102
        f=freeze(s,{"daily":payload(record())},SESSIONS,BASE,NOW,"a"*40)
        r=f["rows"][0]
        for a in ("without_credit","with_credit"):
            self.assertEqual(r[a],dict(score=69.9,rank="C",eligible=False))

    def test_late_freeze_rejected_and_future_horizon(self):
        s,b=inputs()
        with self.assertRaises(ValueError):
            freeze(s,b,SESSIONS,BASE,"2026-12-24T09:00:00+09:00","a"*40)
        with self.assertRaises(ValueError):
            review(frozen(),bars(),SESSIONS,3,END)
        with self.assertRaises(ValueError):
            review(frozen(),bars(),SESSIONS,1,"2026-12-24T15:29:59+09:00")

    def test_missing_and_ambiguous_not_zero_or_loss(self):
        b=bars();b["1234"].pop("2026-12-24")
        b["2345"]["2026-12-24"]=[100,112,94,102,1000]
        out=target(report([review(frozen(),b,SESSIONS,1,END)]))
        self.assertEqual(out["paired_observed"],0)
        self.assertEqual(out["paired_unresolved"],2)
        self.assertIsNone(out["paired_delta_pct"])
        self.assertEqual(out["arms"]["without_credit"]["missing"],1)
        self.assertEqual(out["arms"]["with_credit"]["ambiguous"],1)

    def test_base_mismatch_and_invalid_ohlc(self):
        b=bars();b["1234"][BASE][3]=103
        b["2345"]["2026-12-24"]=[100,90,99,111,1000]
        rev=review(frozen(),b,SESSIONS,1,END)
        self.assertTrue(rev["pending"])
        self.assertEqual(target(report([rev]))["paired_unresolved"],2)

    def test_fill_not_guaranteed(self):
        b=bars();b["1234"]["2026-12-24"]=[104,110,102,106,1000]
        b["2345"]["2026-12-24"]=[94,105,90,100,1000]
        out=target(report([review(frozen(),b,SESSIONS,1,END)]))
        self.assertEqual(out["paired_delta_pct"],0)
        self.assertEqual(out["arms"]["without_credit"]["unfilled"],1)
        self.assertEqual(out["arms"]["with_credit"]["gap_below_stop"],1)
        self.assertIsNone(out["arms"]["without_credit"]["win_pct"])

    def test_immutable_freeze_and_resolved_outcome(self):
        f=frozen();tampered=copy.deepcopy(f);tampered["rows"][0]["base_close"]=103
        with self.assertRaises(ValueError): review(tampered,bars(),SESSIONS,1,END)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"freeze.json";_write_new(p,f)
            with self.assertRaises(FileExistsError): _write_new(p,tampered)
        b=bars();b["2345"].pop("2026-12-24")
        first=review(f,b,SESSIONS,1,END)
        b=bars();b["1234"]["2026-12-24"]=[100,112,99,111,1000]
        second=review(f,b,SESSIONS,1,END,prior=first)
        bycode={r["code"]:r for r in second["rows"]}
        self.assertEqual(bycode["1234"]["outcomes"]["target1"]["state"],"stop")
        self.assertEqual(bycode["2345"]["outcomes"]["target1"]["state"],"target")
        self.assertFalse(second["pending"])
        with self.assertRaises(ValueError): report([second,second])

    def test_report_empty_all_strategies_and_horizons(self):
        out=report([])
        self.assertEqual(len(out["groups"]),12)
        self.assertEqual(out["review_count"],0)
        self.assertIsNone(target(out)["paired_delta_pct"])

if __name__=="__main__":
    unittest.main()
