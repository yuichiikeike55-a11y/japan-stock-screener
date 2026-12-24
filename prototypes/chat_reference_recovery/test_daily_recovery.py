from copy import deepcopy
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json, unittest
from zipfile import ZipFile
from daily_recovery import *

DAY="2026-12-24"
REF="a"*40
ASOF="2026-12-25T07:30:00+09:00"

def snapshot(p=None):
    p=p or {"chart":24,"sector":None,"market":None,"credit":None,"order_fit":15}
    raw=round(sum(v for v in p.values() if v is not None),1)
    maxs=sum(WEIGHTS[k] for k,v in p.items() if v is not None)
    missing=[k for k,v in p.items() if v is None]
    ev=dict(model=SOURCE_MODEL,components=p,weights=WEIGHTS,score_cap=69.9,
      missing_components=missing,max_score=maxs,raw_score=raw,score=None,rank=None,entry_decision="skip",
      official_publication_allowed=False,chart_breakdown={"entry_confirmed":True},screen_contract={"matched":True})
    r=dict(code="1234",name="fixture",strategy="25MA_pullback",official_publication_allowed=False,
           trend_summary=dict(base_date=DAY,stock_ma25_direction="up",sector_ma25_direction="up" if p["sector"] is not None else None,sector_name="食品"),
           evaluation=ev,plan={"order":"skip"})
    return dict(base_date=DAY,source_ref=REF,model=SOURCE_MODEL,weights=WEIGHTS,unique_stock_count=1,
      generated_at="2026-12-25T07:00:00+09:00",evaluation_status="paper_trial",official_publication_allowed=False,results=[r])

def sectors():
    return dict(base_date=DAY,mode="chat_reference",coverage=18,official_publication_allowed=False,
        results=[dict(sector=n,symbol=c+".T",base_date=DAY,sector_score=20,ma25_direction="up",official_publication_allowed=False) for c,n in SECTORS.items()])

def credit(): return {"1234":dict(base_date=DAY,status="reference_only",score=3)}
def market(): return dict(base_date=DAY,mode="chat_reference",official_publication_allowed=False,external_count=6,internal_validated=True,score=8.4)

class DailyRecovery(unittest.TestCase):
    def test_all_missing(self):
        s=snapshot(); q=recovery_plan(s,DAY,REF,ASOF)
        self.assertEqual(len(q["sector_etfs"]),18);self.assertEqual(q["credit_codes"],["1234"]);self.assertEqual(len(q["market_components"]),6)
        r=apply_recovery(s,DAY,REF,ASOF,sectors=sectors(),credit=credit(),market=market())
        self.assertEqual(r["results"][0]["reference_score"],69.9)
        self.assertEqual(r["results"][0]["entry_decision"],"skip")
        self.assertEqual(r["live_entry_eligible"],0); self.assertIsNone(r["results"][0]["rank"])
        self.assertIsNone(s["results"][0]["evaluation"]["components"]["sector"])
    def test_partial_unfilled(self):
        r=apply_recovery(snapshot(),DAY,REF,ASOF,credit=credit())["results"][0]
        self.assertEqual(r["max_score"],65);self.assertEqual(r["reference_raw"],42); self.assertIsNone(r["reference_score"])
        self.assertEqual(set(r["missing_components"]),{"sector","market"})
    def test_zero_not_missing_and_preserved(self):
        s=snapshot(dict(chart=24,sector=0,market=0,credit=0,order_fit=15))
        q=recovery_plan(s,DAY,REF,ASOF);self.assertEqual(q["sector_etfs"],[]);self.assertEqual(q["credit_codes"],[]);self.assertEqual(q["market_components"],[])
        r=apply_recovery(s,DAY,REF,ASOF,sectors=sectors(),market=market())["results"][0]
        self.assertEqual(r["components"]["sector"],0);self.assertEqual(r["components"]["market"],0)
    def test_only_credit_missing(self):
        s=snapshot(dict(chart=24,sector=20,market=8,credit=None,order_fit=15))
        q=recovery_plan(s,DAY,REF,ASOF);self.assertEqual(q["sector_etfs"],[]);self.assertEqual(q["market_components"],[])
        r=apply_recovery(s,DAY,REF,ASOF,credit=credit())["results"][0];self.assertEqual(r["reference_score"],69.9)
    def test_stale_snapshot(self):
        with self.assertRaises(ValueError): recovery_plan(snapshot(),"2026-12-23",REF,ASOF)
    def test_future_source(self):
        with self.assertRaises(ValueError): recovery_plan(snapshot(),DAY,REF,"2026-12-25T06:00:00+09:00")
    def test_rank_conflict(self):
        s=snapshot();s["results"][0]["evaluation"]["rank"]="S"
        with self.assertRaises(ValueError): recovery_plan(s,DAY,REF,ASOF)
    def test_wrong_ref(self):
        with self.assertRaises(ValueError): recovery_plan(snapshot(),DAY,"b"*40,ASOF)
    def test_missing_direction(self):
        s=snapshot(dict(chart=24,sector=20,market=8,credit=3,order_fit=15))
        s["results"][0]["trend_summary"]["sector_ma25_direction"]=None
        self.assertEqual(len(recovery_plan(s,DAY,REF,ASOF)["sector_etfs"]),18)
        self.assertIsNone(apply_recovery(s,DAY,REF,ASOF)["results"][0]["reference_score"])
    def test_stale_credit(self):
        c=credit();c["1234"]["base_date"]="2026-12-23"
        with self.assertRaises(ValueError): apply_recovery(snapshot(),DAY,REF,ASOF,credit=c)
    def test_bad_sector_scope(self):
        sec=sectors();sec["results"][0]["symbol"]="2644.T"
        with self.assertRaises(ValueError): apply_recovery(snapshot(),DAY,REF,ASOF,sectors=sec)
    def test_incomplete_market(self):
        m=market();m["external_count"]=5
        with self.assertRaises(ValueError): apply_recovery(snapshot(),DAY,REF,ASOF,market=m)
    def test_artifact(self):
        b=BytesIO()
        with ZipFile(b,"w") as z:z.writestr(FILENAME,json.dumps(snapshot()))
        blob=b.getvalue(); digest="sha256:"+sha256(blob).hexdigest()
        m=dict(name=ARTIFACT,expired=False,digest=digest)
        self.assertEqual(verified_artifact(blob,digest,m)["base_date"],DAY)
        with self.assertRaises(ValueError): verified_artifact(blob+b"x",digest,m)

if __name__=="__main__":unittest.main()
