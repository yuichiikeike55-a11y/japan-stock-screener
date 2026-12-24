import unittest
from copy import deepcopy
from datetime import date,timedelta
from chat_recovery import *

class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.sessions=[(date(2026,12,1)+timedelta(days=i)).isoformat() for i in range(26)]
        self.day=self.sessions[-1]
        self.bundle=dict(base_date=self.day,mode="chat_reference",sectors=[
          dict(code=c,base_date=self.day,source="synthetic fixture",final_session_observed=True,same_price_share_basis=True,
               bars=[dict(date=d,open=100+i,high=101+i,low=99+i,close=100+i,volume=1000)
                     for i,d in enumerate(self.sessions)]) for c in SECTORS])
    def rank(self,rows): return {r["sector"]:dict(rank=i+1) for i,r in enumerate(rows)}
    def score(self,row,relative_rank,sector_count):
        self.assertEqual(row["ma25_direction"],"up")
        self.assertEqual(sector_count,18)
        return dict(sector_score=15,sector_score_breakdown={},evaluation_status="ok")
    def run_(self,bundle=None):
        return sector_reference(bundle or self.bundle,self.day,self.sessions,self.rank,self.score)
    def test_complete(self):
        r=self.run_(); self.assertEqual(r["coverage"],18);self.assertFalse(r["official_publication_allowed"])
        self.assertTrue(all(x["ma25_direction"]=="up" for x in r["results"]))
    def test_missing_day(self):
        self.bundle["sectors"][0]["bars"].pop(10)
        with self.assertRaises(ValueError): self.run_()
    def test_duplicate_day(self):
        self.bundle["sectors"][0]["bars"][10]=deepcopy(self.bundle["sectors"][0]["bars"][9])
        with self.assertRaises(ValueError): self.run_()
    def test_missing_sector(self):
        self.bundle["sectors"].pop()
        with self.assertRaises(ValueError): self.run_()
    def test_bad_ohlc(self):
        self.bundle["sectors"][0]["bars"][10]["high"]=1
        with self.assertRaises(ValueError): self.run_()
    def test_unverified_basis(self):
        self.bundle["sectors"][0]["same_price_share_basis"]=False
        with self.assertRaises(ValueError): self.run_()
    def test_stale(self):
        self.bundle["sectors"][0]["base_date"]=self.sessions[-2]
        with self.assertRaises(ValueError): self.run_()
    def test_unverified_52week(self):
        self.bundle["sectors"][0]["high52"]=999
        with self.assertRaises(ValueError): self.run_()
    def test_credit(self):
        r=dict(code="1234",current_date=self.sessions[-2],previous_date=self.sessions[-3],
               frequency="daily",unit="shares",same_balance_definition=True,
               buy_current=90,sell_current=100,buy_previous=100,sell_previous=100)
        result=credit_reference([r],self.day,self.sessions)
        self.assertEqual(result["1234"]["score"],5)
        r["previous_date"]=self.sessions[-5]
        with self.assertRaises(ValueError): credit_reference([r],self.day,self.sessions)
    def test_replay_skip_cap(self):
        sec=self.run_()
        ev=dict(weights=WEIGHTS,official_publication_allowed=False,screen_contract={"matched":True},
                components=dict(chart=30,order_fit=30,sector=None,credit=None,market=None),
                chart_breakdown={"entry_confirmed":False},score_cap=69.9)
        snap=dict(base_date=self.day,source_ref="fixture",model="strategy_volume_credit_v6",weights=WEIGHTS,
                  evaluation_status="paper_trial",official_publication_allowed=False,
                  results=[dict(code="1234",evaluation=ev,plan={"order":"skip"},
                      trend_summary=dict(base_date=self.day,stock_ma25_direction="up",sector_name="食品"))])
        out=replay_reference(snap,sec,{"1234":{"status":"reference_only","score":5}},10,self.day,"fixture")
        self.assertEqual(out["results"][0]["reference_score"],69.9)
        self.assertEqual(out["results"][0]["entry_decision"],"skip")
        self.assertIsNone(out["results"][0]["rank"])
        self.assertFalse(out["official_publication_allowed"])

if __name__=="__main__": unittest.main()
