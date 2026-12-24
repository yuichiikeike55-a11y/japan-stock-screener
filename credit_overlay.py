"""On-demand *private* supplement of already-frozen strategy v6 results.
No network, scraping, broker access, secrets or production writes.
Caller must obtain the source JSON from the verified private repository,
and provide a verified exchange calendar and authorized credit data.
"""
from collections import Counter
from copy import deepcopy
from datetime import date, datetime
from zoneinfo import ZoneInfo
import re

from order_optimizer import (
    V6_MODEL,V6_WEIGHTS,SCREEN_RULES,authorized_credit_scores,unavailable_credit,
    finalize_v6,number,order_score_30,
)

OVERLAY_MODEL="chat_credit_overlay_v1"
JST=ZoneInfo("Asia/Tokyo")
FREQUENCIES=("daily","weekly")
COMPARE_FIELDS=("score","raw_score","max_score","rank","entry_decision","missing_components","components")


def _aware(text):
    dt=datetime.fromisoformat(text)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("timezone required")
    return dt


def _calendar(sessions,base_date):
    if (not isinstance(sessions,list) or len(sessions)!=len(set(sessions))
            or sessions!=sorted(sessions)
            or any(date.fromisoformat(d).isoformat()!=d for d in sessions)
            or base_date not in sessions or sessions.index(base_date)+1==len(sessions)):
        raise ValueError("verified XTKS calendar with next session required")
    return sessions[sessions.index(base_date)+1]


def _credit_inputs(bundle, codes, base_date, sessions, as_of):
    """Both frequencies accepted independently, daily takes precedence.
    Same-period conflicting totals fail closed; weekly never adds points."""
    valid={};statuses={};raw_rows={}
    for frequency in FREQUENCIES:
        payload=bundle.get(frequency) if isinstance(bundle,dict) else None
        if payload is None:
            valid[frequency]={};statuses[frequency]="not_supplied";raw_rows[frequency]={};continue
        if (not isinstance(payload,dict) or payload.get("balance_definition")!="exchange_total_margin_shares"
            or payload.get("unit")!="shares" or not isinstance(payload.get("source_name"),str)
            or not payload["source_name"].strip() or len(payload["source_name"])>200 or not isinstance(payload.get("rows"),list)
            or any(not isinstance(r,dict) or r.get("frequency")!=frequency or not isinstance(r.get("code"),str)
                   or r["code"] not in codes or r.get("comparable_share_basis") is not True for r in payload["rows"])):
            valid[frequency]={};statuses[frequency]="invalid_scope_definition_or_unit";raw_rows[frequency]={};continue
        valid[frequency],statuses[frequency]=authorized_credit_scores(payload,base_date,sessions,as_of)
        raw_rows[frequency]={r["code"]:r for r in payload["rows"]}
        for code,credit in valid[frequency].items():
            if credit.get("status")=="verified_authorized_input":
                original=raw_rows[frequency][code]
                credit.update(source_name=payload["source_name"],
                              published_at=original["published_at"],previous_published_at=original["previous_published_at"])
    result={}
    for code in codes:
        d=valid["daily"].get(code);w=valid["weekly"].get(code)
        def verified(v):
            return isinstance(v,dict) and v.get("status")=="verified_authorized_input"
        has_d,has_w=verified(d),verified(w)
        state={f:valid[f].get(code) or unavailable_credit(
            "no_record_for_code" if statuses[f]=="authorized_input_validated" else statuses[f]) for f in FREQUENCIES}
        # Only compare raw figures inside this process. They are never returned.
        if has_d and has_w and d["current_date"]==w["current_date"] and any(
            raw_rows["daily"][code][k]!=raw_rows["weekly"][code][k] for k in ("buy_current","sell_current")):
            selected=unavailable_credit("same_asof_credit_totals_conflict")
        elif has_d:
            selected=dict(d)
        elif has_w:
            selected=dict(w)
        else:
            selected=unavailable_credit("no_verified_authorized_period")
        result[code]=(selected, state)
    return result,statuses


def _check_frozen(ev,plan):
    if (not isinstance(ev,dict) or ev.get("model")!=V6_MODEL
            or ev.get("weights")!=V6_WEIGHTS or ev.get("official_publication_allowed") is not False):
        raise ValueError("wrong frozen model")
    components=ev["components"]
    if set(components)!=set(V6_WEIGHTS) or any(v is not None and (not number(v) or not 0<=v<=V6_WEIGHTS[k])
                                               for k,v in components.items()):
        raise ValueError("invalid frozen components")
    cap=ev["score_cap"]
    if cap is not None and (not number(cap) or not 0<=cap<=100):
        raise ValueError("invalid frozen cap")
    chart=ev["chart_breakdown"]
    if (chart is None)!=(components["chart"] is None):
        raise ValueError("invalid frozen chart")
    if chart is not None and (chart.get("score")!=components["chart"] or not isinstance(chart.get("entry_confirmed"),bool)):
        raise ValueError("inconsistent chart")
    # A price plan or score cap must not be bypassed by adding credit.
    if components["order_fit"] is not None:
        actual=order_score_30(plan)
        if actual!=ev["order_breakdown"] or actual is None or actual["score"]!=components["order_fit"]:
            raise ValueError("inconsistent frozen order")
    elif plan.get("order")=="paper":
        raise ValueError("unverified paper order")
    if cap is None and (ev.get("score") is not None or ev.get("rank") is not None):
        raise ValueError("unverified frozen final score")
    if (chart and not chart["entry_confirmed"] or (components["order_fit"] is not None and plan.get("order")!="paper")) and cap is not None and cap>=70:
        raise ValueError("cap must prevent ineligible high grade")


def _merge_candidate(alt,credit):
    ev=alt["evaluation"];plan=alt["plan"]
    # An all-missing v6 error state remains a nonrated observation.
    if (ev.get("cap_reasons")==["unverified_strategy_inputs"] and ev.get("max_score")==0
        and ev.get("score") is None and ev.get("rank") is None and ev.get("entry_decision")=="skip"
        and ev.get("model")==V6_MODEL and ev.get("weights")==V6_WEIGHTS
        and ev.get("official_publication_allowed") is False
        and ev.get("components")=={k:None for k in V6_WEIGHTS}):
        return deepcopy(alt),"unverified_source"
    _check_frozen(ev,plan)
    def compute(cr):
        return finalize_v6(plan,ev["chart_breakdown"],ev["components"],cr,ev["cap_reasons"],
                           ev["score_cap"],ev["screen_contract"],ev["order_breakdown"])
    original=compute(ev["credit_evaluation"])
    if any(original[k]!=ev.get(k) for k in COMPARE_FIELDS):
        raise ValueError("frozen source failed exact v6 replay")
    if ev["components"]["credit"] is not None:
        # A previously evaluated credit block may not be added twice or silently replaced.
        return deepcopy(alt),"credit_already_evaluated"
    if credit.get("status")!="verified_authorized_input":
        return deepcopy(alt),"credit_unavailable"
    updated=compute(credit)
    if updated["rank"] in ("S","A","B") and updated["entry_decision"]!="eligible":
        raise ValueError("credit would contradict entry gate")
    return dict(strategy=alt["strategy"],plan=deepcopy(plan),evaluation=updated),"credit_added"


def _entry_key(alt):
    e=alt["evaluation"]
    return (e["entry_decision"]=="eligible",e["score"] is not None,e["max_score"],
            e["score"] if e["score"] is not None else e["raw_score"] if e["raw_score"] is not None else -1)


def apply_overlay(snapshot,credit_bundle,sessions,expected_base_date,as_of,expected_source_ref):
    """Read-only result; source_ref must identify the caller's trusted source.
    Output after next session open is diagnostic, not a frozen pre-open order."""
    day=expected_base_date
    next_session=_calendar(sessions,day)
    as_of=_aware(as_of) if isinstance(as_of,str) else as_of
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("timezone required")
    if (snapshot.get("model")!=V6_MODEL or snapshot.get("weights")!=V6_WEIGHTS
            or snapshot.get("evaluation_status")!="paper_trial" or snapshot.get("official_publication_allowed") is not False
            or snapshot.get("base_date")!=day or not re.fullmatch(r"[0-9a-f]{40}",expected_source_ref or "")
            or snapshot.get("source_ref")!=expected_source_ref):
        raise ValueError("wrong or stale source snapshot")
    generated=_aware(snapshot["generated_at"])
    if generated>as_of or generated<datetime.fromisoformat(day+"T15:30:00+09:00"):
        raise ValueError("source not yet available or pre-close")
    before_open=as_of<datetime.fromisoformat(next_session+"T09:00:00+09:00")
    rows=snapshot["results"];codes=[r["code"] for r in rows]
    if len(set(codes))!=len(codes) or len(rows)!=snapshot["unique_stock_count"]:
        raise ValueError("duplicate or incomplete candidates")
    if any(not re.fullmatch(r"[0-9A-Z]{4}",code) for code in codes):
        raise ValueError("invalid stock code")
    credit_by_code,state=_credit_inputs(credit_bundle,set(codes),day,sessions,as_of)
    result=[]
    for row in rows:
        code=row["code"]
        selected,period_diagnostics=credit_by_code[code]
        try:
            if row.get("official_publication_allowed") is not False:
                raise ValueError("source row not paper trial")
            matching=row["matched_strategies"];alternatives=row["alternatives"]
            keys=[a["strategy"] for a in alternatives]
            if len(set(keys))!=len(keys) or set(keys)!=set(matching) or not all(k in SCREEN_RULES for k in keys):
                raise ValueError("invalid matched strategy list")
            if alternatives:
                prior_top=dict(strategy=row["strategy"],plan=row["plan"],evaluation=row["evaluation"])
                if max(alternatives,key=_entry_key)!=prior_top:
                    raise ValueError("inconsistent source primary strategy")
                for alt in alternatives:
                    if alt["evaluation"].get("screen_contract",{}).get("matched") is not True:
                        raise ValueError("strategy not matched in source")
                new=[_merge_candidate(alt,selected) for alt in alternatives]
                best=max((a for a,_ in new),key=_entry_key)
                actions=Counter(k for _,k in new)
                updated=best["evaluation"]
                chosen=best["strategy"];plan=best["plan"]
                overlays=[a for a,_ in new]
            else:
                if (row["evaluation"]["entry_decision"]=="eligible" or row["evaluation"].get("score") is not None
                    or row["evaluation"].get("rank") is not None or row["plan"].get("order")=="paper"):
                    raise ValueError("rated or eligible without strategy")
                updated=deepcopy(row["evaluation"]);chosen=row["strategy"];plan=deepcopy(row["plan"]);overlays=[]
                actions=Counter({"no_matched_strategy":1})
            result.append(dict(code=code,name=row.get("name"),original_strategy=row["strategy"],strategy=chosen,
                plan=plan,evaluation=updated,alternatives=overlays,credit_actions=dict(actions),
                before=dict(strategy=row["strategy"],score=row["evaluation"]["score"],rank=row["evaluation"]["rank"],
                            raw_score=row["evaluation"]["raw_score"],max_score=row["evaluation"]["max_score"],
                            entry_decision=row["evaluation"]["entry_decision"]),
                period_diagnostics=period_diagnostics,live_entry_eligible=before_open and updated["entry_decision"]=="eligible",
                official_publication_allowed=False,status="verified_overlay"))
        except (KeyError,TypeError,ValueError,OverflowError):
            # Do not show a rating or buy signal for a suspect frozen result.
            result.append(dict(code=code,name=row.get("name"),status="unverified_frozen_input",
                               evaluation=None,live_entry_eligible=False,official_publication_allowed=False))
    def key(row):
        e=row.get("evaluation") or {}
        return (row["live_entry_eligible"],e.get("score") is not None,e.get("max_score") or 0,
                e["score"] if e.get("score") is not None else e["raw_score"] if e.get("raw_score") is not None else -1)
    result.sort(key=key,reverse=True)
    return dict(model=OVERLAY_MODEL,source_model=V6_MODEL,source_ref=snapshot["source_ref"],base_date=day,
        source_generated_at=snapshot["generated_at"],evaluated_at=as_of.isoformat(),strategy_day=next_session,
        mode="pre_open_paper_trial" if before_open else "after_open_reference",
        source_ranking_status=snapshot.get("source_ranking_status"),weights=V6_WEIGHTS,
        source_authentication="caller_must_verify_private_repository_and_ref",
        decision_policy="after_open_reference_is_not_live_entry",
        official_publication_allowed=False,
        frequency_policy="daily_first_weekly_fallback_no_double_points",
        credit_input_status=state,unique_stock_count=len(result),
        unverified_count=sum(r["status"]=="unverified_frozen_input" for r in result),
        complete_evaluations=sum((r.get("evaluation") or {}).get("score") is not None for r in result),
        entry_eligible=sum(r["live_entry_eligible"] for r in result),results=result)

if __name__=="__main__":
    import argparse,json
    from pathlib import Path
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot",required=True,help="Verified private v6 JSON")
    parser.add_argument("--credit",help="Authorized private daily/weekly bundle; omit for missing-credit dry run")
    parser.add_argument("--calendar",required=True,help="Verified XTKS sessions JSON array")
    parser.add_argument("--expected-base-date",required=True)
    parser.add_argument("--expected-source-ref",required=True,help="Verified run's source commit, not a guessed ref")
    parser.add_argument("--as-of",required=True,help="Timezone-aware decision timestamp")
    args=parser.parse_args()
    def load(path): return json.loads(Path(path).read_text(encoding="utf8"))
    result=apply_overlay(load(args.snapshot),load(args.credit) if args.credit else None,load(args.calendar),
                         args.expected_base_date,args.as_of,args.expected_source_ref)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))
