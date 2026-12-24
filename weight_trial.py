"""Research-only prospective v6 weight comparison; no production updates.

Read only genuinely pre-open frozen private plan snapshots and verified
OHLCV at completed horizons. No reconstruction of missing components.
All variants preserve screening, directions, chart/price gates and caps.
Chart 30 and credit 5 are held fixed pending explicit approval to change.
"""
from collections import Counter, defaultdict
from datetime import datetime, date
import hashlib
import json
import math
from pathlib import Path
import re
import statistics

from order_optimizer import V6_MODEL,V6_WEIGHTS,SCREEN_RULES,LABELS,number,order_score_30
from phase_one import outcome,strategy_stats,HORIZONS,STRATEGY_TARGETS

MODEL="prospective_weight_walkforward_v1"
PRIMARY_HORIZON=3
PRIMARY_TARGET="target1"
TRAIN_SESSIONS=20
TEST_SESSIONS=5
MIN_RESOLVED=30
MIN_RESOLVED_SESSIONS=5
WEIGHT_VARIANTS={"baseline":dict(V6_WEIGHTS)}
for a,b in (("sector","order_fit"),("order_fit","sector"),("sector","market"),
            ("market","sector"),("order_fit","market"),("market","order_fit")):
    WEIGHT_VARIANTS[f"{a}_to_{b}_5"]=dict(V6_WEIGHTS,
        **{a:V6_WEIGHTS[a]-5,b:V6_WEIGHTS[b]+5})


def aware(s):
    dt=datetime.fromisoformat(s) if isinstance(s,str) else s
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("timezone required")
    return dt


def calendar(sessions):
    if (not isinstance(sessions,list) or not sessions or sessions!=sorted(set(sessions))
        or any(date.fromisoformat(d).isoformat()!=d for d in sessions)):
        raise ValueError("verified ordered XTKS calendar required")
    return sessions


def digest(payload):
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":"),
        ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def band(score):
    return next(l for c,l in zip((90,80,70,60,50,0),LABELS) if score>=c)


def decide(parts,cap,variant):
    weights=WEIGHT_VARIANTS[variant]
    if (set(parts)!=set(V6_WEIGHTS) or any(not number(v) or not 0<=v<=V6_WEIGHTS[k] for k,v in parts.items())
        or not number(cap) or not 70<=cap<=100):
        raise ValueError("unverified complete inputs or hard cap")
    raw=round(sum(parts[k]/V6_WEIGHTS[k]*weights[k] for k in weights),1)
    score=min(raw,cap);rank=band(score)
    return dict(score=score,rank=rank,eligible=rank in ("S","A","B"))


def validate_plan(frozen,sessions):
    calendar(sessions)
    day=frozen["strategy_day"];base=frozen["base_date"];i=sessions.index(day)
    if (i<1 or sessions[i-1]!=base or frozen.get("mode") not in ("evening","morning")
        or not re.fullmatch(r"[0-9a-f]{40}",frozen.get("source_sha") or "")
        or not aware(base+"T15:30:00+09:00")<=aware(frozen["created_at"])<aware(day+"T09:00:00+09:00")):
        raise ValueError("not a verified pre-open private plan")
    return i


def candidate(row,alt,base):
    """Return independently verified complete reference opportunity or
    explicit exclusion. Low current rank is NOT a hard-gate rejection.
    """
    ev=alt["evaluation"];plan=alt["plan"];strategy=alt["strategy"]
    if (ev.get("model")!=V6_MODEL or ev.get("official_publication_allowed") is not False
        or ev.get("weights")!=V6_WEIGHTS or row.get("official_publication_allowed") is not False
        or ev.get("screen_contract",{}).get("matched") is not True):
        return None,"unverified_model_or_screen"
    parts=ev.get("components")
    if (not isinstance(parts,dict) or set(parts)!=set(V6_WEIGHTS)
        or any(v is not None and (not number(v) or not 0<=v<=V6_WEIGHTS[k]) for k,v in parts.items())):
        return None,"invalid_components"
    missing=[k for k,v in parts.items() if v is None]
    if missing:
        return None,"missing:"+",".join(sorted(missing))
    if ev.get("missing_components")!=[] or ev.get("max_score")!=100:
        return None,"inconsistent_coverage"
    reasons=ev.get("cap_reasons",[]);tr=row.get("trend_summary") or {}
    if (tr.get("base_date")!=base or tr.get("stock_ma25_direction") not in ("up","flat","down")
        or tr.get("sector_ma25_direction") not in ("up","flat","down")
        or tr.get("sector_direction_status") not in ("verified","estimated")
        or tr["stock_ma25_direction"]==tr["sector_ma25_direction"]=="down"
        or not isinstance(reasons,list) or any(k in reasons for k in ("trend_unconfirmed","strategy_negated",
                    "both_ma25_down","order_not_eligible","screen_contract_not_matched","unverified_strategy_inputs"))):
        return None,"direction_or_strategy_gate"
    cap=ev.get("score_cap");chart=ev.get("chart_breakdown") or {};cr=ev.get("credit_evaluation") or {}
    if (not number(cap) or not 70<=cap<=100 or chart.get("entry_confirmed") is not True
        or chart.get("score")!=parts["chart"]):
        return None,"chart_or_cap_gate"
    if (tr["sector_direction_status"]=="estimated" or "quality_warning_or_estimated_sector" in reasons) and cap>79.9:
        return None,"inconsistent_quality_cap"
    if (plan.get("order")!="paper" or (fit:=order_score_30(plan)) is None
        or fit!=ev.get("order_breakdown") or fit["score"]!=parts["order_fit"]
        or (plan["atr_ratio"]<1 and cap>89.9)):
        return None,"price_gate"
    if cr.get("status")!="verified_authorized_input" or cr.get("score")!=parts["credit"]:
        return None,"unverified_credit"
    baseline=decide(parts,cap,"baseline")
    if (ev.get("raw_score")!=round(sum(parts.values()),1) or ev.get("score")!=baseline["score"]
        or ev.get("rank")!=baseline["rank"] or ev.get("entry_decision")!=("eligible" if baseline["eligible"] else "skip")):
        return None,"inconsistent_frozen_score"
    if not number(row.get("close"),True):
        return None,"base_close_missing"
    return dict(code=row["code"],strategy=strategy,base_close=row["close"],components=parts,
        score_cap=cap,plan={k:plan[k] for k in ("buy","stop","target1","target2")},
        decisions={v:decide(parts,cap,v) for v in WEIGHT_VARIANTS}),None


def valid_bar(b):
    return (isinstance(b,(list,tuple)) and len(b)==5 and all(number(v,True) for v in b[:4])
        and b[2]<=min(b[0],b[3])<=max(b[0],b[3])<=b[1] and number(b[4],True))


def review(frozen,bars,sessions,horizon,now,prior=None):
    i=validate_plan(frozen,sessions)
    if horizon not in HORIZONS:
        raise ValueError("invalid horizon")
    days=sessions[i:i+horizon]
    if len(days)!=horizon or aware(now)<aware(days[-1]+"T15:30:00+09:00"):
        raise ValueError("horizon not completed")
    excluded=Counter();rows=[];codes=set()
    for row in frozen.get("v3_rows",[]):
        code=row["code"]
        if code in codes or not re.fullmatch("[0-9A-Z]{4}",code):
            raise ValueError("duplicate or invalid snapshot code")
        codes.add(code);result=row.get("v6_result") or {}
        alts=result.get("alternatives",[])
        keys=[a["strategy"] for a in alts]
        if len(set(keys))!=len(keys) or set(keys)!=set(result.get("matched_strategies",[])) or any(k not in SCREEN_RULES for k in keys):
            raise ValueError("inconsistent frozen strategy list")
        if not keys:
            excluded["no_matched_v6_strategy"]+=1
        for alt in alts:
            item,reason=candidate(row,alt,frozen["base_date"])
            if reason:
                excluded[reason]+=1;continue
            hist=bars.get(code,{});b=hist.get(frozen["base_date"])
            series=[hist.get(d) if valid_bar(hist.get(d)) else None for d in days]
            item["outcomes"]={}
            item["planned_rr"]={t:(item["plan"][t]-item["plan"]["buy"])/(item["plan"]["buy"]-item["plan"]["stop"]) for t in STRATEGY_TARGETS}
            for t in STRATEGY_TARGETS:
                event=outcome(item["plan"],series,t) if valid_bar(b) and abs(b[3]-item["base_close"])<=.001 else {"state":"missing"}
                if "return_pct" in event:
                    event["r_multiple"]=round((event["exit"]-event["entry"])/(event["entry"]-item["plan"]["stop"]),4)
                item["outcomes"][t]=event
            rows.append(item)
    result=dict(model=MODEL,official_publication_allowed=False,source_sha=frozen["source_sha"],
        freeze_digest=digest(frozen),strategy_day=frozen["strategy_day"],end_date=days[-1],sessions=horizon,
        excluded=dict(excluded),source_stock_count=len(codes),rows=rows,variants=WEIGHT_VARIANTS)
    if prior is not None:
        if {k:v for k,v in prior.items() if k not in ("rows","pending")}!={k:v for k,v in result.items() if k!="rows"}:
            raise ValueError("prior review identity changed")
        old={(r["code"],r["strategy"]):r for r in prior["rows"]}
        if len(old)!=len(prior["rows"]) or set(old)!={(r["code"],r["strategy"]) for r in rows}:
            raise ValueError("prior review cohort changed")
        for r in rows:
            before=old[(r["code"],r["strategy"])]
            if {k:v for k,v in before.items() if k!="outcomes"}!={k:v for k,v in r.items() if k!="outcomes"}:
                raise ValueError("prior frozen inputs changed")
            for t,e in before["outcomes"].items():
                if e["state"]!="missing":
                    r["outcomes"][t]=e
    return dict(result,pending=any(e["state"]=="missing" for r in rows for e in r["outcomes"].values()))


def trade_return(row,variant,target):
    if not row["decisions"][variant]["eligible"]:
        return 0
    e=row.get("outcomes",{}).get(target,{})
    if e.get("state") in ("unfilled","gap_below_stop"):
        return 0
    return e.get("return_pct") if e.get("state") in ("stop","target","mark") else None


def compare(records,target,variants):
    # Common observable opportunity denominator; any entered arm with
    # unknown/ambiguous outcome removes that opportunity from all arms.
    common=[(d,r) for d,r in records if all(trade_return(r,v,target) is not None for v in variants)]
    out={}
    for v in variants:
        placed=[(d,r) for d,r in common if r["decisions"][v]["eligible"]]
        stats=strategy_stats([r for _,r in placed],target)
        returns=[trade_return(r,v,target) for _,r in common]
        resolved_dates={d for d,r in placed if r["outcomes"][target]["state"] in ("target","stop","mark")
                        and "return_pct" in r["outcomes"][target]}
        out[v]=dict(orders=len(placed),resolved=stats["resolved"],resolved_sessions=len(resolved_dates),
            win_pct=stats["win_pct"],fill_pct=stats["fill_pct"],expectancy_pct=stats["expectancy_pct"],
            opportunity_expectancy_pct=round(statistics.mean(returns),4) if returns else None,
            ready=stats["resolved"]>=MIN_RESOLVED and len(resolved_dates)>=MIN_RESOLVED_SESSIONS)
    return dict(opportunities=len(records),common_observed=len(common),unknown=len(records)-len(common),variants=out)


def walk_forward(reviews,sessions,as_of):
    """Fixed 3-day/target1 research objective. All training outcomes end
    strictly before each holdout block begins; never pick using test outcomes."""
    calendar(sessions)
    if as_of not in sessions:
        raise ValueError("as_of must be completed XTKS session")
    seen=set();primary=[];excluded=Counter();future=0
    for rev in reviews:
        day=rev["strategy_day"];n=rev["sessions"];end=rev["end_date"]
        if (rev.get("model")!=MODEL or rev.get("official_publication_allowed") is not False
            or rev.get("variants")!=WEIGHT_VARIANTS or n not in HORIZONS or day not in sessions
            or sessions.index(day)+n>len(sessions) or end!=sessions[sessions.index(day)+n-1]
            or (day,n) in seen):
            raise ValueError("wrong or duplicate prospective review")
        seen.add((day,n))
        if end>as_of:
            future+=1;continue
        if n==PRIMARY_HORIZON:
            keys=set()
            for r in rev["rows"]:
                k=(r["code"],r["strategy"])
                if k in keys or k[1] not in SCREEN_RULES or r["decisions"]!={v:decide(r["components"],r["score_cap"],v) for v in WEIGHT_VARIANTS}:
                    raise ValueError("modified or duplicate review candidate")
                keys.add(k)
            primary.append(rev);excluded.update(rev["excluded"])
    primary.sort(key=lambda r:r["strategy_day"])
    folds=[]
    if primary:
        start=sessions.index(primary[0]["strategy_day"]);end_index=sessions.index(as_of)
        for i in range(start+TRAIN_SESSIONS,end_index+1,TEST_SESSIONS):
            test_days=sessions[i:i+TEST_SESSIONS]
            # Wait until every session in the fixed test block has matured.
            if len(test_days)<TEST_SESSIONS or i+TEST_SESSIONS-1+PRIMARY_HORIZON-1>end_index:
                break
            train=[r for r in primary if r["end_date"]<test_days[0]]
            test=[r for r in primary if r["strategy_day"] in test_days]
            for strategy in SCREEN_RULES:
                tr=[(r["strategy_day"],x) for r in train for x in r["rows"] if x["strategy"]==strategy]
                te=[(r["strategy_day"],x) for r in test for x in r["rows"] if x["strategy"]==strategy]
                train_stats=compare(tr,PRIMARY_TARGET,list(WEIGHT_VARIANTS))
                stats=train_stats["variants"]
                ready=stats["baseline"]["ready"]
                candidates=[v for v in WEIGHT_VARIANTS if ready and stats[v]["ready"] and stats[v]["opportunity_expectancy_pct"] is not None]
                chosen=max(candidates,key=lambda v:stats[v]["opportunity_expectancy_pct"]) if candidates else None
                test_stats=compare(te,PRIMARY_TARGET,["baseline",chosen] if chosen and chosen!="baseline" else ["baseline"]) if chosen else None
                folds.append(dict(strategy=strategy,train_end=max((r["end_date"] for r in train),default=None),
                    train_review_days=len(train),test_start=test_days[0],test_end=test_days[-1],test_review_days=len(test),
                    chosen=chosen,status="train_selected_research_only" if chosen else "insufficient_training_sample",
                    train=train_stats,test=test_stats))
    return dict(model=MODEL,official_publication_allowed=False,as_of=as_of,variants=WEIGHT_VARIANTS,
        primary_horizon=PRIMARY_HORIZON,primary_target=PRIMARY_TARGET,train_sessions=TRAIN_SESSIONS,test_sessions=TEST_SESSIONS,
        min_resolved=MIN_RESOLVED,min_resolved_sessions=MIN_RESOLVED_SESSIONS,completed_primary_reviews=len(primary),
        future_reviews_excluded=future,excluded=dict(excluded),folds=folds,
        status="no_completed_holdout_blocks" if not folds else "research_only",
        scope="independent_strategy_same_frozen_price_plan_not_portfolio",
        costs="gross_before_fees_taxes_slippage",policy="no automatic promotion or weight changes")


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    a=sub.add_parser("review")
    for f in ("frozen","bars","calendar","out"): a.add_argument("--"+f,required=True)
    a.add_argument("--horizon",type=int,choices=HORIZONS,required=True);a.add_argument("--prior")
    a.add_argument("--allow-private-derived-storage",action="store_true",required=True)
    b=sub.add_parser("walk-forward");b.add_argument("--calendar",required=True);b.add_argument("--as-of",required=True);b.add_argument("reviews",nargs="*")
    args=parser.parse_args()
    read=lambda f:json.loads(Path(f).read_text(encoding="utf8"))
    sessions=read(args.calendar)
    if args.action=="review":
        from zoneinfo import ZoneInfo
        result=review(read(args.frozen),read(args.bars),sessions,args.horizon,datetime.now(ZoneInfo("Asia/Tokyo")),read(args.prior) if args.prior else None)
        with Path(args.out).open("x",encoding="utf8") as file:json.dump(result,file,ensure_ascii=False,allow_nan=False)
    else:
        print(json.dumps(walk_forward([read(f) for f in args.reviews],sessions,args.as_of),ensure_ascii=False,allow_nan=False))
