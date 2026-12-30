"""Prospective, paired paper comparison of limit depths; no actual order changes."""
import math, statistics
DEPTHS={"shallower_010":0.10,"deeper_010":-0.10,"deeper_020":-0.20}
RESOLVED={"stop","target","mark"}
NO_TRADE={"unfilled","gap_below_stop"}

def price_floor(x):
    # Same conservative simulated rounding as the existing optimizer.
    tick=1 if x<=3000 else 5 if x<=5000 else 10
    return math.floor(x/tick)*tick

def variants(price, base_close):
    """Only call when freezing a new pre-open plan, never during review."""
    if not price: return {}
    out={}
    for name,offset in DEPTHS.items():
        b=price_floor(price["buy"]+offset*price["atr14"])
        s,t,u,a=(price[k] for k in ("stop","target1","target2","atr14"))
        if not 0<s<b<t<u or b>=base_close or b==price["buy"]: continue
        risk=b-s; at=risk/a; rr=(t-b)/risk
        if at>1.5: continue
        out[name]=dict(buy=b,stop=s,target1=t,target2=u,atr14=a,
            atr_ratio=at,rr1=rr,rr2=(u-b)/risk,
            price_gate_pass=.75<=at<=1.5 and rr>=1.5)
    return out

def excursion_summary(events):
    """Signed MFE/MAE bounds on resolved simulated fills only.
    Missing legacy fields are not backfilled or treated as zero.
    """
    done=[e for e in events if e.get("state") in RESOLVED]
    fields=("mfe_pct_min","mfe_pct_max","mae_pct_min","mae_pct_max")
    known=[]; exact=0
    for e in done:
        x=e.get("excursion")
        if not isinstance(x,dict) or x.get("method")!="daily_ohlc_holding_bounds_v1":
            continue
        values=[x.get(k) for k in fields]
        if not all(type(v) in (int,float) and math.isfinite(v) for v in values):
            continue
        lo,hi,adlo,adhi=values
        if not 0<=lo<=hi or not adlo<=adhi<=0:
            continue
        known.append(x)
        exact+=lo==hi and adlo==adhi
    return dict(method="daily_ohlc_holding_bounds_v1",resolved=len(done),known=len(known),
                exact=exact,bounded=len(known)-exact,unavailable=len(done)-len(known),
                **{"mean_"+k:round(statistics.mean(x[k] for x in known),4) if known else None
                   for k in fields})

def post_target_summary(events):
    """Descriptive later-session price paths, never hypothetical exit returns.
    Legacy events and incomplete tails stay unknown. Same-day moves excluded.
    """
    target_exits=[e for e in events if e.get("state")=="target"]
    fields=("later_high_vs_exit_pct","later_low_vs_exit_pct","horizon_close_vs_exit_pct")
    observed=[]; no_later=missing=already=0
    for e in target_exits:
        v=e.get("post_target")
        if not isinstance(v,dict) or v.get("method")!="later_session_price_path_v1":continue
        days=v.get("later_sessions"); status=v.get("status")
        t2=v.get("target2_already_at_exit"); hit=v.get("target2_later_hit")
        if (type(days) is not int or days<0 or
                (t2 is not None and type(t2) is not bool) or
                (hit is not None and type(hit) is not bool)):continue
        vals=[v.get(k) for k in fields]
        if status=="observed" and days>0 and all(type(x) in (int,float) and math.isfinite(x) for x in vals):
            high,low,close=vals
            if not -100<=low<=close<=high or (type(hit) is bool)!=(t2 is False):continue
            observed.append(v)
        elif status=="no_later_session" and days==0 and all(x is None for x in vals) and hit is None:
            no_later+=1
        elif status=="missing_later_bar" and days>0 and all(x is None for x in vals) and hit is None:
            missing+=1
        else:continue
        already+=t2 is True
    known_hits=[v["target2_later_hit"] for v in observed if type(v["target2_later_hit"]) is bool]
    def mean(xs):return round(statistics.mean(xs),4) if xs else None
    return dict(method="later_session_price_path_v1",target_exits=len(target_exits),
        observed=len(observed),no_later_session=no_later,missing_later_bar=missing,
        unavailable=len(target_exits)-len(observed)-no_later-missing,
        mean_later_sessions=mean([v["later_sessions"] for v in observed]),
        target2_already_at_exit=already,target2_later_known=len(known_hits),
        target2_later_hits=sum(known_hits),
        target2_later_hit_pct=round(100*sum(known_hits)/len(known_hits),2) if known_hits else None,
        **{"mean_"+k:mean([v[k] for v in observed]) for k in fields})

def unfilled_summary(events):
    """Target touches WITHOUT an entry; no achieved return or implied alternative fill.
    Only the first session's low determines an unfilled entry. A later touch
    is separately measured over the full evaluated horizon. Legacy events
    and incomplete horizons stay unknown.
    """
    unfilled=[e for e in events if e.get("state")=="unfilled"]
    known=[]; complete=[]
    for e in unfilled:
        x=e.get("unfilled_observation")
        if not isinstance(x,dict) or x.get("method")!="unfilled_limit_target_path_v1":continue
        hit,opened,full,later=(x.get(k) for k in ("first_day_target_hit","opened_at_or_above_target",
                                                   "horizon_complete","horizon_target_hit"))
        if not all(type(v) is bool for v in (hit,opened,full)) or (opened and not hit):continue
        if (full and (type(later) is not bool or (hit and not later))) or (not full and later is not None):continue
        if not all(type(x.get(k)) in (int,float) and math.isfinite(x[k]) and x[k]>=0
                   for k in ("first_day_gap_pct","first_day_gap_atr")):continue
        known.append(x)
        if full:complete.append(x)
    n=len(known); u=len(unfilled); h=len(complete)
    first=sum(x["first_day_target_hit"] for x in known)
    opened=sum(x["opened_at_or_above_target"] for x in known)
    later=sum(x["horizon_target_hit"] for x in complete)
    assessed=sum(e.get("state") in RESOLVED|NO_TRADE|{"ambiguous"} for e in events)
    first_denom=assessed-u+n
    horizon_denom=assessed-u+h
    def pct(x,y):return round(100*x/y,2) if y else None
    def mean(xs):return round(statistics.mean(xs),4) if xs else None
    return dict(method="unfilled_limit_target_path_v1",assessed=assessed,unfilled=u,
        known=n,unavailable=u-n,first_day_target_hits=first,opened_at_or_above_target=opened,
        first_day_intraday_target_hits=first-opened,horizon_known=h,horizon_missing=n-h,
        horizon_target_hits=later,first_day_known_opportunities=first_denom,
        horizon_known_opportunities=horizon_denom,
        first_day_target_hit_pct=pct(first,n),horizon_target_hit_pct=pct(later,h),
        first_day_missed_target_opportunity_pct=pct(first,first_denom),
        horizon_missed_target_opportunity_pct=pct(later,horizon_denom),
        mean_first_day_gap_pct=mean([x["first_day_gap_pct"] for x in known]),
        mean_first_day_gap_atr=mean([x["first_day_gap_atr"] for x in known]))

def unfilled_pair_recovery(pairs):
    """Frozen alternative versus an actually unfilled simulated baseline.
    Count fills, net positives and stops, not the unreachable market high.
    Pairs have already excluded missing and ambiguous outcomes.
    """
    alt=[b for _,a,b in pairs if a["state"]=="unfilled"]
    fills=[b for b in alt if b["state"] in RESOLVED]
    n=len(alt); f=len(fills); positive=sum(b["return_pct"]>.10 for b in fills)
    def pct(x):return round(100*x/n,2) if n else None
    return dict(method="paired_unfilled_recovery_v1",baseline_unfilled=n,
        alternative_fills=f,alternative_targets=sum(b["state"]=="target" for b in fills),
        alternative_stops=sum(b["state"]=="stop" for b in fills),
        alternative_marks=sum(b["state"]=="mark" for b in fills),
        alternative_net_positive=positive,alternative_net_nonpositive=f-positive,
        alternative_fill_pct=pct(f),alternative_net_positive_pct=pct(positive),
        mean_alternative_net_opportunity_pct=round(statistics.mean(
            b["return_pct"]-.10 if b["state"] in RESOLVED else 0 for b in alt),4) if n else None)

def paired(rows,target,name,require_gate=False):
    """Equal opportunity denominator, only pairs known on both sides."""
    def mean(xs): return round(statistics.mean(xs),4) if xs else None
    pairs=[]; missing=ambiguous=0; eligible=0
    for day,r in rows:
        p=r.get("price"); v=r.get("limit_variants",{}).get(name)
        if not p or not v: continue
        if require_gate and not (.75<=p["atr_ratio"]<=1.5 and p["rr1"]>=1.5 and v["price_gate_pass"]): continue
        eligible+=1
        a=r.get("outcomes",{}).get(target,{"state":"missing"})
        b=r.get("limit_outcomes",{}).get(name,{}).get(target,{"state":"missing"})
        states={a["state"],b["state"]}
        if "missing" in states: missing+=1; continue
        if "ambiguous" in states: ambiguous+=1; continue
        if not states<=RESOLVED|NO_TRADE: raise ValueError("unknown paper outcome")
        pairs.append((day,a,b))
    def side(ix):
        events=[x[ix] for x in pairs]; filled=[e for e in events if e["state"] in RESOLVED]
        opp=[e["return_pct"] if e["state"] in RESOLVED else 0 for e in events]
        net=[e["return_pct"]-.10 if e["state"] in RESOLVED else 0 for e in events]
        return dict(fills=len(filled),fill_pct=round(100*len(filled)/len(events),2) if events else None,
            win_pct=round(100*sum(e["return_pct"]>0 for e in filled)/len(filled),2) if filled else None,
            stop_pct=round(100*sum(e["state"]=="stop" for e in filled)/len(filled),2) if filled else None,
            mean_filled_pct=mean([e["return_pct"] for e in filled]),
            opportunity_pct=mean(opp),opportunity_after_hypothetical_010pct_cost=mean(net),
            excursions=excursion_summary(filled),post_target=post_target_summary(filled),
            unfilled_diagnostics=unfilled_summary(events))
    baseline,alternative=side(1),side(2)
    n=len(pairs); days=len({x[0] for x in pairs})
    return dict(candidate_pairs=eligible,paired=n,missing_pairs=missing,ambiguous_pairs=ambiguous,paired_sessions=days,
        baseline=baseline,alternative=alternative,
        unfilled_recovery=unfilled_pair_recovery(pairs),
        opportunity_delta_pct=round(alternative["opportunity_pct"]-baseline["opportunity_pct"],4) if n else None,
        comparison_ready=n>=30 and days>=5,
        official_publication_allowed=False)

def aggregate(rows,targets):
    return {scope:{name:{t:paired(rows,t,name,scope=="both_price_gate_pass") for t in targets} for name in DEPTHS}
            for scope in ("all_research_pairs","both_price_gate_pass")}
