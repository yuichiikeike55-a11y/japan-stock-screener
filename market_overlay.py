"""Private read-only market and credit overlay. Inputs must be independently verified.
No live quotes, provider redistribution, or official publication.
"""
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timedelta, time
from decimal import Decimal
from zoneinfo import ZoneInfo
import re

from credit_overlay import apply_overlay, _entry_key
from market_internal import aware, validate_evidence
from market_data.external_conditions import COMPONENTS, score_external
from order_optimizer import finalize_v6

JST=ZoneInfo("Asia/Tokyo")
NY=ZoneInfo("America/New_York")

def _source(r,cutoff,generated):
    if (r.get("authorized_private_use") is not True or r.get("official_close_verified") is not True
        or r.get("source_kind") not in ("user_provided_authorized","licensed_provider","permitted_public_source")
        or not isinstance(r.get("source_name"),str) or not r["source_name"].strip()
        or not cutoff<=aware(r["retrieved_at"])<=generated):
        raise ValueError("external source, timestamp or permission unverified")

def _us_sessions(calendar,cutoff):
    # An authenticated, complete XNYS schedule MUST be obtained by caller.
    if (calendar.get("calendar_id")!="XNYS" or calendar.get("calendar_verified") is not True
        or not isinstance(calendar.get("source_name"),str) or not calendar["source_name"].strip()):
        raise ValueError("verified XNYS calendar required")
    local=cutoff.astimezone(NY).date()
    start=date.fromisoformat(calendar["coverage_start"]);end=date.fromisoformat(calendar["coverage_end"])
    if start>local-timedelta(days=16) or end<local+timedelta(days=2):
        raise ValueError("insufficient US calendar coverage")
    sessions=[]
    for row in calendar["sessions"]:
        d=date.fromisoformat(row["session_date"]);close=aware(row["close_at"]).astimezone(NY)
        if (not start<=d<=end or d.weekday()>=5 or close.date()!=d
            or close.time() not in (time(13),time(16))):
            raise ValueError("invalid US calendar close")
        sessions.append((d,close))
    dates=[x[0] for x in sessions]
    if dates!=sorted(set(dates)) or not any(t>cutoff for _,t in sessions):
        raise ValueError("incomplete or duplicate US sessions")
    return sessions

def verify_market(snapshot,bundle,calendar,day,next_day,as_of):
    """Return only derived points and diagnostic status, not raw quotes."""
    result=dict(status="unavailable",market_score_10=None,internal_score_9=None,external_score_6=None,
                market_score_15=None,official_publication_allowed=False)
    try:
        internal,parts=validate_evidence(snapshot.get("market_internal_evidence"),day,
                      snapshot["generated_at"],snapshot.get("source_ranking_status"))
        result.update(internal_score_9=internal,internal_breakdown=parts)
    except (ValueError,TypeError,KeyError,ArithmeticError):
        return dict(result,reason="missing_or_unverified_frozen_internal_evidence")
    cutoff=aware(next_day+"T07:00:00+09:00")
    end=aware(next_day+"T18:00:00+09:00")
    if not cutoff<=as_of<end:
        return dict(result,reason="outside_verified_market_supplement_window")
    if bundle is None:
        return dict(result,reason="external_market_not_supplied")
    try:
        if (bundle.get("schema_version")!=1 or bundle.get("authorized_private_use") is not True
            or bundle.get("base_date")!=day or bundle.get("strategy_day")!=next_day):
            raise ValueError("bundle date, schema or permission mismatch")
        generated=aware(bundle["generated_at"])
        if not cutoff<=generated<=as_of:
            raise ValueError("bundle not available")
        rows=bundle["components"]
        if set(rows)!=set(COMPONENTS):
            raise ValueError("six external components required")
        schedule=_us_sessions(calendar,cutoff)
        for k,row in rows.items():
            _source(row,cutoff,generated)
            if row["base_date"]!=day:
                raise ValueError("external base date mismatch")
            if k=="nikkei_overnight_return":
                d=date.fromisoformat(day);target=date.fromisoformat(next_day)
                if target-d!=timedelta(days=1) and not (d.weekday()==4 and target-d==timedelta(days=3)):
                    raise ValueError("unsupported OSE holiday gap")
                if (row["product"]!="OSE_NIKKEI_225_FUTURES_LARGE"
                    or row.get("contract_id_verified") is not True
                    or not re.fullmatch(r"(?:\d{4}-(?:03|06|09|12)|\d{9})",row["contract_id"])
                    or row["comparison_contract_id"]!=row["contract_id"]
                    or row["session_date"]!=next_day or row["comparison_session_date"]!=day
                    or aware(row["close_at"])!=aware((d+timedelta(days=1)).isoformat()+"T06:00:00+09:00")
                    or aware(row["comparison_close_at"])!=aware(day+"T15:45:00+09:00")):
                    raise ValueError("wrong OSE close or contract")
            else:
                offset=timedelta(minutes=15 if k=="vix" else 0)
                completed=[(d,t+offset) for d,t in schedule if t+offset<=cutoff]
                if len(completed)<2:
                    raise ValueError("missing completed US sessions")
                (prev,prev_close),(cur,cur_close)=completed[-2:]
                if (row["symbol"]!=COMPONENTS[k][1] or row["session_date"]!=cur.isoformat()
                    or aware(row["close_at"])!=cur_close):
                    raise ValueError("wrong US index or latest close")
                if k!="vix" and (row["comparison_session_date"]!=prev.isoformat()
                    or aware(row["comparison_close_at"])!=prev_close):
                    raise ValueError("wrong US comparison close")
        scored=score_external(rows)
        external=scored["external_score_6"]
        total=Decimal(internal)+Decimal(str(external))
        derived=round(total*Decimal(10)/Decimal(15),1)
        return dict(result,status="verified_private_supplement",reason=None,
            external_score_6=external,market_score_15=float(total),market_score_10=float(derived),
            external_breakdown={k:{"score":r["score"],"weight":r["weight"]} for k,r in scored["external_components"].items()},
            external_generated_at=bundle["generated_at"],source_authentication="caller_must_verify_sources_and_calendar")
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError,OverflowError):
        return dict(result,reason="external_market_validation_failed")

def apply_market_credit_overlay(snapshot,credit_bundle,market_bundle,xtks_sessions,xnys_calendar,expected_base_date,as_of,expected_source_ref):
    as_of=aware(as_of) if isinstance(as_of,str) else as_of
    out=apply_overlay(snapshot,credit_bundle,xtks_sessions,expected_base_date,as_of,expected_source_ref)
    market=verify_market(snapshot,market_bundle,xnys_calendar,expected_base_date,out["strategy_day"],as_of)
    score=market["market_score_10"]
    for row in out["results"]:
        if row["status"]!="verified_overlay":
            continue
        actions=Counter()
        try:
            if score is not None and row["alternatives"]:
                new=[]
                for alt in row["alternatives"]:
                    ev=alt["evaluation"];known=ev["components"]["market"]
                    if ev.get("cap_reasons")==["unverified_strategy_inputs"]:
                        actions["unverified_source"]+=1;new.append(alt);continue
                    if known is not None:
                        if known!=score:
                            raise ValueError("existing market score conflict")
                        actions["market_already_evaluated"]+=1;new.append(alt);continue
                    parts=dict(ev["components"],market=score)
                    updated=finalize_v6(alt["plan"],ev["chart_breakdown"],parts,ev["credit_evaluation"],
                        ev["cap_reasons"],ev["score_cap"],ev["screen_contract"],ev["order_breakdown"])
                    if any(updated["components"][k]!=v for k,v in parts.items()):
                        raise ValueError("unexpected component mutation")
                    if updated["rank"] in ("S","A","B") and updated["entry_decision"]!="eligible":
                        raise ValueError("market would contradict entry gate")
                    new.append(dict(alt,evaluation=updated));actions["market_added"]+=1
                best=max(new,key=_entry_key)
                row.update(best,alternatives=new)
            else:
                actions["market_unavailable" if score is None else "no_matched_strategy"]+=1
            row["market_actions"]=dict(actions)
            row["live_entry_eligible"]=out["mode"]=="pre_open_paper_trial" and row["evaluation"]["entry_decision"]=="eligible"
        except (KeyError,TypeError,ValueError,ArithmeticError):
            code,name=row["code"],row.get("name")
            row.clear();row.update(code=code,name=name,status="unverified_market_replay",evaluation=None,
                                  live_entry_eligible=False,official_publication_allowed=False)
    def key(row):
        e=row.get("evaluation") or {}
        return (row["live_entry_eligible"],e.get("score") is not None,e.get("max_score") or 0,
            e["score"] if e.get("score") is not None else e["raw_score"] if e.get("raw_score") is not None else -1)
    out["results"].sort(key=key,reverse=True)
    out.update(model="chat_market_credit_overlay_v1",market_evaluation=market,
        unverified_count=sum(r["status"]!="verified_overlay" for r in out["results"]),
        complete_evaluations=sum((r.get("evaluation") or {}).get("score") is not None for r in out["results"]),
        entry_eligible=sum(r["live_entry_eligible"] for r in out["results"]))
    return out

if __name__=="__main__":
    import argparse,json
    from pathlib import Path
    p=argparse.ArgumentParser(description=__doc__)
    for flag in ("snapshot","xtks-calendar","expected-base-date","expected-source-ref","as-of"):
        p.add_argument("--"+flag,required=True)
    for flag in ("credit","market","xnys-calendar"):
        p.add_argument("--"+flag)
    a=p.parse_args()
    def load(path): return json.loads(Path(path).read_text(encoding="utf8")) if path else None
    print(json.dumps(apply_market_credit_overlay(load(a.snapshot),load(a.credit),load(a.market),
         load(a.xtks_calendar),load(a.xnys_calendar),a.expected_base_date,a.as_of,a.expected_source_ref),
         ensure_ascii=False,allow_nan=False))
