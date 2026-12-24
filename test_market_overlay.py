import copy
import json
import unittest
from datetime import date,timedelta
from market_data.external_conditions import COMPONENTS
from market_overlay import apply_market_credit_overlay
from market_internal import evidence_from_ranking
from test_market_internal import ranking_fixture,GEN
from test_credit_overlay import snapshot,BASE,NOW,DATES,payload,record

def calendar():
    d=date(2026,12,7);end=date(2026,12,28);sessions=[]
    while d<=end:
        if d.weekday()<5 and d.day!=25:
            close="13" if d.day==24 else "16"
            sessions.append(dict(session_date=d.isoformat(),close_at=f"{d}T{close}:00:00-05:00"))
        d+=timedelta(days=1)
    return dict(calendar_id="XNYS",calendar_verified=True,source_name="synthetic-test-only",
                coverage_start="2026-12-07",coverage_end="2026-12-28",sessions=sessions)

def market():
    rows={}
    for k,(_,symbol,_) in COMPONENTS.items():
        r=dict(base_date=BASE,authorized_private_use=True,official_close_verified=True,
            source_kind="user_provided_authorized",source_name="synthetic-test-only",retrieved_at=NOW,close=100,comparison_close=100)
        if k=="nikkei_overnight_return":
            r.update(product="OSE_NIKKEI_225_FUTURES_LARGE",contract_id_verified=True,contract_id="2027-03",
                comparison_contract_id="2027-03",session_date="2026-12-24",comparison_session_date=BASE,
                close_at="2026-12-24T06:00:00+09:00",comparison_close_at=BASE+"T15:45:00+09:00")
        else:
            r.update(symbol=symbol,session_date=BASE,close_at=BASE+"T16:00:00-05:00",
                comparison_session_date="2026-12-22",comparison_close_at="2026-12-22T16:00:00-05:00")
            if k=="vix":r.update(close=20,close_at=BASE+"T16:15:00-05:00")
        rows[k]=r
    return dict(schema_version=1,authorized_private_use=True,base_date=BASE,strategy_day="2026-12-24",generated_at=NOW,components=rows)

def source(**kw):
    parts=dict(chart=30,sector=25,market=None,credit=None,order_fit=30);parts.update(kw.pop("parts",{}))
    s=snapshot(components=parts,**kw);s["source_ranking_status"]="provisional"
    s["market_internal_evidence"]=evidence_from_ranking(ranking_fixture(),BASE,GEN)
    return s

class MarketOverlayTest(unittest.TestCase):
    def run_overlay(self,s=None,b=None,c=True,now=NOW,cal=None):
        return apply_market_credit_overlay(s if s is not None else source(),{"daily":payload(record())} if c else None,
            b if b is not None else market(),DATES,cal if cal is not None else calendar(),BASE,now,"a"*40)
    def test_all_components(self):
        s=source();old=copy.deepcopy(s);o=self.run_overlay(s)
        e=o["results"][0]["evaluation"]
        self.assertEqual(o["market_evaluation"]["market_score_10"],5.3)
        self.assertEqual((e["score"],e["rank"],o["entry_eligible"]),(95.3,"S",1))
        self.assertEqual(s,old);self.assertEqual(o["results"][0]["plan"],s["results"][0]["plan"])
        self.assertNotIn("comparison_close",json.dumps(o));self.assertFalse(o["official_publication_allowed"])
    def test_missing_credit_or_sector(self):
        for s,c in ((source(),False),(source(parts={"sector":None}),True)):
            o=self.run_overlay(s,c=c);self.assertEqual(o["market_evaluation"]["market_score_10"],5.3)
            self.assertIsNone(o["results"][0]["evaluation"]["rank"]);self.assertEqual(o["entry_eligible"],0)
    def test_stale_contract_bad_source_missing_component(self):
        for k,fields in (("sp500",{"session_date":"2026-12-22"}),("nikkei_overnight_return",{"comparison_contract_id":"2026-12"}),
          ("vix",{"official_close_verified":False}),("dow",{"retrieved_at":"2026-12-24T08:00:00+09:00"}),
          ("sox",{"symbol":"^DJI"})):
            b=market();b["components"][k].update(fields)
            o=self.run_overlay(b=b);self.assertIsNone(o["market_evaluation"]["market_score_10"]);self.assertEqual(o["entry_eligible"],0)
        b=market();del b["components"]["sp500"]
        self.assertIsNone(self.run_overlay(b=b)["market_evaluation"]["market_score_10"])
    def test_internal_required_calendar_and_window(self):
        s=source();del s["market_internal_evidence"]
        self.assertIsNone(self.run_overlay(s)["market_evaluation"]["market_score_10"])
        self.assertIsNone(self.run_overlay(now="2026-12-24T06:59:00+09:00")["market_evaluation"]["market_score_10"])
        self.assertIsNone(self.run_overlay(cal={})["market_evaluation"]["market_score_10"])
    def test_cap_after_open_conflict_and_idempotence(self):
        o=self.run_overlay(source(confirmed=False,cap=69.9))
        self.assertEqual((o["results"][0]["evaluation"]["rank"],o["entry_eligible"]),("C",0))
        o=self.run_overlay(now="2026-12-24T09:00:00+09:00")
        self.assertEqual(o["entry_eligible"],0)
        self.assertEqual(self.run_overlay(source(parts={"market":5.3}))["results"][0]["market_actions"],{"market_already_evaluated":1})
        o=self.run_overlay(source(parts={"market":10}))
        self.assertIsNone(o["results"][0]["evaluation"]);self.assertEqual(o["entry_eligible"],0)
