import copy
import datetime as dt
import unittest
from order_optimizer import V6_WEIGHTS,V6_MODEL,order_score_30
import test_order_optimizer as fixtures
import weight_trial as w

BASE="2026-12-23";DAY="2026-12-24"
SESSIONS=[BASE,DAY,"2026-12-25","2026-12-28","2026-12-29","2026-12-30"]

def snapshot(parts=None,cap=100):
    p=fixtures.V4Score.valid_plan()
    parts=parts or dict(chart=16,sector=10,market=9,credit=2,order_fit=30)
    score=min(round(sum(parts.values()),1),cap)
    ev=dict(model=V6_MODEL,official_publication_allowed=False,weights=V6_WEIGHTS,screen_contract={"matched":True},
        components=parts,missing_components=[],max_score=100,score_cap=cap,cap_reasons=[],
        chart_breakdown={"entry_confirmed":True,"score":parts["chart"]},order_breakdown=order_score_30(p),
        credit_evaluation={"status":"verified_authorized_input","score":parts["credit"]},
        raw_score=round(sum(parts.values()),1),score=score,rank=w.band(score),
        entry_decision="eligible" if score>=70 else "skip")
    alt=dict(strategy="25MA_pullback",evaluation=ev,plan=p)
    row=dict(code="1234",close=102,official_publication_allowed=False,
        trend_summary=dict(base_date=BASE,stock_ma25_direction="up",sector_ma25_direction="up",sector_direction_status="verified"),
        v6_result=dict(matched_strategies=["25MA_pullback"],alternatives=[alt]))
    return dict(base_date=BASE,strategy_day=DAY,created_at=BASE+"T19:00:00+09:00",mode="evening",
        source_sha="a"*40,v3_rows=[row])

def bars():
    return {"1234":{BASE:[101,103,100,102,1000],DAY:[100,112,99,111,1000],
              "2026-12-25":[111,115,110,113,1000],"2026-12-28":[113,116,111,115,1000]}}

def fake_review(day,end,rows):
    return dict(model=w.MODEL,official_publication_allowed=False,variants=w.WEIGHT_VARIANTS,
        strategy_day=day,end_date=end,sessions=3,excluded={},rows=rows)

class WeightTrialTest(unittest.TestCase):
    def test_variants_hold_chart_credit_and_total(self):
        self.assertEqual(len(w.WEIGHT_VARIANTS),7)
        for v in w.WEIGHT_VARIANTS.values():
            self.assertEqual((v["chart"],v["credit"],sum(v.values())),(30,5,100))
            self.assertTrue(all(p>0 for p in v.values()))

    def test_admit_low_score_only_when_price_and_chart_valid(self):
        s=snapshot();original=copy.deepcopy(s)
        rev=w.review(s,bars(),SESSIONS,1,DAY+"T15:31:00+09:00")
        self.assertEqual(s,original)
        self.assertEqual(len(rev["rows"]),1)
        item=rev["rows"][0]
        self.assertFalse(item["decisions"]["baseline"]["eligible"])
        self.assertTrue(item["decisions"]["sector_to_order_fit_5"]["eligible"])
        self.assertEqual(item["outcomes"]["target1"]["state"],"target")

    def test_hard_cap_directions_and_order_cannot_be_overridden(self):
        for mutation in ("cap","chart","direction","price"):
            s=snapshot();r=s["v3_rows"][0];alt=r["v6_result"]["alternatives"][0]
            if mutation=="cap": alt["evaluation"]["score_cap"]=69.9
            if mutation=="chart": alt["evaluation"]["chart_breakdown"]["entry_confirmed"]=False
            if mutation=="direction": r["trend_summary"]["sector_ma25_direction"]="down";r["trend_summary"]["stock_ma25_direction"]="down"
            if mutation=="price": alt["plan"]["stop"]=99
            rev=w.review(s,bars(),SESSIONS,1,DAY+"T15:31:00+09:00")
            self.assertEqual(rev["rows"],[],mutation)

    def test_unknown_components_not_zero(self):
        s=snapshot();e=s["v3_rows"][0]["v6_result"]["alternatives"][0]["evaluation"]
        e["components"]["credit"]=None;e["components"]["market"]=None
        rev=w.review(s,bars(),SESSIONS,1,DAY+"T15:31:00+09:00")
        self.assertEqual(rev["excluded"],{"missing:credit,market":1})
        self.assertEqual(rev["rows"],[])

    def test_reject_late_freeze_and_immature_horizon(self):
        s=snapshot();s["created_at"]=DAY+"T09:00:00+09:00"
        with self.assertRaises(ValueError):w.review(s,bars(),SESSIONS,1,DAY+"T15:31:00+09:00")
        with self.assertRaises(ValueError):w.review(snapshot(),bars(),SESSIONS,3,DAY+"T15:31:00+09:00")

    def test_mismatched_base_and_immutable_outcome(self):
        s=snapshot();b=bars();b["1234"][BASE][3]=101
        rev=w.review(s,b,SESSIONS,1,DAY+"T15:31:00+09:00")
        self.assertEqual(rev["rows"][0]["outcomes"]["target1"]["state"],"missing")
        completed=w.review(s,bars(),SESSIONS,1,DAY+"T15:31:00+09:00",prior=rev)
        b=bars();b["1234"][DAY]=[100,101,94,95,1000]
        again=w.review(s,b,SESSIONS,1,DAY+"T15:31:00+09:00",prior=completed)
        self.assertEqual(again["rows"][0]["outcomes"]["target1"]["state"],"target")

    def test_common_denominator_and_no_fill(self):
        rows=w.review(snapshot(),bars(),SESSIONS,1,DAY+"T15:31:00+09:00")["rows"]
        a=rows[0];b=copy.deepcopy(a);b["outcomes"]["target1"]={"state":"unfilled"}
        c=copy.deepcopy(a);c["outcomes"]["target1"]={"state":"ambiguous","entry":100}
        d=w.compare([(DAY,x) for x in (a,b,c)],"target1",["baseline","sector_to_order_fit_5"])
        self.assertEqual((d["opportunities"],d["common_observed"],d["unknown"]),(3,2,1))
        self.assertEqual(d["variants"]["baseline"]["opportunity_expectancy_pct"],0)
        self.assertEqual(d["variants"]["sector_to_order_fit_5"]["opportunity_expectancy_pct"],5)

    def test_walk_forward_no_lookahead_and_sufficient_training(self):
        sessions=[]
        day=dt.date(2026,10,1)
        while len(sessions)<29:
            if day.weekday()<5:sessions.append(day.isoformat())
            day+=dt.timedelta(days=1)
        ref=w.review(snapshot(),bars(),SESSIONS,1,DAY+"T15:31:00+09:00")["rows"][0]
        full=copy.deepcopy(ref);full["components"]=dict(chart=25,sector=20,market=9,credit=5,order_fit=30)
        full["decisions"]={v:w.decide(full["components"],full["score_cap"],v) for v in w.WEIGHT_VARIANTS}
        reviews=[]
        for i in range(27):
            rows=[]
            for j in range(2):
                a=copy.deepcopy(full);a["code"]=f"1{j:03d}"
                b=copy.deepcopy(ref);b["code"]=f"2{j:03d}"
                b["outcomes"]["target1"]=w.outcome(b["plan"],[[100,112,99,111,1000]],"target1") if i<20 else w.outcome(b["plan"],[[100,101,94,95,1000]],"target1")
                rows.extend([a,b])
            reviews.append(fake_review(sessions[i],sessions[i+2],rows))
        out=w.walk_forward(reviews,sessions,sessions[-1])
        fold=next(x for x in out["folds"] if x["strategy"]=="25MA_pullback")
        self.assertEqual(fold["chosen"],"sector_to_order_fit_5")
        self.assertLess(fold["train_end"],fold["test_start"])
        self.assertEqual(fold["test_start"],sessions[20])
        self.assertLess(fold["test"]["variants"][fold["chosen"]]["opportunity_expectancy_pct"],
                        fold["test"]["variants"]["baseline"]["opportunity_expectancy_pct"])
        changed=copy.deepcopy(reviews)
        for rev in changed:
            if rev["strategy_day"]>=sessions[20]:
                for row in rev["rows"]:row["outcomes"]["target1"]=w.outcome(row["plan"],[[100,112,99,111,1000]],"target1")
        other=next(x for x in w.walk_forward(changed,sessions,sessions[-1])["folds"] if x["strategy"]=="25MA_pullback")
        self.assertEqual(other["chosen"],fold["chosen"])

    def test_sparse_training_no_weight_choice_and_duplicate_rejected(self):
        sessions=[(dt.date(2026,10,1)+dt.timedelta(days=i)).isoformat() for i in range(30)]
        reviews=[fake_review(sessions[i],sessions[i+2],[]) for i in range(28)]
        out=w.walk_forward(reviews,sessions,sessions[-1])
        self.assertTrue(out["folds"])
        self.assertTrue(all(x["chosen"] is None and x["test"] is None for x in out["folds"]))
        with self.assertRaises(ValueError):w.walk_forward(reviews+[reviews[0]],sessions,sessions[-1])

if __name__=="__main__":unittest.main()
