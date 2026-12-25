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
            mean_filled_pct=mean([e["return_pct"] for e in filled]),
            opportunity_pct=mean(opp),opportunity_after_hypothetical_010pct_cost=mean(net))
    baseline,alternative=side(1),side(2)
    n=len(pairs); days=len({x[0] for x in pairs})
    return dict(candidate_pairs=eligible,paired=n,missing_pairs=missing,ambiguous_pairs=ambiguous,paired_sessions=days,
        baseline=baseline,alternative=alternative,
        opportunity_delta_pct=round(alternative["opportunity_pct"]-baseline["opportunity_pct"],4) if n else None,
        comparison_ready=n>=30 and days>=5,
        official_publication_allowed=False)

def aggregate(rows,targets):
    return {scope:{name:{t:paired(rows,t,name,scope=="both_price_gate_pass") for t in targets} for name in DEPTHS}
            for scope in ("all_research_pairs","both_price_gate_pass")}
