"""Trial v2: support-anchored unattended limit plans and order-fit scoring.

No brokerage integration. All levels are known by the base session; all outputs
are research only. Existing official scores and plans are untouched.
"""
import math

MODEL = "support_anchored_v2"
MIN_ATR = .75
IDEAL_ATR = 1.0
MAX_ATR = 1.5
MAX_ENTRY_DISTANCE_ATR = 1.0
MIN_RR = 1.5
LABELS = "SABCDE"


def number(x, positive=False):
    return (not isinstance(x, bool) and isinstance(x, (float, int))
            and math.isfinite(x) and (not positive or x > 0))


def tick_floor(x):
    if not number(x, True) or x > 30000:
        raise ValueError("price outside supported grid")
    tick = 1 if x <= 3000 else 5 if x <= 5000 else 10
    return math.floor(x / tick) * tick


def below(x):
    return tick_floor(x - .000001)


def atr_points(ratio):
    return 5 if ratio >= 1 else 3 if ratio >= .75 else 1 if ratio >= .5 else 0


def profile_peaks(profile):
    """Estimated daily typical-price volume bands, NOT actual order-book levels."""
    if not isinstance(profile, dict) or profile.get("method") != "daily_typical_price_estimate" or profile.get("window_sessions") != 20:
        return []
    w = profile.get("band_width")
    bands = profile.get("bands")
    if not number(w, True) or not isinstance(bands, list):
        return []
    lookup = {}
    for r in bands:
        if not isinstance(r, dict):
            return []
        l, u, v, n = (r.get(k) for k in ("lower","upper","volume","sessions"))
        if (not all(number(x, True) for x in (l,u,v,n)) or
                not math.isclose(u-l,w) or l in lookup or n > 20):
            return []
        lookup[l] = (u,v,n)
    if sum(x[2] for x in lookup.values()) != 20:
        return []
    return [(l,u) for l,(u,v,n) in sorted(lookup.items())
            if n >= 2 and v > max(lookup.get(l-w,(0,0,0))[1],lookup.get(l+w,(0,0,0))[1])]


def confirmed_pivots(window, atr):
    """Five-bar local extrema confirmed by two subsequent *completed* bars.
    The caller supplies exactly the last 20 exchange sessions through base_date.
    Flat plateaus and extrema without .25 ATR prominence are ignored.
    """
    if (not number(atr, True) or not isinstance(window, list) or len(window)!=20
            or any(not bar for bar in window)):
        return {"lows": [], "highs": []}
    lows, highs = [], []
    for i in range(2,len(window)-2):
        w = window[i-2:i+3]
        lo, hi = w[2][2], w[2][1]
        nlo = [b[2] for j,b in enumerate(w) if j!=2]
        nhi = [b[1] for j,b in enumerate(w) if j!=2]
        if lo < min(nlo) and min(max(nlo[:2]),max(nlo[2:]))-lo >= .25*atr:
            lows.append(lo)
        if hi > max(nhi) and hi-max(min(nhi[:2]),min(nhi[2:])) >= .25*atr:
            highs.append(hi)
    return {"lows": sorted(set(lows)), "highs": sorted(set(highs))}


def rank_cap(rank, cap):
    return LABELS[max(LABELS.index(rank),LABELS.index(cap))]


def plan_v2(row, atr, pivots=None):
    """Search anchored candidates only. Never synthesize B-ATR stop or lift T1.
    Base risk can grow ONLY if another observed support justifies it, and
    at most 1.5 ATR in this trial. Entry never exceeds the strategy basis.
    """
    result = {"model":MODEL,"order":"skip","atr14":atr if number(atr,True) else None,
              "order_fit":None,"candidate_count":0,"eligible_count":0,
              "official_publication_allowed":False}
    try:
        m = row["metrics"]
        f = row["final_evaluation"]
        sfty = f.get("safety",{})
        if not isinstance(m,dict) or not isinstance(sfty,dict):
            raise ValueError("missing metrics")
        req = ("close","ma5","ma25","previous_low","low","high20","low20")
        if any(not number(m.get(k),True) for k in req):
            raise ValueError("required price missing")
        close, low, high = m["close"],m["low20"],m["high20"]
        if not low <= min(close,m["previous_low"],m["low"]) <= max(close,m["previous_low"],m["low"]) <= high:
            raise ValueError("invalid price range")
        basis = {"25MA_pullback":m["ma25"],"reacceleration_pullback":m["ma25"],
                 "initial_breakout_pullback":m["ma5"],
                 "volume_initial_catch":max(m["ma25"],min(m["ma5"],m["previous_low"]))}[row["primary_strategy"]]
        result["basis"] = basis
        if sfty.get("strategy_negated") is True:
            return dict(result,order_fit=0,reason="strategy_negated")
        if basis >= close:
            return dict(result,order_fit=0,reason="basis_at_or_above_close")
        if m.get("data_quality_status","ok") not in ("ok","warning"):
            raise ValueError("stock quality invalid")
        # Ambiguous stock price warnings must not be silently accepted. A bad
        # optional 52-week high can be omitted if explicitly flagged unavailable.
        if m.get("data_quality_status") == "warning":
            flags = m.get("data_quality_flags")
            if not isinstance(flags,list) or not flags or any(
                not isinstance(x,str) or "high52" not in x for x in flags):
                raise ValueError("stock price quality warning")
        if not number(atr,True):
            return dict(result,reason="atr_unconfirmed")
        b0 = tick_floor(basis)
        s0 = tick_floor(min(m["low"],m["previous_low"],m["ma25"])*.995)
        t0 = tick_floor(high)
        if not 0 < s0 < b0 < t0:
            return dict(result,order_fit=0,reason="invalid_baseline_price_order")
        peaks = [(l,u) for l,u in profile_peaks(m.get("daily_volume_profile")) if low<=l<u<=high+(.02*close)]
        points = pivots if isinstance(pivots,dict) else {}
        lows = [x for x in points.get("lows",[]) if number(x,True) and low<=x<=high]
        highs = [x for x in points.get("highs",[]) if number(x,True) and low<=x<=high]
        # Existing strategy baseline plus confirmed pivots/estimated volume bands.
        entries = [(b0,"strategy_basis",None)]
        for l,u in peaks:
            b = min(b0,below(u))
            if l <= b and 0 <= b0-b <= MAX_ENTRY_DISTANCE_ATR*atr:
                entries.append((b,"estimated_volume_band",l))
        for x in lows:
            b = tick_floor(x)
            if 0 <= b0-b <= MAX_ENTRY_DISTANCE_ATR*atr:
                entries.append((b,"confirmed_daily_pivot_low",x))
        # Every stop has a pre-existing anchor. No ATR-derived synthetic stop.
        stops = [(s0,"baseline_recent_low",min(m["low"],m["previous_low"],m["ma25"]))]
        stops += [(below(l),"estimated_volume_band_lower",l) for l,u in peaks if l>1]
        stops += [(tick_floor(x*.995),"confirmed_daily_pivot_low",x) for x in lows if x>1]
        stops.append((tick_floor(low*.995),"20_session_low",low))
        high52 = m.get("high52")
        if m.get("high52_available",True) is not True or not number(high52,True) or high52 < high:
            high52 = None
        candidates = []
        for b,entry_kind,entry_anchor in entries:
            if not 0 < b <= b0 < close:
                continue
            for s,stop_kind,stop_anchor in stops:
                if not 0 < s <= s0 or not s < b or (entry_anchor is not None and not s<entry_anchor):
                    continue
                risk = b-s
                ratio = risk/atr
                if ratio > MAX_ATR:
                    continue
                # A stop may not abandon a level already below the buy in favor
                # of a nearby unanchored number. First overhead resistance is a cap.
                caps = [(below(l),"estimated_volume_resistance",l) for l,u in peaks if l>b]
                caps += [(below(x),"confirmed_daily_pivot_high",x) for x in highs if x>b]
                caps += [(t0,"20_session_high",high)]
                caps = sorted(caps,key=lambda x:(x[0],x[1],x[2]))
                # Even a resistance which rounds to the buy is a blocking level.
                t, target1_kind, target1_anchor = caps[0]
                if t <= b:
                    continue
                projection = tick_floor(max(t+risk,high52 or 0))
                future_caps = [x for x in caps if x[0]>t]
                if future_caps and future_caps[0][0]<projection:
                    u, target2_kind, target2_anchor = future_caps[0]
                else:
                    u, target2_kind, target2_anchor = projection,(
                        "52_week_high" if high52 and high52>=t+risk else "projected_range"),high52 if high52 and high52>=t+risk else None
                if not s < b < t < u:
                    continue
                rr = (t-b)/risk
                fit = 5 + (5 if rr>=MIN_RR else 0) + atr_points(ratio)
                eligible = ratio>=MIN_ATR and rr>=MIN_RR
                reason = ",".join(x for x,ok in (("atr_below_0.75",ratio>=MIN_ATR),("rr1_below_1.5",rr>=MIN_RR)) if not ok)
                candidates.append(dict(buy=b,stop=s,target1=t,target2=u,risk=risk,
                    atr_ratio=ratio,rr1=rr,rr2=(u-b)/risk,risk_per_100=risk*100,
                    order_fit=fit,fit_breakdown=dict(price_structure=5,rr=5 if rr>=MIN_RR else 0,atr=atr_points(ratio)),
                    order="paper" if eligible else "skip",reason=reason,
                    entry_kind=entry_kind,entry_anchor=entry_anchor,stop_kind=stop_kind,stop_anchor=stop_anchor,
                    target1_kind=target1_kind,target1_anchor=target1_anchor,target2_kind=target2_kind,target2_anchor=target2_anchor))
        result["candidate_count"]=len({(x["buy"],x["stop"],x["target1"],x["target2"]) for x in candidates})
        result["eligible_count"]=len({(x["buy"],x["stop"],x["target1"],x["target2"]) for x in candidates if x["order"]=="paper"})
        if not candidates:
            return dict(result,order_fit=0,reason="no_anchored_price_combination")
        # Prefer eligible, high fit, closest entry (not lowest theoretical fill),
        # then least risk and deterministic anchors. Never optimize on future returns.
        best = max(candidates,key=lambda x:(x["order"]=="paper",x["order_fit"],x["buy"],
                   -x["risk"], x["rr1"], x["entry_kind"]=="strategy_basis"))
        return dict(result,**best)
    except (TypeError,ValueError,KeyError,OverflowError) as exc:
        return dict(result,reason="invalid_or_unconfirmed_price_inputs",detail=str(exc))


def verified_order_fit(plan):
    """Recompute order validity rather than trusting the output flag."""
    if not isinstance(plan,dict):
        return None
    price_keys=("buy","stop","target1","target2")
    if not all(k in plan for k in price_keys):
        return (plan.get("order_fit") if plan.get("order")=="skip"
                and plan.get("order_fit") in (None,0) else None)
    b,s,t,u=(plan[k] for k in price_keys)
    atr=plan.get("atr14")
    if not all(number(x,True) for x in (b,s,t,u,atr)) or not s<b<t<u:
        return None
    ratio=(b-s)/atr
    rr=(t-b)/(b-s)
    if ratio>MAX_ATR or any(not number(plan.get(k)) or not math.isclose(plan[k],v)
                              for k,v in (("atr_ratio",ratio),("rr1",rr))):
        return None
    eligible=MIN_ATR<=ratio and rr>=MIN_RR
    if plan.get("order") != ("paper" if eligible else "skip"):
        return None
    fit=5+5*int(rr>=MIN_RR)+atr_points(ratio)
    return fit if plan.get("order_fit")==fit else None


def score_v2(row, plan, market_score=None):
    """25/25/10/15/10/15. Missing components stay null; no normalized S/A."""
    f=row["final_evaluation"]
    b=f["score_breakdown"]
    market=b.get("market") if market_score is None else market_score
    fields={"strategy_fit":(b.get("strategy_fit"),35,25),
            "sector":(b.get("sector"),25,25),
            "technical":(b.get("technical"),15,10),
            "market":(market,15,15),
            "volume_supply":(b.get("volume_supply"),10,10),
            "order_fit":(verified_order_fit(plan),15,15)}
    parts={}
    for k,(v,old,new) in fields.items():
        parts[k]=v*new/old if number(v) and 0<=v<=old else None
    missing=[k for k,v in parts.items() if v is None]
    max_score=sum(v[2] for k,v in fields.items() if k not in missing)
    bonus=f.get("multi_strategy_bonus",0)
    streak=f.get("consecutive_hit_bonus",0)
    if not number(bonus) or not number(streak) or not 0<=bonus<=3 or not 0<=streak<=2:
        raise ValueError("invalid pre-existing bonus")
    score=round(min(max_score,sum(v for v in parts.values() if v is not None)+bonus+streak),1)
    cap, reasons = "S", []
    if plan.get("order")!="paper" or verified_order_fit(plan) is None:
        cap="C"; reasons.append("order_not_eligible")
    elif plan.get("atr_ratio",0)<IDEAL_ATR:
        cap="A"; reasons.append("atr_below_1.0")
    tr=row.get("trend_summary") or {}
    if tr.get("stock_ma25_direction")=="down" and tr.get("sector_ma25_direction")=="down":
        cap=rank_cap(cap,"C"); reasons.append("both_ma25_down")
    sf=f.get("safety") or {}
    if sf.get("data_quality_warning") is True or tr.get("sector_direction_status")=="estimated":
        cap=rank_cap(cap,"B"); reasons.append("quality_warning_or_estimated_sector")
    if sf.get("strategy_negated") is True:
        cap=rank_cap(cap,"C"); reasons.append("strategy_negated")
    rank=None
    directions_verified = (tr.get("stock_ma25_direction") in ("up","flat","down")
                           and tr.get("sector_ma25_direction") in ("up","flat","down"))
    if not directions_verified:
        reasons.append("trend_unconfirmed")
    if not missing and directions_verified:
        raw=next(l for cutoff,l in zip((90,80,70,60,50,0),LABELS) if score>=cutoff)
        rank=rank_cap(raw,cap)
    return dict(model=MODEL,score=score,max_score=max_score,components=parts,
                missing_components=missing,bonus=bonus+streak,rank=rank,rank_cap=cap,
                rank_cap_reasons=reasons,official_publication_allowed=False)


# v3 is an independent paper trial. Preserve v2 for same-day comparisons.
V3_MODEL = "support_resistance_v3"
V3_ENTRY_DISTANCE_ATR = 1.5


def valid_window(row, window, atr):
    """Use only 20 complete, aligned sessions supplied by the calendar capture."""
    if not number(atr, True) or not isinstance(window, list) or len(window) != 20:
        return False
    for bar in window:
        if not isinstance(bar, (tuple, list)) or len(bar) != 5 or not all(number(x,True) for x in bar):
            return False
        o,h,l,c,v = bar
        if not 0 < l <= min(o,c) <= max(o,c) <= h:
            return False
    m = row["metrics"]
    checks = ((window[-1][3],m.get("close")), (window[-1][2],m.get("low")),
              (window[-2][2],m.get("previous_low")),
              (max(b[1] for b in window),m.get("high20")),
              (min(b[2] for b in window),m.get("low20")))
    observed_atr = sum(max(b[1],a[3])-min(b[2],a[3]) for a,b in zip(window[-15:],window[-14:]))/14
    return (all(number(b,True) and math.isclose(a,b,rel_tol=1e-6,abs_tol=.01) for a,b in checks)
            and math.isclose(observed_atr,atr,rel_tol=1e-5,abs_tol=.01))


def resistance_map(window, atr, peaks):
    """A level is bypassable only when it was weak and has already been reclaimed.
    Confirmed prominent/repeated swing highs remain blocking when price falls
    below them; no prospective breakout is assumed. Estimated bands are not
    actual order-book resistance. A weak unbroken level is still blocking.
    """
    pivots = confirmed_pivots(window,atr)["highs"]
    observations = []
    for level in pivots:
        indices = [i for i in range(2,18) if window[i][1]==level]
        prominence = max((level-max(min(b[1] for b in window[i-2:i]),
                            min(b[1] for b in window[i+1:i+3])) for i in indices),default=0)
        observations.append((level,"confirmed_daily_pivot_high",indices[-1],prominence))
    for l,u in peaks:
        idx = [i for i,b in enumerate(window) if b[2]<=l<=b[1]]
        if idx:
            observations.append((l,"estimated_volume_resistance",idx[0],0))
    # Rejection at recent highs is relevant even when it is too recent for
    # five-bar pivot confirmation; count only completed candles.
    for i in (18,19):
        h,c=window[i][1],window[i][3]
        if h-c>=.25*atr:
            observations.append((h,"recent_rejection_high",i,h-c))
    top=max(b[1] for b in window)
    observations.append((top,"20_session_high",max(i for i,b in enumerate(window) if b[1]==top),atr))
    result=[]
    for level,kind,last,prominence in observations:
        # Distinct rejecting sessions, not multiple points from the same candle.
        touches=[i for i,b in enumerate(window) if abs(b[1]-level)<=.2*atr and b[3]<=level-.15*atr]
        independent=[]
        for i in touches:
            if not independent or i-independent[-1]>=2:
                independent.append(i)
        strong=(kind=="20_session_high" or prominence>=.5*atr or len(independent)>=2)
        reclaimed=(not strong and last<=17 and all(b[3]>level+.1*atr for b in window[-2:]))
        result.append(dict(level=level,kind=kind,strength="strong" if strong else "weak",
                           rejection_sessions=len(independent),prominence_atr=prominence/atr,
                           reclaimed=reclaimed,blocking=not reclaimed))
    return sorted(result,key=lambda x:(x["level"],not x["blocking"],x["kind"]))


def plan_v3(row, atr, window=None):
    """Wider anchored search; same ATR and RR gates. Paper only."""
    out=dict(model=V3_MODEL,order="skip",atr14=atr if number(atr,True) else None,
             order_fit=None,candidate_count=0,eligible_count=0,official_publication_allowed=False)
    try:
        m=row["metrics"]
        safety=row["final_evaluation"].get("safety",{})
        if safety.get("strategy_negated") is True:
            return dict(out,order_fit=0,reason="strategy_negated")
        if not valid_window(row,window,atr):
            return dict(out,reason="unconfirmed_aligned_daily_window")
        if m.get("data_quality_status","ok") not in ("ok","warning"):
            return dict(out,reason="stock_quality_invalid")
        if m.get("data_quality_status")=="warning":
            flags=m.get("data_quality_flags")
            if not isinstance(flags,list) or not flags or any(not isinstance(x,str) or "high52" not in x for x in flags):
                return dict(out,reason="stock_price_quality_warning")
        if not all(number(m.get(k),True) for k in ("ma25","ma5","close","low20","high20")):
            return dict(out,reason="missing_price_basis")
        close,lo,hi=m["close"],m["low20"],m["high20"]
        strategy=row["primary_strategy"]
        basis={"25MA_pullback":m["ma25"],"reacceleration_pullback":m["ma25"],
               "initial_breakout_pullback":m["ma5"],
               "volume_initial_catch":max(m["ma25"],min(m["ma5"],m["previous_low"]))}[strategy]
        out["basis"]=basis
        if basis>=close and (strategy!="initial_breakout_pullback" or close<=m["ma25"]):
            return dict(out,order_fit=0,reason="basis_at_or_above_close")
        # A MA5 above the close is not in itself a reason to discard an initial
        # breakout candidate. Require observed lower support; never chase.
        ceiling=min(tick_floor(basis),below(close))
        floor=ceiling-V3_ENTRY_DISTANCE_ATR*atr
        if close-ceiling>2*atr:
            return dict(out,order_fit=0,reason="entry_basis_too_far")
        pivots=confirmed_pivots(window,atr)
        peaks=[(l,u) for l,u in profile_peaks(m.get("daily_volume_profile")) if lo<=l<u<=hi+.02*close]
        resist=resistance_map(window,atr,peaks)
        out["resistance_evidence"]=resist
        supports=[(x,"confirmed_daily_pivot_low") for x in pivots["lows"]]
        supports += [(m["low"],"base_session_low"),(m["previous_low"],"previous_session_low"),
                     (lo,"20_session_low"),(m["ma25"],"ma25_support")]
        # Exact observed prices or estimated support-band boundaries/midpoints,
        # no fabricated B-ATR stops. Do not buy below MA25 on a breakout retest.
        entries=[]
        if basis<close:
            entries.append((tick_floor(basis),"strategy_basis",basis))
        entries += [(tick_floor(x),kind,x) for x,kind in supports if x<=ceiling]
        for l,u in peaks:
            if l<=ceiling and u>=floor:
                for x in (l,(l+u)/2,min(u,ceiling)):
                    entries.append((tick_floor(x),"estimated_volume_band",l))
        stops=[(below(x),kind,x) for x,kind in supports if x>1]
        stops += [(below(l),"estimated_volume_band_lower",l) for l,u in peaks if l>1]
        # Retain the buffered observed support used previously as an option.
        stops += [(tick_floor(x*.995),kind+"_buffered",x) for x,kind in supports if x>1]
        candidates={}
        for b,ek,ea in sorted(set(entries)):
            if not 0<b<=ceiling or b<floor or close-b>2*atr:
                continue
            if strategy=="initial_breakout_pullback" and b<m["ma25"]:
                continue
            blockers=[(below(r["level"]),r) for r in resist if r["level"]>b and r["blocking"]]
            if not blockers:
                continue
            t,r1=min(blockers,key=lambda z:(z[0],z[1]["level"],z[1]["kind"]))
            if t<=b:
                continue
            # Only actually observed next resistance/high52. Missing second
            # target is no-price-plan (v2's synthetic projection is not used).
            next_levels=[(v,r) for v,r in blockers if v>t]
            h52=m.get("high52")
            if (m.get("data_quality_status")!="warning" and m.get("high52_available",True) is True
                    and number(h52,True) and h52>=hi):
                z=tick_floor(h52)
                if z>t:
                    next_levels.append((z,dict(level=h52,kind="52_week_high",strength="strong")))
            if not next_levels:
                continue
            u,r2=min(next_levels,key=lambda z:(z[0],z[1]["level"],z[1]["kind"]))
            bypassed=[r for r in resist if b<r["level"]<r1["level"] and r["reclaimed"]]
            for s,sk,sa in sorted(set(stops)):
                if not 0<s<b or not s<ea or not sa<=b:
                    continue
                risk=b-s
                ratio=risk/atr
                if ratio>MAX_ATR:
                    continue
                rr=(t-b)/risk
                eligible=ratio>=MIN_ATR and rr>=MIN_RR
                fit=5+5*int(rr>=MIN_RR)+atr_points(ratio)
                p=dict(buy=b,stop=s,target1=t,target2=u,risk=risk,atr_ratio=ratio,rr1=rr,
                    rr2=(u-b)/risk,risk_per_100=risk*100,order_fit=fit,
                    fit_breakdown=dict(price_structure=5,rr=5*int(rr>=MIN_RR),atr=atr_points(ratio)),
                    order="paper" if eligible else "skip",
                    reason=",".join(x for x,ok in (("atr_below_0.75",ratio>=MIN_ATR),("rr1_below_1.5",rr>=MIN_RR)) if not ok),
                    entry_kind=ek,entry_anchor=ea,stop_kind=sk,stop_anchor=sa,
                    target1_kind=r1["kind"],target1_anchor=r1["level"],target1_strength=r1["strength"],
                    target2_kind=r2["kind"],target2_anchor=r2["level"],
                    reclaimed_weak_resistances=bypassed)
                key=(b,s,t,u)
                candidates.setdefault(key,p)
        out["candidate_count"]=len(candidates)
        out["eligible_count"]=sum(p["order"]=="paper" for p in candidates.values())
        if not candidates:
            return dict(out,order_fit=0,reason="no_anchored_price_combination")
        best=max(candidates.values(),key=lambda p:(p["order"]=="paper",p["order_fit"],p["buy"],
                     -p["risk"],p["rr1"]))
        return dict(out,**best)
    except (TypeError,ValueError,KeyError,OverflowError) as exc:
        return dict(out,reason="invalid_or_unconfirmed_price_inputs",detail=str(exc))


def score_v3(row, plan, market_score=None):
    # Identical score weights, eligibility, trend and quality caps to v2.
    if plan.get("model")!=V3_MODEL:
        raise ValueError("not a v3 plan")
    try:
        return dict(score_v2(row,plan,market_score),model=V3_MODEL)
    except (KeyError,TypeError,ValueError,OverflowError) as exc:
        return dict(model=V3_MODEL,score=None,max_score=0,rank=None,
                    missing_components=["unverified_source_evaluation"],rank_cap="C",
                    rank_cap_reasons=["unverified_source_evaluation"],
                    official_publication_allowed=False,detail=str(exc))


# v4 only changes research scoring. Price discovery, thresholds, original
# production and older paper results remain unchanged.
V4_MODEL = "merged_chart30_order30_v4"
V4_WEIGHTS = {"chart":30,"sector":25,"market":10,"volume_supply":5,"order_fit":30}


def chart_score_30(row):
    """Unique indicator ownership within a merged chart score.
    Trend (12), strategy-specific price pattern (12), RSI (6).
    Volume is an entry filter/standalone supply score, not chart points.
    All missing inputs remain unavailable, not zero.
    """
    m=row["metrics"]
    strategy=row["primary_strategy"]
    direction=m.get("ma25_direction")
    tr=row.get("trend_summary") or {}
    close,ma25,ma75=(m.get(k) for k in ("close","ma25","ma75"))
    rsi=m.get("rsi14")
    if (direction not in ("up","flat","down") or
        (tr.get("stock_ma25_direction") is not None and direction!=tr["stock_ma25_direction"])
        or not all(number(x,True) for x in (close,ma25,ma75))
        or not number(rsi) or not 0<=rsi<=100):
        return None
    trend=(8 if direction=="up" else 3 if direction=="flat" else 0)+4*int(ma25>ma75)
    momentum=(6 if 55<=rsi<=70 else 5 if 50<=rsi<55 else 4 if 45<=rsi<50
              else 3 if 40<=rsi<45 else 1 if 30<=rsi<40 else 4 if 70<rsi<=75
              else 2 if 75<rsi<=80 else 0)
    # Gap is derived from the same validated base-day close/MA, not scored
    # again in trend or momentum.
    gap=round((close/ma25-1)*100,10)
    if strategy in ("25MA_pullback","reacceleration_pullback"):
        touch,recover=(m.get(k) for k in ("touched_ma25","recovered_ma25"))
        if not isinstance(touch,bool) or not isinstance(recover,bool):
            return None
        if strategy=="25MA_pullback":
            reaction=8 if recover else 4 if touch else 0
            location=4 if 0<=gap<=2 else 2 if -1<=gap<=3 else 0
            pattern_parts={"ma25_reaction":reaction,"pullback_location":location}
        else:
            previous=m.get("previous_close")
            if not number(previous,True):
                return None
            reaction=6 if recover else 3 if touch else 0
            location=3 if -1<=gap<=3 else 0
            pattern_parts={"ma25_reaction":reaction,"pullback_location":location,
                           "price_reacceleration":3*int(close>previous)}
    elif strategy=="initial_breakout_pullback":
        h20,h52=(m.get(k) for k in ("high20","high52"))
        if (not all(number(x,True) for x in (h20,h52)) or
            m.get("high52_available",True) is not True
            or (m.get("data_quality_status")=="warning" and any("high52" in str(f) for f in m.get("data_quality_flags",[])))):
            return None
        g20,g52=round((close/h20-1)*100,10),round((close/h52-1)*100,10)
        pattern_parts={"near_20_session_high":7*int(-4<=g20<=1),
                       "near_52_week_high":5*int(-6<=g52<=1)}
    elif strategy=="volume_initial_catch":
        previous,hi,lo=(m.get(k) for k in ("previous_close","high","low"))
        if not all(number(x,True) for x in (previous,hi,lo)) or not lo<=close<=hi:
            return None
        position=(close-lo)/(hi-lo) if hi>lo else 0
        pattern_parts={"price_advance":6*int(close>previous),
                       "close_position":6 if position>=.7 else 3 if position>=.5 else 0}
    else:
        return None
    pattern=sum(pattern_parts.values())
    return dict(score=trend+pattern+momentum,trend=trend,pattern=pattern,momentum=momentum,
                trend_breakdown={"ma25_direction":8 if direction=="up" else 3 if direction=="flat" else 0,
                                 "ma25_above_ma75":4*int(ma25>ma75)},
                pattern_breakdown=pattern_parts,indicator_ownership="unique_chart_signals_v1")


def order_score_30(plan):
    """Validate v3 plan before scoring. 5 structure + 10 ATR + 10 RR + 5 all-pass.
    Failed ATR/RR gets zero for that component; no assumed price levels.
    """
    if not isinstance(plan,dict) or plan.get("model")!=V3_MODEL:
        return None
    legacy=verified_order_fit(plan)
    if legacy is None:
        return None
    if not all(k in plan for k in ("buy","stop","target1","target2")):
        return dict(score=0,structure=0,atr=0,rr=0,all_pass=0) if legacy==0 else None
    atr=10 if plan["atr_ratio"]>=IDEAL_ATR else 7 if plan["atr_ratio"]>=MIN_ATR else 0
    rr=10 if plan["rr1"]>=MIN_RR else 0
    last=5 if plan["order"]=="paper" else 0
    return dict(score=5+atr+rr+last,structure=5,atr=atr,rr=rr,all_pass=last)


def _score_v4(row, plan, market_score=None):
    """Merged chart 30 / sector 25 / market 10 / supply 5 / order 30.
    Report uncapped score for diagnosis; numerical score and rank obey the
    same existing safety caps. Missing components/directions never produce a
    complete rank. No legacy strategy/technical points or overlap bonus.
    """
    f=row["final_evaluation"]
    b=f["score_breakdown"]
    chart=chart_score_30(row)
    order=order_score_30(plan)
    market=b.get("market") if market_score is None else market_score
    vals={"chart":chart["score"] if chart else None,"sector":b.get("sector"),
          "market":market*10/15 if number(market) and 0<=market<=15 else None,
          "volume_supply":b.get("volume_supply")/2 if number(b.get("volume_supply")) and 0<=b["volume_supply"]<=10 else None,
          "order_fit":order["score"] if order else None}
    parts={k:v if number(v) and 0<=v<=V4_WEIGHTS[k] else None for k,v in vals.items()}
    missing=[k for k,v in parts.items() if v is None]
    maximum=sum(V4_WEIGHTS[k] for k,v in parts.items() if v is not None)
    # Same strategy indicators can produce several hits. Keep hit-count
    # metadata in the source; do not award it again in the merged chart trial.
    raw=round(sum(v for v in parts.values() if v is not None),1) if maximum else None
    tr=row.get("trend_summary") or {}
    directions=(tr.get("stock_ma25_direction") in ("up","down","flat") and
                tr.get("sector_ma25_direction") in ("up","down","flat") and
                tr.get("sector_direction_status") in ("verified","estimated") and
                (row.get("base_date") is None or tr.get("base_date")==row["base_date"]))
    cap,reasons=100,[]
    if order is not None and plan.get("order")!="paper":
        cap=59.9 if order["structure"]==0 else 69.9
        reasons.append("order_not_eligible")
    if plan.get("order")=="paper" and order is not None and plan["atr_ratio"]<IDEAL_ATR:
        cap=min(cap,89.9);reasons.append("atr_below_1.0")
    if tr.get("stock_ma25_direction")==tr.get("sector_ma25_direction")=="down":
        cap=min(cap,69.9);reasons.append("both_ma25_down")
    sf=f.get("safety") or {}
    if sf.get("data_quality_warning") is True or tr.get("sector_direction_status")=="estimated":
        cap=min(cap,79.9);reasons.append("quality_warning_or_estimated_sector")
    if sf.get("strategy_negated") is True:
        cap=min(cap,59.9);reasons.append("strategy_negated")
    if not directions:
        reasons.append("trend_unconfirmed")
    complete=not missing and directions
    # A partial raw sum is not a capped full score; don't normalize or rank.
    final=min(raw,cap) if complete else None
    rank=next(l for cutoff,l in zip((90,80,70,60,50,0),LABELS) if final>=cutoff) if complete else None
    eligible=(complete and plan.get("order")=="paper" and rank in ("S","A","B")
              and "both_ma25_down" not in reasons and "strategy_negated" not in reasons)
    decision="eligible" if eligible else "watch" if not complete and plan.get("order")=="paper" and cap>=70 else "skip"
    return dict(model=V4_MODEL,score=final,raw_score=raw,max_score=maximum,components=parts,
                weights=V4_WEIGHTS,chart_breakdown=chart,order_breakdown=order,
                missing_components=missing,rank=rank,score_cap=cap,cap_reasons=reasons,
                entry_decision=decision,bonus=0,official_publication_allowed=False)

def score_v4(row,plan,market_score=None):
    try:
        return _score_v4(row,plan,market_score)
    except (KeyError,TypeError,ValueError,OverflowError) as exc:
        return dict(model=V4_MODEL,score=None,raw_score=None,max_score=0,
                    components={k:None for k in V4_WEIGHTS},weights=V4_WEIGHTS,
                    missing_components=list(V4_WEIGHTS),chart_breakdown=None,order_breakdown=None,
                    rank=None,score_cap=None,cap_reasons=["unverified_source_evaluation"],
                    entry_decision="skip",bonus=0,official_publication_allowed=False,detail=str(exc))


# Shared extraction contract. The production threshold values are identical to
# the previous four screener functions. A broad hit and an entry-confirmed
# pattern are deliberately distinct states.
V5_MODEL="strategy_specific_aligned_v5"
SCREEN_RULES={
    "25MA_pullback": {
        "close":(1000,4000),"high52_gap_pct":(-8,-3),"avg_turnover_5d":(1_000_000_000,None),
        "volume_ratio_20d":(1.2,2.0),"ma5_gap_pct":(0,None),"ma25_gap_pct":(-2,3)},
    "reacceleration_pullback":{
        "close":(700,4000),"high52_gap_pct":(-10,-3),"avg_turnover_5d":(1_500_000_000,None),
        "volume_ratio_prev":(1.2,2.5),"ma25_gap_pct":(-3,5),"rsi14":(45,60),"volume":(1_500_000,None)},
    "initial_breakout_pullback":{
        "close":(1000,5000),"high52_gap_pct":(-6,1),"avg_turnover_5d":(1_500_000_000,None),
        "volume_ratio_prev":(1.3,2.5),"ma25_gap_pct":(0,8),"rsi14":(50,65)},
    "volume_initial_catch":{
        "close":(700,4000),"high52_gap_pct":(-5,2),"avg_turnover_5d":(1_500_000_000,None),
        "volume_ratio_prev":(.8,None),"ma25_gap_pct":(0,3),"rsi14":(45,55),"volume":(1_500_000,None)},
}
V5_CHART_WEIGHTS={"25MA_pullback":(12,14,4),"reacceleration_pullback":(10,15,5),
                  "initial_breakout_pullback":(10,16,4),"volume_initial_catch":(8,16,6)}
# Ideal RSI bands are contained in the actual screener's RSI filter when
# present. No artificial credit for a value which could not pass extraction.
V5_RSI_IDEAL={"25MA_pullback":(45,60),"reacceleration_pullback":(48,60),
              "initial_breakout_pullback":(55,65),"volume_initial_catch":(48,55)}


def screen_match(metrics,strategy):
    from numbers import Real
    failures=[];missing=[]
    for k,(lo,hi) in SCREEN_RULES[strategy].items():
        value=metrics.get(k)
        if isinstance(value,bool) or not isinstance(value,Real) or not math.isfinite(value):
            missing.append(k)
        elif (lo is not None and value<lo) or (hi is not None and value>hi):
            failures.append(k)
    return dict(strategy=strategy,matched=not failures and not missing,
                outside_limits=failures,missing_fields=missing)


def screen_frame(metrics,strategy,limit=None):
    """Exactly the existing inclusive filters on valid finite inputs."""
    if metrics.empty:
        return metrics.copy()
    rules=SCREEN_RULES[strategy]
    missing=set(rules)-set(metrics.columns)
    if missing:
        raise KeyError("missing screen columns: "+",".join(sorted(missing)))
    # Use same predicate for DataFrame selection and paper strategy scoring.
    selected=metrics.apply(lambda r:screen_match(r,strategy)["matched"],axis=1)
    out=metrics[selected].copy().sort_values("avg_turnover_5d",ascending=False)
    return out if limit is None else out.head(limit)


def _reaction(bar, previous):
    o,h,l,c,_=bar
    lower_wick=min(o,c)-l
    body=abs(c-o)
    # A completed positive candle or a meaningful lower wick, with an
    # improving close; a flat candle does not manufacture a reaction.
    return (c>previous and c>o) or (h>l and lower_wick>0 and lower_wick>=max(body,(h-l)*.25))


def _prior_wave(window):
    # A prior completed upswing, with at least two earlier bars and two
    # completed later bars. Do not use the current candle as the prior peak.
    peak_i=max(range(2,18),key=lambda i:(window[i][1],i))
    peak=window[peak_i][1]
    prior_low=min(x[2] for x in window[:peak_i])
    dip=min(x[2] for x in window[peak_i+1:])
    return (peak/prior_low-1)*100,(1-dip/peak)*100


def _breakout_structure(window,atr):
    """Evaluate a completed breakout above a prior 10-session range, then retest.
    No bar after the base date and no inferred intraday order.
    """
    best=None
    for i in range(10,20):
        preceding=window[i-10:i]
        upper=max(x[1] for x in preceding)
        lower=min(x[2] for x in preceding)
        close=window[i][3]
        if close<=upper:
            continue
        after=window[i+1:]
        compact=upper-lower<=5*atr
        nearby=abs(window[-1][3]-upper)<=1.5*atr
        holds=all(x[3]>=upper-.25*atr for x in after) and window[-1][3]>=upper
        retest=bool(after) and holds and any(x[2]<=upper+.25*atr and x[3]>=upper for x in after)
        candidate=dict(level=upper,range_compact=compact,near_range_upper=nearby,
                       breakout_confirmed=True,retest_confirmed=retest,breakout_index=i)
        key=(retest,compact and nearby,i)
        if best is None or key>best[0]:
            best=(key,candidate)
    if best:
        return best[1]
    prior=window[-11:-1]
    upper=max(x[1] for x in prior);lower=min(x[2] for x in prior)
    return dict(level=upper,range_compact=upper-lower<=5*atr,
                near_range_upper=abs(window[-1][3]-upper)<=1.5*atr,
                breakout_confirmed=False,retest_confirmed=False,breakout_index=None)


def chart_score_v5(row,window,atr):
    """Strategy-specific 30-point chart, passing the same screening contract.
    Post-screen confirmation is a separate trade gate, not a second volume score.
    All additional pattern evidence comes from completed, validated bars.
    """
    m=row["metrics"];strategy=row["primary_strategy"]
    screen=screen_match(m,strategy)
    if not screen["matched"] or not valid_window(row,window,atr):
        return None
    close,ma25,ma75,rsi=(m.get(k) for k in ("close","ma25","ma75","rsi14"))
    direction=m.get("ma25_direction");tr=row.get("trend_summary") or {}
    if (direction not in ("up","flat","down") or
        (tr.get("stock_ma25_direction") is not None and direction!=tr["stock_ma25_direction"]) or
        not all(number(x,True) for x in (close,ma25,ma75)) or not number(rsi) or not 0<=rsi<=100):
        return None
    # The stock's reported daily price and ratios must be consistent with the
    # observed completed bars; 20-session high/low/ATR already validated.
    for actual,reported in ((window[-1][0],m.get("open")),(window[-1][1],m.get("high")),
                            (window[-2][3],m.get("previous_close")),
                            (window[-1][4],m.get("volume")),
                            (window[-1][4]/window[-2][4],m.get("volume_ratio_prev"))):
        if not number(reported,True) or not math.isclose(actual,reported,rel_tol=1e-5,abs_tol=.01):
            return None
    gap=round((close/ma25-1)*100,10)
    if not math.isclose(gap,m.get("ma25_gap_pct"),abs_tol=.01):
        return None
    tw,pw,rw=V5_CHART_WEIGHTS[strategy]
    slope_max={"25MA_pullback":8,"reacceleration_pullback":7,
               "initial_breakout_pullback":7,"volume_initial_catch":5}[strategy]
    trend_parts={"ma25_direction":slope_max if direction=="up" else slope_max/2 if direction=="flat" else 0,
                 "ma25_above_ma75":(tw-slope_max)*int(ma25>ma75)}
    ideal_lo,ideal_hi=V5_RSI_IDEAL[strategy]
    # Three-step fit, nested in the exact source range. Other RSI values
    # remain available to broad 25MA screening, with lower/no points only.
    momentum=rw if ideal_lo<=rsi<=ideal_hi else rw/2 if ideal_lo-5<=rsi<=ideal_hi+5 else 0
    evidence={};gate={}
    trend_ready=(direction in ("up","flat") if strategy=="volume_initial_catch" else direction=="up")
    gate["strategy_trend_direction"]=trend_ready
    if strategy!="volume_initial_catch":
        gate["ma25_above_ma75"]=ma25>ma75
    bar,prev=window[-1],window[-2]
    positive=_reaction(bar,prev[3])
    if strategy=="25MA_pullback":
        touch,recover=m.get("touched_ma25"),m.get("recovered_ma25")
        if not isinstance(touch,bool) or not isinstance(recover,bool):
            return None
        pattern_parts={"ma25_reaction":6 if recover else 3 if touch else 0,
                       "near_ma25":5 if 0<=gap<=2 else 3 if -2<=gap<=3 else 0,
                       "reversal_candle":3*int(positive)}
        # A confirmed rebound is the preferred score; a future touch can
        # still be waited for if price has not fallen through the 25MA.
        gate["ma25_support_not_broken"]=close>=ma25
        gate["rsi_not_overheated"]=rsi<75
    elif strategy=="reacceleration_pullback":
        ascent,depth=_prior_wave(window)
        reaction=7 if close>prev[1] else 4 if close>prev[3] and positive else 0
        pattern_parts={"prior_upswing":4 if ascent>=3 else 2 if ascent>=1.5 else 0,
                       "controlled_pullback":4 if 3<=depth<=8 else 2 if 1.5<=depth<=10 else 0,
                       "reacceleration":reaction}
        evidence.update(prior_ascent_pct=ascent,pullback_depth_pct=depth)
        gate["prior_upswing_observed"]=ascent>=1.5
        gate["controlled_pullback_observed"]=1.5<=depth<=10
        gate["reacceleration_observed"]=reaction>0
    elif strategy=="initial_breakout_pullback":
        z=_breakout_structure(window,atr)
        pattern_parts={"range_structure":5 if z["range_compact"] and z["near_range_upper"] else 3 if z["near_range_upper"] else 0,
                       "breakout_confirmed":6*int(z["breakout_confirmed"]),
                       "retest_confirmed":5*int(z["retest_confirmed"])}
        gate["confirmed_breakout_and_retest"]=z["breakout_confirmed"] and z["retest_confirmed"]
        gate["near_breakout_level"]=z["near_range_upper"]
        evidence["breakout_structure"]=z
    else:
        hi,lo=bar[1],bar[2]
        position=(close-lo)/(hi-lo) if hi>lo else 0
        short_upper=max(x[1] for x in window[-6:-1])
        pattern_parts={"price_advance":6*int(close>prev[3]),
                       "close_position":5 if position>=.7 else 3 if position>=.5 else 0,
                       "short_range_escape":5 if close>short_upper else 3 if close>=short_upper-.25*atr else 0}
        # Old screen .8 is a broad prefilter, not confirmed volume expansion.
        # Use a real previous-day comparison; do not mislabel the existing
        # 20-days-ago ratio as a 20-day mean. Confirmed volume receives no
        # chart points because supply is already a separate five-point score.
        gate["volume_expansion_confirmed"]=m["volume_ratio_prev"]>=1.2
        gate["positive_price_response"]=close>prev[3]
        evidence.update(close_position=position,short_range_upper=short_upper)
    trend=sum(trend_parts.values());pattern=sum(pattern_parts.values())
    if not (0<=trend<=tw and 0<=pattern<=pw and 0<=momentum<=rw):
        raise ValueError("v5 chart weights violated")
    return dict(score=trend+pattern+momentum,trend=trend,pattern=pattern,momentum=momentum,
                weights={"trend":tw,"pattern":pw,"momentum":rw},trend_breakdown=trend_parts,
                pattern_breakdown=pattern_parts,rsi_ideal=list(V5_RSI_IDEAL[strategy]),
                screen_contract=screen,entry_confirmation=gate,entry_confirmed=all(gate.values()),
                evidence=evidence,indicator_ownership="strategy_specific_unique_signals_v5")


def score_v5(row,plan,window,atr,market_score=None):
    """Same 30/25/10/5/30 totals; reuse existing no-entry cap and replace the
    old common chart score with the strategy-specific score only."""
    baseline=score_v4(row,plan,market_score)
    try:
        chart=chart_score_v5(row,window,atr)
        contract=screen_match(row["metrics"],row["primary_strategy"])
        parts=dict(baseline["components"])
        parts["chart"]=chart["score"] if chart else None
        missing=[k for k,v in parts.items() if v is None]
        maximum=sum(V4_WEIGHTS[k] for k,v in parts.items() if v is not None)
        raw=round(sum(v for v in parts.values() if v is not None),1) if maximum else None
        reasons=list(baseline["cap_reasons"])
        cap=baseline.get("score_cap")
        if cap is None:
            cap=59.9
        if not contract["matched"]:
            cap=min(cap,59.9);reasons.append("screen_contract_not_matched")
        if chart and not chart["entry_confirmed"]:
            cap=min(cap,69.9);reasons.extend(k for k,ok in chart["entry_confirmation"].items() if not ok)
        complete=not missing and "trend_unconfirmed" not in reasons and contract["matched"]
        final=min(raw,cap) if complete else None
        rank=next(l for cutoff,l in zip((90,80,70,60,50,0),LABELS) if final>=cutoff) if complete else None
        eligible=(complete and chart["entry_confirmed"] and plan.get("order")=="paper" and rank in ("S","A","B"))
        decision="eligible" if eligible else "watch" if not complete and chart and chart["entry_confirmed"] and plan.get("order")=="paper" and cap>=70 else "skip"
        return dict(baseline,model=V5_MODEL,score=final,raw_score=raw,max_score=maximum,
                    components=parts,chart_breakdown=chart,screen_contract=contract,
                    missing_components=missing,rank=rank,score_cap=cap,cap_reasons=reasons,
                    entry_decision=decision,official_publication_allowed=False)
    except (KeyError,TypeError,ValueError,OverflowError) as exc:
        return dict(baseline,model=V5_MODEL,score=None,raw_score=None,max_score=0,
                    components={k:None for k in V4_WEIGHTS},missing_components=list(V4_WEIGHTS),rank=None,
                    chart_breakdown=None,score_cap=None,cap_reasons=["unverified_strategy_inputs"],
                    entry_decision="skip",detail=str(exc),official_publication_allowed=False)


def evaluate_v5_strategies(row,atr,window,market_score=None):
    """Independently evaluate every strategy meeting the *same* source
    filters, including an uncapped 25MA hit on a stock from another strategy.
    Never score an unverified or nonmatching strategy as a candidate.
    """
    m=row["metrics"];contracts=[screen_match(m,k) for k in SCREEN_RULES]
    alternatives=[]
    for contract in contracts:
        if not contract["matched"]:
            continue
        candidate=dict(row,primary_strategy=contract["strategy"])
        plan=plan_v3(candidate,atr,window)
        ev=score_v5(candidate,plan,window,atr,market_score)
        alternatives.append(dict(strategy=contract["strategy"],plan=plan,evaluation=ev))
    if alternatives:
        def key(x):
            e=x["evaluation"]
            return (e["entry_decision"]=="eligible",e["score"] is not None,e["max_score"],
                    e["score"] if e["score"] is not None else e["raw_score"] if e["raw_score"] is not None else -1)
        best=max(alternatives,key=key)
    else:
        candidate=row
        plan=dict(model=V3_MODEL,order="skip",order_fit=None,reason="no_matching_screen",
                  official_publication_allowed=False)
        best=dict(strategy=row["primary_strategy"],plan=plan,evaluation=score_v5(candidate,plan,window,atr,market_score))
    return dict(**best,matched_strategies=[x["strategy"] for x in contracts if x["matched"]],
                screen_contracts=contracts,alternatives=alternatives)
