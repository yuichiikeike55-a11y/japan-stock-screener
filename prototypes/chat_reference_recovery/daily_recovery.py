"""Read-only dispatcher for the current-day frozen v6 paper artifact.
Provider lookup is performed by the authorized ChatGPT host, never this module.
External inputs remain in memory; any result here is a reference, not publication.
"""
from datetime import date, datetime, time
from hashlib import sha256
from io import BytesIO
from json import loads
from math import isclose
from re import fullmatch
from zipfile import ZipFile
from zoneinfo import ZoneInfo
try:
    from .chat_recovery import WEIGHTS, SECTORS, NAMES, number
except ImportError:
    from chat_recovery import WEIGHTS, SECTORS, NAMES, number

JST=ZoneInfo("Asia/Tokyo")
SOURCE_MODEL="strategy_volume_credit_v6"
DIRECTIONS={"up","flat","down"}
ARTIFACT="verified-paper-evaluation"
FILENAME="optimizer_v6_latest.json"

def _json_unique(pairs):
    result={}
    for k,v in pairs:
        if k in result: raise ValueError("duplicate JSON key")
        result[k]=v
    return result

def _invalid_constant(s): raise ValueError("nonfinite JSON constant")

def verified_artifact(blob, digest, artifact_info):
    """Call only for metadata returned from the authorized private GitHub run.
    The caller establishes repository identity and successful run/job gates.
    No extraction and no persistence; validate SHA256 and one exact ZIP member.
    """
    if (artifact_info.get("name")!=ARTIFACT or artifact_info.get("expired") is not False
        or artifact_info.get("digest")!=digest or not isinstance(digest,str)
        or not fullmatch(r"sha256:[0-9a-f]{64}",digest)
        or not isinstance(blob,bytes) or len(blob)>20_000_000
        or sha256(blob).hexdigest()!=digest[7:]):
        raise ValueError("unverified artifact or digest")
    with ZipFile(BytesIO(blob)) as z:
        members=[m for m in z.infolist() if m.filename==FILENAME]
        if len(members)!=1 or members[0].file_size>8_000_000:
            raise ValueError("missing, ambiguous or oversized v6 snapshot")
        return loads(z.read(members[0]),object_pairs_hook=_json_unique,parse_constant=_invalid_constant)

def _when(s):
    d=datetime.fromisoformat(s)
    if d.tzinfo is None or d.utcoffset() is None: raise ValueError("timezone required")
    return d.astimezone(JST)

def _validate(snapshot, base_date, source_ref, as_of):
    as_of=_when(as_of); d=date.fromisoformat(base_date)
    if (not isinstance(source_ref,str) or not fullmatch("[0-9a-f]{40}",source_ref)
        or snapshot.get("base_date")!=base_date or snapshot.get("source_ref")!=source_ref
        or snapshot.get("model")!=SOURCE_MODEL or snapshot.get("weights")!=WEIGHTS
        or snapshot.get("official_publication_allowed") is not False
        or snapshot.get("evaluation_status")!="paper_trial"
        or not datetime.combine(d,time(15,30),JST)<=_when(snapshot["generated_at"])<=as_of):
        raise ValueError("stale or unverified frozen source")
    rows=snapshot["results"]; codes=[r["code"] for r in rows]
    if (type(snapshot.get("unique_stock_count")) is not int or len(codes)!=snapshot["unique_stock_count"]
        or len(set(codes))!=len(codes) or any(not fullmatch("[0-9A-Z]{4}",c) for c in codes)):
        raise ValueError("invalid frozen cohort")
    for r in rows:
        e=r["evaluation"]; p=e["components"]; t=r["trend_summary"]
        if (r.get("official_publication_allowed") is not False or e.get("official_publication_allowed") is not False
            or e.get("model")!=SOURCE_MODEL or e.get("weights")!=WEIGHTS or t.get("base_date")!=base_date
            or set(p)!=set(WEIGHTS) or any(v is not None and (not number(v) or not 0<=v<=WEIGHTS[k]) for k,v in p.items())
            or r["plan"].get("order") not in ("paper","skip") or e.get("entry_decision") not in ("eligible","watch","skip")):
            raise ValueError("invalid frozen row")
        missing=[k for k,v in p.items() if v is None]
        mx=sum(WEIGHTS[k] for k,v in p.items() if v is not None)
        raw=round(sum(v for v in p.values() if v is not None),1) if mx else None
        if set(e.get("missing_components",[]))!=set(missing) or e.get("max_score")!=mx or e.get("raw_score")!=raw:
            raise ValueError("frozen points mismatch")
        if e.get("rank") in ("S","A","B") and (r["plan"]["order"]!="paper" or e["entry_decision"]!="eligible"):
            raise ValueError("frozen high rank contradicts order")
        if e.get("score") is not None:
            if (missing or t.get("stock_ma25_direction") not in DIRECTIONS or t.get("sector_ma25_direction") not in DIRECTIONS
                or not number(e.get("score_cap")) or not isclose(e["score"],min(raw,e["score_cap"]),abs_tol=1e-8)):
                raise ValueError("frozen final score mismatch")
    return rows

def recovery_plan(snapshot, base_date, source_ref, as_of):
    """Determine lookups strictly from missing fields; no repeated supplementation."""
    rows=_validate(snapshot,base_date,source_ref,as_of)
    valid=[r for r in rows if r["evaluation"].get("screen_contract",{}).get("matched") is True
           and r["evaluation"]["components"]["chart"] is not None and r["evaluation"]["components"]["order_fit"] is not None]
    need_sector=any(r["evaluation"]["components"]["sector"] is None or
        r["trend_summary"].get("sector_ma25_direction") not in DIRECTIONS for r in valid)
    need_credit=sorted(r["code"] for r in valid if r["evaluation"]["components"]["credit"] is None)
    need_market=any(r["evaluation"]["components"]["market"] is None for r in valid)
    return dict(base_date=base_date,source_ref=source_ref,candidate_count=len(rows),
        sector_etfs=list(SECTORS) if need_sector else [],credit_codes=need_credit,
        market_components=["nikkei_overnight_return","sp500","nasdaq","dow","sox","vix"] if need_market else [],
        mode="chat_reference",official_publication_allowed=False)

def _sector_rows(sectors,base_date):
    if sectors is None: return {}
    rows=sectors["results"]
    if (sectors.get("base_date")!=base_date or sectors.get("mode")!="chat_reference"
        or sectors.get("official_publication_allowed") is not False or sectors.get("coverage")!=18
        or len(rows)!=18 or {r.get("sector") for r in rows}!=set(NAMES)
        or {r.get("symbol") for r in rows}!={c+".T" for c in SECTORS}):
        raise ValueError("unvalidated sector reference")
    for r in rows:
        if (SECTORS[r["symbol"][:-2]]!=r["sector"] or r["base_date"]!=base_date
            or r.get("official_publication_allowed") is not False or r["ma25_direction"] not in DIRECTIONS
            or not number(r["sector_score"]) or not 0<=r["sector_score"]<=25):
            raise ValueError("invalid sector reference row")
    return {r["sector"]:r for r in rows}

def apply_recovery(snapshot,base_date,source_ref,as_of,*,sectors=None,credit=None,market=None):
    """Partial recovery. Never overwrite known points, promote a skip, or round a partial score to 100.
    Reference inputs must have passed sector_reference, credit_reference, or the
    verified market reference workflow. No external data is saved here.
    """
    rows=_validate(snapshot,base_date,source_ref,as_of)
    route=recovery_plan(snapshot,base_date,source_ref,as_of)
    lookup=_sector_rows(sectors,base_date)
    credit={} if credit is None else credit
    if any(k not in route["credit_codes"] for k in credit):
        raise ValueError("credit outside missing frozen cohort")
    for c in credit.values():
        if c.get("base_date")!=base_date or c.get("status")!="reference_only" or not number(c.get("score")) or not 0<=c["score"]<=5:
            raise ValueError("unvalidated credit reference")
    if market is not None and (market.get("base_date")!=base_date or market.get("mode")!="chat_reference"
        or market.get("official_publication_allowed") is not False or market.get("external_count")!=6
        or market.get("internal_validated") is not True or not number(market.get("score")) or not 0<=market["score"]<=10):
        raise ValueError("unvalidated market reference")
    result=[]
    for r in rows:
        e=r["evaluation"]; t=r["trend_summary"]; code=r["code"]; p=dict(e["components"])
        sources={k:"frozen" if v is not None else "missing" for k,v in p.items()}
        direction=t.get("sector_ma25_direction"); stock=t.get("stock_ma25_direction")
        cap=e.get("score_cap"); entry=e.get("chart_breakdown") or {}
        matched=e.get("screen_contract",{}).get("matched") is True
        if matched and p["chart"] is not None and p["order_fit"] is not None:
            sr=lookup.get(t.get("sector_name"))
            if sr and (direction not in DIRECTIONS or direction==sr["ma25_direction"]):
                if p["sector"] is None: p["sector"]=sr["sector_score"];sources["sector"]="chat_reference"
                if direction not in DIRECTIONS: direction=sr["ma25_direction"]
            if p["credit"] is None and code in credit: p["credit"]=credit[code]["score"];sources["credit"]="chat_reference"
            if p["market"] is None and market: p["market"]=market["score"];sources["market"]="chat_reference"
        missing=[k for k,v in p.items() if v is None]
        max_score=sum(WEIGHTS[k] for k,v in p.items() if v is not None)
        raw=round(sum(v for v in p.values() if v is not None),1) if max_score else None
        confirmed=stock in DIRECTIONS and direction in DIRECTIONS
        full=not missing and confirmed and matched and number(cap) and 0<=cap<=100
        blocked=(r["plan"]["order"]!="paper" or e["entry_decision"]=="skip" or entry.get("entry_confirmed") is not True)
        if full and (blocked or stock==direction=="down"): cap=min(cap,69.9)
        result.append(dict(code=code,name=r.get("name"),strategy=r.get("strategy"),components=p,component_source=sources,
            reference_raw=raw,max_score=max_score,missing_components=missing,
            reference_score=min(raw,cap) if full else None,rank=None,stock_ma25_direction=stock,
            sector_ma25_direction=direction,trend_verified=confirmed,
            frozen_order=r["plan"]["order"],entry_decision="skip" if blocked else "reference_only",
            official_publication_allowed=False))
    result.sort(key=lambda r:(r["reference_score"] is not None,r["max_score"],r["reference_score"] if r["reference_score"] is not None else r["reference_raw"] or -1),reverse=True)
    return dict(base_date=base_date,source_ref=source_ref,mode="chat_reference",
        official_publication_allowed=False,route=route,results=result,
        complete_evaluations=sum(r["reference_score"] is not None for r in result),
        live_entry_eligible=0)
