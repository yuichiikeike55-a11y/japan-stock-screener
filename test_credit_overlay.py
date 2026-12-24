import copy
import json
import unittest

from order_optimizer import (V6_MODEL,V6_WEIGHTS,V3_MODEL,finalize_v6,order_score_30,
    evaluate_v5_strategies,evaluate_v6_strategies,authorized_credit_scores,unavailable_credit)
import test_order_optimizer as fixtures
from credit_overlay import apply_overlay

BASE="2026-12-23"
NOW="2026-12-24T07:00:00+09:00"
DATES=["2026-12-11","2026-12-14","2026-12-15","2026-12-16","2026-12-17","2026-12-18",
       "2026-12-21","2026-12-22","2026-12-23","2026-12-24","2026-12-25"]
DAY="2026-12-22";PREV="2026-12-21"


def record(freq="daily",code="1234",buy=100,sell=200):
    current,previous,pub,prev_pub=(DAY,PREV,"2026-12-23T18:00:00+09:00","2026-12-22T18:00:00+09:00") if freq=="daily" else (
        "2026-12-18","2026-12-11","2026-12-22T16:30:00+09:00","2026-12-15T16:30:00+09:00")
    return dict(code=code,frequency=freq,comparable_share_basis=True,current_date=current,previous_date=previous,
                published_at=pub,previous_published_at=prev_pub,
                buy_current=buy,sell_current=sell,buy_previous=200,sell_previous=200)


def payload(row):
    return dict(schema_version=1,authorized_private_use=True,source_kind="user_provided_authorized",
                balance_definition="exchange_total_margin_shares",unit="shares",source_name="synthetic-test-only",
                rows=[row])


def snapshot(components=None,cap=100,plan=None,confirmed=True,credit=None,reasons=None):
    plan=plan or fixtures.V4Score.valid_plan()
    parts=components or dict(chart=30,sector=25,market=10,credit=None,order_fit=order_score_30(plan)["score"])
    chart=dict(score=parts["chart"],entry_confirmed=confirmed) if parts["chart"] is not None else None
    ev=finalize_v6(plan,chart,parts,credit,reasons or [],cap,{"matched":True},order_score_30(plan))
    alt=dict(strategy="25MA_pullback",plan=plan,evaluation=ev)
    row=dict(code="1234",name="synthetic",official_publication_allowed=False,matched_strategies=["25MA_pullback"],
             alternatives=[alt],**alt)
    return dict(model=V6_MODEL,weights=V6_WEIGHTS,evaluation_status="paper_trial",official_publication_allowed=False,
                base_date=BASE,source_ref="a"*40,generated_at="2026-12-23T18:30:00+09:00",
                results=[row],unique_stock_count=1)


class CreditOverlayTest(unittest.TestCase):
    def run_overlay(self,s,b=None,now=NOW):
        return apply_overlay(s,b,DATES,BASE,now,"a"*40)

    def test_same_v6_score_original_unchanged_and_no_raw_data(self):
        s=snapshot();old=copy.deepcopy(s)
        out=self.run_overlay(s,{"daily":payload(record())})
        e=out["results"][0]["evaluation"]
        self.assertEqual((e["score"],e["rank"],e["entry_decision"],out["entry_eligible"]),(100,"S","eligible",1))
        self.assertEqual(s,old)
        self.assertEqual(out["results"][0]["plan"],s["results"][0]["plan"])
        self.assertEqual(e["credit_evaluation"]["source_name"],"synthetic-test-only")
        for field in ("buy_current","sell_current","buy_previous","sell_previous","authorized_private_use"):
            self.assertNotIn(field,json.dumps(out))
        self.assertFalse(out["official_publication_allowed"])

    def test_daily_precedence_and_weekly_fallback(self):
        s=snapshot()
        daily=payload(record(buy=600,sell=200));weekly=payload(record("weekly"))
        out=self.run_overlay(s,{"daily":daily,"weekly":weekly})
        e=out["results"][0]["evaluation"]
        self.assertEqual(e["components"]["credit"],2)  # ratio 3 gives 1, buy increase 0, sell stability 1
        self.assertEqual(e["credit_evaluation"]["frequency"],"daily")
        daily["rows"][0]["published_at"]="2026-12-24T08:00:00+09:00"
        out=self.run_overlay(s,{"daily":daily,"weekly":weekly})
        self.assertEqual(out["results"][0]["evaluation"]["credit_evaluation"]["frequency"],"weekly")
        self.assertEqual(out["results"][0]["evaluation"]["components"]["credit"],5)

    def test_missing_invalid_duplicate_and_scope(self):
        s=snapshot()
        for b in (None,{"daily":dict(payload(record()),authorized_private_use=False)},
                  {"daily":dict(payload(record()),unit="yen")},
                  {"daily":dict(payload(record()),balance_definition="securities_finance_loan")},
                  {"daily":payload(record(code="9999"))},
                  {"daily":payload(dict(record(),comparable_share_basis=False))},
                  {"daily":dict(payload(record()),rows=[record(),record()])}):
            out=self.run_overlay(s,b);e=out["results"][0]["evaluation"]
            self.assertIsNone(e["components"]["credit"])
            self.assertIsNone(e["rank"])
            self.assertEqual(e["max_score"],95)
            self.assertFalse(out["entry_eligible"])

    def test_zero_valid_score_not_missing(self):
        r=record(buy=600,sell=100);r.update(buy_previous=100,sell_previous=50)
        out=self.run_overlay(snapshot(),{"daily":payload(r)})
        e=out["results"][0]["evaluation"]
        self.assertEqual(e["components"]["credit"],0)
        self.assertEqual((e["max_score"],e["score"],e["rank"]),(100,95,"S"))

    def test_cap_no_trend_no_market_and_late(self):
        b={"daily":payload(record())}
        p=fixtures.V4Score.valid_plan()
        parts=dict(chart=30,sector=25,market=None,credit=None,order_fit=30)
        e=self.run_overlay(snapshot(components=parts),b)["results"][0]["evaluation"]
        self.assertEqual(e["max_score"],90)
        self.assertIsNone(e["rank"])
        s=snapshot(cap=69.9,confirmed=False)
        e=self.run_overlay(s,b)["results"][0]["evaluation"]
        self.assertEqual((e["score"],e["rank"],e["entry_decision"]),(69.9,"C","skip"))
        e=self.run_overlay(snapshot(reasons=["trend_unconfirmed"]),b)["results"][0]["evaluation"]
        self.assertIsNone(e["rank"])
        late=self.run_overlay(snapshot(),b,now="2026-12-24T09:00:00+09:00")
        self.assertEqual(late["mode"],"after_open_reference")
        self.assertEqual(late["entry_eligible"],0)
        self.assertFalse(late["results"][0]["live_entry_eligible"])

    def test_preserve_already_scored_and_no_cap_bypass(self):
        b={"daily":payload(record())}
        scored=finalize_v6(fixtures.V4Score.valid_plan(),dict(score=30,entry_confirmed=True),
              dict(chart=30,sector=25,market=10,order_fit=30),dict(status="verified_authorized_input",score=1),
              [],100,{"matched":True},order_score_30(fixtures.V4Score.valid_plan()))
        s=snapshot(credit=scored["credit_evaluation"])
        out=self.run_overlay(s,b)
        self.assertEqual(out["results"][0]["evaluation"]["components"]["credit"],1)
        self.assertEqual(out["results"][0]["credit_actions"],{"credit_already_evaluated":1})
        broken=snapshot(confirmed=False,cap=100)
        out=self.run_overlay(broken,b)
        self.assertIsNone(out["results"][0]["evaluation"])
        self.assertEqual(out["unverified_count"],1)

    def test_stale_source_duplicate_codes_and_changed_total_rejected(self):
        s=snapshot()
        bad=copy.deepcopy(s);bad["base_date"]="2026-12-22"
        with self.assertRaises(ValueError): self.run_overlay(bad)
        bad=copy.deepcopy(s);bad["source_ref"]="b"*40
        with self.assertRaises(ValueError): self.run_overlay(bad)
        bad=copy.deepcopy(s);bad["results"]*=2;bad["unique_stock_count"]=2
        with self.assertRaises(ValueError): self.run_overlay(bad)
        bad=copy.deepcopy(s);bad["results"][0]["evaluation"]["raw_score"]=99
        out=self.run_overlay(bad,{"daily":payload(record())})
        self.assertEqual(out["unverified_count"],1)
        self.assertIsNone(out["results"][0]["evaluation"])

    def test_same_asof_conflicting_records(self):
        d=record();w=record("weekly",buy=900)
        d.update(current_date="2026-12-18",previous_date="2026-12-17",
                 published_at="2026-12-21T18:00:00+09:00",previous_published_at="2026-12-18T18:00:00+09:00")
        # Use December 22 as the test base, with both dates fresh.
        s=snapshot();s["base_date"]="2026-12-22";s["generated_at"]="2026-12-22T18:30:00+09:00"
        out=apply_overlay(s,{"daily":payload(d),"weekly":payload(w)},DATES,"2026-12-22","2026-12-23T07:00:00+09:00","a"*40)
        e=out["results"][0]["evaluation"]
        self.assertIsNone(e["components"]["credit"])

    def test_source_model_exact_equivalence_all_alternatives(self):
        row,window,atr=fixtures.V6VolumeCredit.fixture()
        v5=evaluate_v5_strategies(row,atr,window,15)
        missing=evaluate_v6_strategies(row,atr,window,v5)
        b={"daily":payload(record(code=row["code"]))}
        from datetime import datetime
        scores,_=authorized_credit_scores(b["daily"],BASE,DATES,datetime.fromisoformat(NOW))
        full=evaluate_v6_strategies(row,atr,window,v5,scores[row["code"]])
        s=snapshot();s["results"]=[dict(code=row["code"],name="synthetic",official_publication_allowed=False,**missing)]
        result=self.run_overlay(s,b)["results"][0]
        self.assertEqual(result["status"],"verified_overlay")
        self.assertEqual(result["strategy"],full["strategy"])
        for got,expected in zip(result["alternatives"],full["alternatives"]):
            self.assertEqual(got["plan"],expected["plan"])
            for field in ("score","rank","entry_decision","raw_score","max_score","components","missing_components"):
                self.assertEqual(got["evaluation"][field],expected["evaluation"][field])

if __name__=="__main__":
    unittest.main()
