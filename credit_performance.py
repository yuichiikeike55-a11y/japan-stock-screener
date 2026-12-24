"""Private, prospective paired credit-score trial. No broker/network access.

Freeze at actual pre-open decision time, not from retrospective credit values.
Both arms use an identical frozen strategy, price plan, caps and eligibility
gates. The research-only control rescales the complete noncredit 95 points
to 100. This is NOT the operational missing-credit score or official rating.
Only derived points/timestamps are retained; caller must have storage rights.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
import statistics
from pathlib import Path

from credit_overlay import apply_overlay, _aware, _calendar, JST
from order_optimizer import V6_WEIGHTS, SCREEN_RULES, LABELS, number
from phase_one import outcome, strategy_stats, HORIZONS, STRATEGY_TARGETS

MODEL = "credit_paired_trial_v1"
ARMS = ("without_credit", "with_credit")
MAX_BASE = sum(v for k,v in V6_WEIGHTS.items() if k!="credit")


def digest(data):
    return sha256(json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=False,
                             allow_nan=False).encode()).hexdigest()


def _control(ev, plan):
    base=sum(v for k,v in ev["components"].items() if k!="credit")
    # Apply the SAME absolute rank cap after normalization; never round
    # a below-threshold score up across a rank boundary.
    score=min(base/MAX_BASE*100,ev["score_cap"])
    rank=next(l for cutoff,l in zip((90,80,70,60,50,0),LABELS) if score>=cutoff)
    eligible=rank in ("S","A","B") and ev["chart_breakdown"]["entry_confirmed"] and plan["order"]=="paper"
    return dict(score=score,rank=rank,eligible=eligible)


def freeze(snapshot, credit, sessions, base_date, now, source_ref):
    now=_aware(now) if isinstance(now,str) else now
    overlay=apply_overlay(snapshot,credit,sessions,base_date,now,source_ref)
    if overlay["mode"]!="pre_open_paper_trial":
        raise ValueError("cannot freeze after session open")
    source={r["code"]:r for r in snapshot["results"]}
    rows=[];excluded=Counter()
    for row in overlay["results"]:
        if row["status"]!="verified_overlay":
            excluded["unverified_source_stock"]+=1
            continue
        old=source[row["code"]]
        original={a["strategy"]:a for a in old["alternatives"]}
        if not row["alternatives"]:
            excluded["no_matched_strategy"]+=1
        for alt in row["alternatives"]:
            strategy=alt["strategy"];ev=alt["evaluation"];plan=alt["plan"]
            if original[strategy]["plan"]!=plan:
                raise ValueError("price plan changed")
            # Previously evaluated credit is not admitted in v1: this path
            # requires the overlay's separately verified publication times.
            if original[strategy]["evaluation"]["components"]["credit"] is not None:
                excluded["credit_previously_evaluated"]+=1;continue
            if ev["components"]["credit"] is None:
                excluded["missing_verified_credit"]+=1;continue
            if ev["score"] is None or ev["rank"] is None or ev["max_score"]!=100:
                excluded["incomplete_noncredit_or_direction"]+=1;continue
            if not number(old.get("close"),True):
                excluded["missing_base_close"]+=1;continue
            cr=ev["credit_evaluation"]
            if (cr.get("status")!="verified_authorized_input" or
                    _aware(cr["published_at"])>now or _aware(cr["previous_published_at"])>now):
                raise ValueError("unverified credit publication")
            before=_control(ev,plan)
            after=dict(score=ev["score"],rank=ev["rank"],eligible=ev["entry_decision"]=="eligible")
            if any(x["eligible"]!=(x["rank"] in ("S","A","B")) for x in (before,after)):
                raise ValueError("rank/order gate contradiction")
            prices={k:plan[k] for k in ("buy","stop","target1","target2")} if plan["order"]=="paper" else None
            if (before["eligible"] or after["eligible"]) and prices is None:
                raise ValueError("eligible without order")
            rows.append(dict(code=row["code"],strategy=strategy,base_close=old["close"],
                components=deepcopy(ev["components"]),score_cap=ev["score_cap"],
                chart_confirmed=ev["chart_breakdown"]["entry_confirmed"],plan=prices,
                credit=dict(score=cr["score"],frequency=cr["frequency"],current_date=cr["current_date"],
                    previous_date=cr["previous_date"],published_at=cr["published_at"],
                    previous_published_at=cr["previous_published_at"]),
                without_credit=before,with_credit=after))
    data=dict(model=MODEL,official_publication_allowed=False,base_date=base_date,
        strategy_day=overlay["strategy_day"],frozen_at=now.isoformat(),source_ref=source_ref,
        source_generated_at=snapshot["generated_at"],source_digest=digest(snapshot),
        scope="independent_strategy_same_plan_matched_complete_cases",
        control="complete_95_points_normalized_research_only_then_same_cap",
        input_stock_count=snapshot["unique_stock_count"],excluded=dict(excluded),rows=rows)
    return dict(data,freeze_digest=digest(data))


def _validate_freeze(frozen,sessions):
    raw={k:v for k,v in frozen.items() if k!="freeze_digest"}
    if (frozen.get("model")!=MODEL or frozen.get("official_publication_allowed") is not False
        or frozen.get("freeze_digest")!=digest(raw)):
        raise ValueError("invalid frozen cohort or digest")
    day=frozen["strategy_day"];base=frozen["base_date"];now=_aware(frozen["frozen_at"])
    if (_calendar(sessions,base)!=day or now>=_aware(day+"T09:00:00+09:00")
        or not _aware(base+"T15:30:00+09:00")<=_aware(frozen["source_generated_at"])<=now):
        raise ValueError("invalid pre-open decision time")
    keys=[(r["code"],r["strategy"]) for r in frozen["rows"]]
    if len(set(keys))!=len(keys) or any(s not in SCREEN_RULES for _,s in keys):
        raise ValueError("invalid paired keys")


def _valid_bar(bar):
    if not isinstance(bar,(tuple,list)) or len(bar)!=5 or not all(number(x,True) for x in bar[:4]):
        return False
    o,h,l,c,v=bar
    return l<=min(o,c)<=max(o,c)<=h and number(v) and v>=0


def review(frozen,bars,sessions,horizon,now,prior=None):
    _validate_freeze(frozen,sessions)
    now=_aware(now) if isinstance(now,str) else now
    if horizon not in HORIZONS:
        raise ValueError("invalid horizon")
    start=sessions.index(frozen["strategy_day"]);days=sessions[start:start+horizon]
    if len(days)!=horizon or now<_aware(days[-1]+"T15:30:00+09:00"):
        raise ValueError("horizon not completed")
    rows=[]
    for r in frozen["rows"]:
        x=dict(r,outcomes={})
        if any(r[a]["eligible"] for a in ARMS):
            hist=bars.get(r["code"],{});base=hist.get(frozen["base_date"])
            series=[hist.get(d) if _valid_bar(hist.get(d)) else None for d in days]
            for t in STRATEGY_TARGETS:
                e=outcome(r["plan"],series,t) if _valid_bar(base) and abs(base[3]-r["base_close"])<=.001 else {"state":"missing"}
                if "return_pct" in e:
                    e["r_multiple"]=round((e["exit"]-e["entry"])/(e["entry"]-r["plan"]["stop"]),4)
                x["outcomes"][t]=e
            x["planned_rr"]={t:(r["plan"][t]-r["plan"]["buy"])/(r["plan"]["buy"]-r["plan"]["stop"]) for t in STRATEGY_TARGETS}
        rows.append(x)
    result=dict(model=MODEL,official_publication_allowed=False,strategy_day=frozen["strategy_day"],
        end_date=days[-1],sessions=horizon,freeze_digest=frozen["freeze_digest"],
        input_stock_count=frozen["input_stock_count"],excluded=frozen["excluded"],rows=rows)
    if prior is not None:
        def metadata(d): return {k:v for k,v in d.items() if k not in ("rows","pending")}
        if metadata(prior)!=metadata(result):
            raise ValueError("prior review identity changed")
        old={(r["code"],r["strategy"]):r for r in prior["rows"]}
        if len(old)!=len(prior["rows"]) or set(old)!={(r["code"],r["strategy"]) for r in rows}:
            raise ValueError("prior review cohort changed")
        for r in rows:
            prev=old[(r["code"],r["strategy"])]
            if {k:v for k,v in prev.items() if k!="outcomes"}!={k:v for k,v in r.items() if k!="outcomes"}:
                raise ValueError("prior review metadata changed")
            for t,e in prev["outcomes"].items():
                if e["state"]!="missing":
                    r["outcomes"][t]=e
    return dict(result,pending=any(e["state"]=="missing" for r in rows for e in r["outcomes"].values()))


def _pair_stats(rows,target):
    def arm_return(r,arm):
        if not r[arm]["eligible"]:
            return 0
        e=r["outcomes"].get(target,{})
        if e.get("state") in ("unfilled","gap_below_stop"):
            return 0
        if e.get("state") in ("stop","target","mark") and number(e.get("return_pct")):
            return e["return_pct"]
        return None
    arms={a:strategy_stats([r for r in rows if r[a]["eligible"]],target) for a in ARMS}
    changes=Counter("both" if r[ARMS[0]]["eligible"] and r[ARMS[1]]["eligible"]
                    else "without_only" if r[ARMS[0]]["eligible"] else "with_only"
                    if r[ARMS[1]]["eligible"] else "neither" for r in rows)
    # Common resolved-opportunity denominator, skipped and unfilled=0,
    # ambiguous or missing on either entered arm excluded on BOTH arms.
    pairs=[tuple(arm_return(r,a) for a in ARMS) for r in rows]
    observed=[(a,b) for a,b in pairs if a is not None and b is not None]
    mean=lambda xs: round(statistics.mean(xs),4) if xs else None
    deltas=[b-a for a,b in observed]
    return dict(matched=len(rows),decision_changes={k:changes[k] for k in ("both","without_only","with_only","neither")},
        arms=arms,paired_observed=len(observed),paired_unresolved=len(rows)-len(observed),
        opportunity_return_pct={ARMS[0]:mean([a for a,b in observed]),ARMS[1]:mean([b for a,b in observed])},
        paired_delta_pct=mean(deltas),
        nonzero_paired_return_differences=sum(a!=b for a,b in observed),
        sample_status="descriptive_only" if all(a["resolved"]>=30 for a in arms.values()) else "insufficient_sample")


def report(reviews):
    groups=defaultdict(list);seen=set();exclusions=Counter()
    for rev in reviews:
        key=(rev["strategy_day"],rev["sessions"])
        if rev["model"]!=MODEL or rev["official_publication_allowed"] is not False or key in seen or key[1] not in HORIZONS:
            raise ValueError("invalid or duplicate review")
        seen.add(key)
        # Same exclusions repeat at each horizon; preserve per-horizon totals.
        exclusions.update({f"{key[1]}d:{k}":v for k,v in rev["excluded"].items()})
        local=set()
        for r in rev["rows"]:
            k=(r["code"],r["strategy"])
            if k in local or k[1] not in SCREEN_RULES:
                raise ValueError("duplicate review pair")
            local.add(k);groups[(k[1],key[1])].append(r)
    return dict(model=MODEL,official_publication_allowed=False,review_count=len(seen),
        excluded_by_horizon=dict(exclusions),costs="gross_before_fees_taxes_slippage",
        note="independent strategy cohorts overlap; do not sum as portfolio; control is research only",
        groups=[dict(strategy=s,sessions=n,targets={t:_pair_stats(groups[(s,n)],t) for t in STRATEGY_TARGETS})
                for s in SCREEN_RULES for n in HORIZONS])


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf8"))


def _write_new(path,data):
    # Exclusive creation: never replace a prior decision-time freeze.
    with Path(path).open("x",encoding="utf8") as f:
        json.dump(data,f,ensure_ascii=False,allow_nan=False)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    subs=parser.add_subparsers(dest="command",required=True)
    f=subs.add_parser("freeze")
    for k in ("snapshot","credit","calendar","base-date","source-ref","out"):
        f.add_argument("--"+k,required=True)
    f.add_argument("--allow-private-derived-storage",action="store_true",required=True)
    r=subs.add_parser("review")
    for k in ("frozen","bars","calendar","out"):
        r.add_argument("--"+k,required=True)
    r.add_argument("--horizon",type=int,required=True,choices=HORIZONS)
    r.add_argument("--prior")
    p=subs.add_parser("report")
    p.add_argument("reviews",nargs="*")
    a=parser.parse_args()
    # Real CLI time, never a caller-selected retrospective decision time.
    now=datetime.now(JST)
    if a.command=="freeze":
        _write_new(a.out,freeze(_read(a.snapshot),_read(a.credit),_read(a.calendar),a.base_date,now,a.source_ref))
    elif a.command=="review":
        _write_new(a.out,review(_read(a.frozen),_read(a.bars),_read(a.calendar),a.horizon,now,_read(a.prior) if a.prior else None))
    else:
        print(json.dumps(report([_read(p) for p in a.reviews]),ensure_ascii=False,allow_nan=False))
