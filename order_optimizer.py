"""Trial v2: support-anchored unattended limit plans and order-fit scoring.

No brokerage integration. All levels are known by the base session; all outputs
are research only. Existing official scores and plans are untouched.
"""
import math
from fractions import Fraction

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


STRATEGY_ENTRY_MODEL = "strategy_observed_entry_v1"
STRATEGY_ENTRY_WIDE_MODEL = "strategy_observed_entry_wide_v1"
# Predeclared *maximum extension*; no synthetic buy at an ATR offset.
STRATEGY_ENTRY_EXTENSIONS = {"25MA_pullback":.25,"reacceleration_pullback":.50,
                             "initial_breakout_pullback":.50,"volume_initial_catch":.50}


STRATEGY_ENTRY_WIDE_EXTENSIONS = {"25MA_pullback":.60,"reacceleration_pullback":.75,
                                  "initial_breakout_pullback":.75,"volume_initial_catch":.75}


def strategy_entry_evidence(row,window,atr,ceiling,wide=False):
    """Only actual completed-candle supports (or confirmed range retest).
    The extension above the old basis is a cap, not a proposed price.
    """
    m=row["metrics"]; st=row["primary_strategy"]; close=m["close"]; ma25=m["ma25"]
    if not valid_window(row,window,atr) or not screen_match(m,st)["matched"]:
        return []
    extension=(STRATEGY_ENTRY_WIDE_EXTENSIONS if wide else STRATEGY_ENTRY_EXTENSIONS)[st]
    model=STRATEGY_ENTRY_WIDE_MODEL if wide else STRATEGY_ENTRY_MODEL
    cap=ceiling+extension*atr
    candidates=[]
    if st=="initial_breakout_pullback":
        z=_breakout_structure(window,atr)
        if z["breakout_confirmed"] and z["retest_confirmed"] and z["range_compact"] and z["near_range_upper"]:
            level=z["level"]
            candidates=[(i,b[2],"confirmed_range_retest_low") for i,b in enumerate(window)
                        if i>z["breakout_index"] and level<=b[2]<=level+.25*atr and b[3]>=level]
    elif st=="volume_initial_catch":
        if close>window[-2][3] and window[-1][4]>=1.2*window[-2][4]:
            candidates=[(19,window[-1][2],"volume_expansion_session_low")]
    elif st=="reacceleration_pullback":
        if close>window[-2][3]:
            candidates=[(i,window[i][2],"reacceleration_recent_low") for i in (18,19)]
    elif st=="25MA_pullback":
        candidates=[(i,window[i][2],"ma25_reaction_low") for i in (18,19)
                    if ma25<=window[i][2]<=ma25+extension*atr]
    out=[]
    for i,anchor,kind in candidates:
        # Must see a completed recovery away from the observed low.
        bar=window[i]
        if not (window[i][3]>=bar[2]+.15*atr and ma25<=anchor<close):
            continue
        b=tick_floor(anchor)
        if not (ceiling<b<=cap and ma25<=b<close and close-b<=2*atr):
            continue
        if st=="initial_breakout_pullback" and b<z["level"]:
            continue
        out.append(dict(kind=kind,bar_index=i,entry_anchor=anchor,entry_price=b,
                        old_ceiling=ceiling,extension_cap=cap,
                        extension_atr=(b-ceiling)/atr,model=model,
                        official_publication_allowed=False))
    return out


ROLE_REVERSAL_MODEL = "confirmed_resistance_retest_v1"
ROLE_CLOSE_MARGIN_ATR = .10
ROLE_RETEST_BAND_ATR = .15


def resistance_retest_evidence(window, atr, resistance):
    """Research-only evidence from the same completed 20 daily candles.
    Never unblocks an overhead resistance for an entry at/below that level.
    Estimated bands require two historical separated candle rejections;
    confirmed pivots must be known before the two breakout closes.
    """
    if (not number(atr, True) or not isinstance(window, list) or len(window)!=20
            or any(not isinstance(b,(tuple,list)) or len(b)!=5
                   or not all(number(x,True) for x in b)
                   or not b[2]<=min(b[0],b[3])<=max(b[0],b[3])<=b[1] for b in window)):
        return []
    result=[]
    for r in resistance:
        kind=r.get("kind")
        level=r.get("level")
        if (r.get("strength")!="strong" or not number(level,True)
                or kind not in ("confirmed_daily_pivot_high","estimated_volume_resistance")
                or level>=max(b[1] for b in window)):
            continue
        margin=ROLE_CLOSE_MARGIN_ATR*atr
        band=ROLE_RETEST_BAND_ATR*atr
        evidence=dict(level=level, original_kind=kind, status="no_confirmed_breakout",
                      model=ROLE_REVERSAL_MODEL, official_publication_allowed=False)
        # Require latest uninterrupted closes above the breakout margin.
        start=20
        while start>0 and window[start-1][3]>level+margin:
            start-=1
        if start==0 or start>18:
            result.append(evidence)
            continue
        if kind=="confirmed_daily_pivot_high":
            # The pivot's two confirming bars must predate breakout start.
            formation=[]
            for i in range(2,min(18,start-2)):
                if window[i][1]!=level:
                    continue
                neighbor=[window[j][1] for j in (i-2,i-1,i+1,i+2)]
                if level>max(neighbor) and level-max(min(neighbor[:2]),min(neighbor[2:]))>=.25*atr:
                    formation.append(i)
        else:
            # A daily typical-price band is only an estimate. Independently
            # require two *pre-breakout* separated actual candle rejections.
            formation=[]
            for i,bar in enumerate(window[:start]):
                if (abs(bar[1]-level)<=.2*atr and bar[3]<=level-.15*atr
                        and (not formation or i-formation[-1]>=2)):
                    formation.append(i)
            if len(formation)<2:
                formation=[]
        if not formation:
            result.append(dict(evidence,status="resistance_not_verified_before_breakout"))
            continue
        evidence.update(formation_indices=formation,breakout_indices=[start,start+1])
        # Retest must come AFTER the two close confirmations; require a
        # subsequent completed close, and reject later support violations.
        if any(b[2]<level-band for b in window[start+2:]):
            result.append(dict(evidence,status="support_breached_after_breakout"))
            continue
        retests=[i for i in range(start+2,19)
                 if level-band<=window[i][2]<=level+band
                 and window[i+1][3]>=window[i][3]]
        if not retests:
            result.append(dict(evidence,status="no_completed_retest_and_followthrough"))
            continue
        i=retests[-1]
        # Entry rests at/above the old resistance, never buys its underside.
        # Stop is based on the actually observed retest low or old level,
        # whichever is lower; no ATR-generated stop.
        entry_anchor=max(level,window[i][2])
        if entry_anchor>30000:
            result.append(dict(evidence,status="unsupported_entry_price"))
            continue
        grid=_grid_interval(Fraction(str(entry_anchor)),Fraction(str(level+band)))
        if not grid:
            result.append(dict(evidence,status="no_supported_tick_above_support"))
            continue
        result.append(dict(evidence,status="confirmed_support",retest_index=i,
                           retest_low=window[i][2],retest_close=window[i][3],
                           followthrough_index=i+1,followthrough_close=window[i+1][3],
                           entry_anchor=entry_anchor,entry_price=grid[0]["lower"],
                           stop_anchor=min(level,window[i][2])))
    return result


PRICE_FEASIBILITY_MODEL = "fixed_stop_target_diagnostic_v1"


def _grid_interval(lower, upper):
    """Inclusive interval on the existing conservative price grid, not an
    exchange/broker tick-size assertion. Boundaries use exact arithmetic."""
    ranges = []
    for start, end, step in ((1, 3000, 1), (3005, 5000, 5), (5010, 30000, 10)):
        first = max(start, math.ceil(lower / step) * step)
        last = min(end, math.floor(upper / step) * step)
        if first <= last:
            ranges.append(dict(lower=first, upper=last, step=step))
    return ranges


def fixed_price_feasibility(stop, target1, atr, entry_floor=None, entry_ceiling=None):
    """Diagnostic only: hold stop and first target fixed and solve both gates.
    A theoretical/tick interval is NOT a price plan: a different buy may
    change the first blocking resistance and need a new support/stop anchor.
    """
    out = dict(model=PRICE_FEASIBILITY_MODEL, scope="fixed_stop_target_only",
               diagnostic_only=True, official_publication_allowed=False,
               min_atr=MIN_ATR, max_atr=MAX_ATR, min_rr=MIN_RR,
               anchor_validated=False, resistance_remapped=False)
    values = (stop, target1, atr)
    if (not all(number(x, True) for x in values) or not stop < target1 <= 30000
            or (entry_floor is None) != (entry_ceiling is None)
            or (entry_floor is not None and not all(number(x) for x in
                                                     (entry_floor, entry_ceiling)))):
        return dict(out, status="unavailable", reason="invalid_or_missing_fixed_levels")
    s, t, a = map(lambda x: Fraction(str(x)), values)
    amin, amax, rr = map(lambda x: Fraction(str(x)), (MIN_ATR, MAX_ATR, MIN_RR))
    lower = s + amin*a
    upper = min(s + amax*a, (t + rr*s)/(1+rr))
    required = (1+rr)*amin*a
    out.update(stop=stop, target1=target1, atr14=atr,
               continuous_lower=float(lower), continuous_upper=float(upper),
               actual_span_atr=float((t-s)/a), required_span_atr=float(required/a),
               span_shortfall=float(max(0, required-(t-s))),
               continuous_exists=lower<=upper,
               tick_ranges=[], entry_limited_tick_ranges=None)
    if lower > upper:
        return dict(out, status="fixed_levels_incompatible")
    grid = _grid_interval(lower, upper)
    out["tick_ranges"] = grid
    if not grid:
        return dict(out, status="no_supported_tick")
    if entry_floor is not None:
        lower = max(lower, Fraction(str(entry_floor)))
        upper = min(upper, Fraction(str(entry_ceiling)))
        clipped = _grid_interval(lower, upper)
        out.update(entry_limited_tick_ranges=clipped,
                   entry_floor=entry_floor, entry_ceiling=entry_ceiling)
        if not clipped:
            return dict(out, status="outside_entry_bounds")
    return dict(out, status="theoretical_tick_interval")


def _price_search_diagnostic(plan, stages, pairs, bounds):
    """Summarize original search, never choose or alter a candidate."""
    result = dict(model=PRICE_FEASIBILITY_MODEL, diagnostic_only=True,
                  official_publication_allowed=False, stages=stages.copy(),
                  price_candidate_count=plan["candidate_count"],
                  price_eligible_count=plan["eligible_count"])
    if not bounds:
        return dict(result, status="not_evaluated", reason=plan.get("reason"))
    result["entry_bounds"] = bounds.copy()
    result["anchored_pairs_examined"] = len(pairs)
    result["pairs_with_continuous_room"] = sum(
        fixed_price_feasibility(s, t, plan["atr14"])["continuous_exists"] for s,t in pairs)
    if plan["candidate_count"] == 0:
        # Sequential blockers: stage counts refer to entry/stop variants, not
        # unique prices or stocks. No assertion about unsearched anchors.
        reason = next((why for key, why in (
            ("entries_in_bounds", "no_entry_anchor_in_bounds"),
            ("entries_with_target1", "no_first_target_above_entry"),
            ("entries_with_target2", "no_observed_second_target"),
            ("anchored_stop_variants", "no_anchored_stop"),
            ("stop_variants_within_max_atr", "all_anchored_stops_too_far"),
        ) if not stages[key]), "no_complete_price_combination")
        if plan.get("reason") != "no_anchored_price_combination":
            reason = plan.get("reason")
        return dict(result, status="no_anchored_plan", reason=reason)
    f = fixed_price_feasibility(plan["stop"], plan["target1"], plan["atr14"],
                               max(bounds["floor"], plan["stop_anchor"]), bounds["ceiling"])
    result["selected_pair"] = f
    result["status"] = (
        "price_gate_pass" if plan["order"] == "paper" else
        "all_examined_pairs_incompatible" if not result["pairs_with_continuous_room"] else
        "selected_pair_" + f["status"] if f["status"] != "theoretical_tick_interval" else
        "no_eligible_anchored_entry")
    return result


def plan_v3(row, atr, window=None):
    """Original selection and scoring, plus read-only price feasibility metadata."""
    return _plan_with_diagnostics(row,atr,window,False)


def plan_role_reversal_trial(row, atr, window=None):
    """Independent paper variant; baseline price candidates remain available."""
    return _plan_with_diagnostics(row,atr,window,True)


def plan_strategy_entry_trial(row,atr,window=None):
    """One-factor shadow: add strategy-specific observed entries only."""
    return _plan_with_diagnostics(row,atr,window,False,"strategy_entry")


def plan_strategy_entry_wide_trial(row,atr,window=None):
    return _plan_with_diagnostics(row,atr,window,False,"strategy_entry_wide")


def _plan_with_diagnostics(row,atr,window,role_trial,strategy_trial=False):
    stages = dict(entries_total=0, entries_in_bounds=0, entries_with_target1=0,
                  entries_with_target2=0, anchored_stop_variants=0,
                  stop_variants_within_max_atr=0)
    pairs, bounds = set(), {}
    plan = _plan_v3(row, atr, window, stages, pairs, bounds, role_trial,strategy_trial)
    try:
        diagnostic = _price_search_diagnostic(plan, stages, pairs, bounds)
    except (ValueError, TypeError, KeyError, OverflowError, ZeroDivisionError):
        diagnostic = dict(model=PRICE_FEASIBILITY_MODEL, diagnostic_only=True,
                          official_publication_allowed=False, status="unavailable",
                          reason="diagnostic_input_invalid")
    plan=dict(plan, price_feasibility=diagnostic)
    if role_trial:
        plan.setdefault("role_reversal",dict(model=ROLE_REVERSAL_MODEL,official_publication_allowed=False,
                                              evidence=[],entry_variants_in_bounds=0,
                                              added_candidates=0,added_eligible_candidates=0,
                                              status="not_evaluated"))
    if strategy_trial:
        plan.setdefault(strategy_trial,dict(model=(STRATEGY_ENTRY_WIDE_MODEL if strategy_trial=="strategy_entry_wide" else STRATEGY_ENTRY_MODEL),official_publication_allowed=False,
                                               status="not_evaluated",evidence=[],added_candidates=0,
                                               added_eligible_candidates=0))
    return plan


def _plan_v3(row, atr, window, stages, pairs, bounds, role_trial=False,strategy_trial=False):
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
        bounds.update(floor=max(floor,close-2*atr,
                                m["ma25"] if strategy=="initial_breakout_pullback" else 0),
                      ceiling=ceiling)
        unique_entries=sorted(set(entries))
        role_entries={}
        role_info=None
        if role_trial:
            evidence=resistance_retest_evidence(window,atr,resist)
            role_info=dict(model=ROLE_REVERSAL_MODEL,official_publication_allowed=False,
                           evidence=evidence,entry_variants_in_bounds=0,
                           added_candidates=0,added_eligible_candidates=0,status="evaluated")
            out["role_reversal"]=role_info
            for e in evidence:
                if e["status"]!="confirmed_support":
                    continue
                key=(e["entry_price"],"confirmed_role_reversal_support",e["entry_anchor"])
                # Same price/anchor may have several evidence records; prefer
                # the latest retest, then the higher original level.
                prev=role_entries.get(key)
                if prev is None or (e["retest_index"],e["level"])>(prev["retest_index"],prev["level"]):
                    role_entries[key]=e
            # Original combinations first; identical prices never displace
            # a baseline combination or change its metadata.
            unique_entries+=sorted(role_entries)
            for key,e in role_entries.items():
                b=key[0]
                e["entry_in_bounds"]=(0<b<=ceiling and b>=floor and close-b<=2*atr
                                       and (strategy!="initial_breakout_pullback" or b>=m["ma25"]))
        strategy_entries={}
        strategy_info=None
        if strategy_trial:
            wide=strategy_trial=="strategy_entry_wide"
            evidence=strategy_entry_evidence(row,window,atr,ceiling,wide)
            strategy_info=dict(model=STRATEGY_ENTRY_WIDE_MODEL if wide else STRATEGY_ENTRY_MODEL,official_publication_allowed=False,
                               evidence=evidence,added_candidates=0,added_eligible_candidates=0,
                               status="evaluated")
            out[strategy_trial]=strategy_info
            for e in evidence:
                strategy_entries[(e["entry_price"],e["kind"],e["entry_anchor"])]=e
            unique_entries+=sorted(strategy_entries)
            if strategy_entries:
                bounds["ceiling"]=max(ceiling,max(k[0] for k in strategy_entries))
        stages["entries_total"]=len(unique_entries)
        for b,ek,ea in unique_entries:
            strategy_anchor=strategy_entries.get((b,ek,ea))
            if not 0<b<close or (strategy_anchor is None and (b>ceiling or b<floor)) or close-b>2*atr:
                continue
            if strategy=="initial_breakout_pullback" and b<m["ma25"]:
                continue
            stages["entries_in_bounds"]+=1
            role=role_entries.get((b,ek,ea))
            if role is not None:
                role_info["entry_variants_in_bounds"]+=1
            blockers=[(below(r["level"]),r) for r in resist if r["level"]>b and r["blocking"]]
            if not blockers:
                continue
            t,r1=min(blockers,key=lambda z:(z[0],z[1]["level"],z[1]["kind"]))
            if t<=b:
                continue
            stages["entries_with_target1"]+=1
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
            stages["entries_with_target2"]+=1
            bypassed=[r for r in resist if b<r["level"]<r1["level"] and r["reclaimed"]]
            entry_stops=stops
            if role is not None:
                anchor=role["stop_anchor"]
                entry_stops=[(below(anchor),"confirmed_role_reversal_stop",anchor),
                             (tick_floor(anchor*.995),"confirmed_role_reversal_stop_buffered",anchor)] if anchor>1 else []
            for s,sk,sa in sorted(set(entry_stops)):
                if not 0<s<b or not s<ea or not sa<=b:
                    continue
                stages["anchored_stop_variants"]+=1
                pairs.add((s,t))
                risk=b-s
                ratio=risk/atr
                if ratio>MAX_ATR:
                    continue
                stages["stop_variants_within_max_atr"]+=1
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
                if role is not None and key not in candidates:
                    p["confirmed_role_reversal"]=role.copy()
                    role_info["added_candidates"]+=1
                    role_info["added_eligible_candidates"]+=int(eligible)
                if strategy_anchor is not None and key not in candidates:
                    p["strategy_entry_evidence"]=strategy_anchor.copy()
                    strategy_info["added_candidates"]+=1
                    strategy_info["added_eligible_candidates"]+=int(eligible)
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


# v6: one ownership for actual traded volume/liquidity (strategy fit);
# credit balances get a separate five-point block. Formal scores stay intact.
V6_MODEL="strategy_volume_credit_v6"
V6_WEIGHTS={"chart":30,"sector":25,"market":10,"credit":5,"order_fit":30}
V6_CHART_WEIGHTS={
    "25MA_pullback":dict(trend=10,pattern=12,momentum=3,volume_liquidity=5),
    "reacceleration_pullback":dict(trend=8,pattern=12,momentum=4,volume_liquidity=6),
    "initial_breakout_pullback":dict(trend=8,pattern=13,momentum=3,volume_liquidity=6),
    "volume_initial_catch":dict(trend=6,pattern=10,momentum=4,volume_liquidity=10),
}
V6_CHART_SUBWEIGHTS={
    "25MA_pullback":dict(trend=(7,3),pattern=(5,4,3)),
    "reacceleration_pullback":dict(trend=(6,2),pattern=(3,3,6)),
    "initial_breakout_pullback":dict(trend=(6,2),pattern=(4,5,4)),
    "volume_initial_catch":dict(trend=(4,2),pattern=(4,3,3)),
}
V5_PATTERN_MAX={
    "25MA_pullback":dict(ma25_reaction=6,near_ma25=5,reversal_candle=3),
    "reacceleration_pullback":dict(prior_upswing=4,controlled_pullback=4,reacceleration=7),
    "initial_breakout_pullback":dict(range_structure=5,breakout_confirmed=6,retest_confirmed=5),
    "volume_initial_catch":dict(price_advance=6,close_position=5,short_range_escape=5),
}
V6_VOLUME_THRESHOLDS={
    "25MA_pullback":dict(field="volume_ratio_20d",full_at=1.5,max_points=3),
    "reacceleration_pullback":dict(field="volume_ratio_prev",full_at=1.5,max_points=4),
    "initial_breakout_pullback":dict(field="volume_ratio_prev",full_at=1.6,max_points=4),
    "volume_initial_catch":dict(field="volume_ratio_prev",full_at=1.5,max_points=8),
}


def chart_score_v6(row,window,atr,v5_chart=None):
    """Reallocate the same 30 points; reuse only the confirmed v5 evidence.
    Compare volume with the *same* screening field, not a different metric.
    Turnover gets limited liquidity points, not a directional claim.
    """
    old=v5_chart if v5_chart is not None else chart_score_v5(row,window,atr)
    m=row["metrics"];strategy=row["primary_strategy"]
    if not old or not screen_match(m,strategy)["matched"] or not valid_window(row,window,atr):
        return None
    weights=V6_CHART_WEIGHTS[strategy];sub=V6_CHART_SUBWEIGHTS[strategy]
    old_slope={"25MA_pullback":8,"reacceleration_pullback":7,
               "initial_breakout_pullback":7,"volume_initial_catch":5}[strategy]
    tw,pw,rw=V5_CHART_WEIGHTS[strategy]
    ts=old["trend_breakdown"]
    trend_parts={"ma25_direction":ts["ma25_direction"]*sub["trend"][0]/old_slope,
                 "ma25_above_ma75":ts["ma25_above_ma75"]*sub["trend"][1]/(tw-old_slope)}
    pm=V5_PATTERN_MAX[strategy]
    pattern_parts={k:old["pattern_breakdown"][k]*w/pm[k] for k,w in zip(pm,sub["pattern"])}
    momentum=old["momentum"]*weights["momentum"]/rw
    v=V6_VOLUME_THRESHOLDS[strategy];field=v["field"];value=m[field]
    if field=="volume_ratio_20d":
        # Historical production schema is 20 sessions AGO, not a mean.
        prior=m.get("volume_20d_ago")
        if not number(prior,True) or not math.isclose(m["volume"]/prior,value,rel_tol=1e-5,abs_tol=.00001):
            return None
    minimum,maximum=SCREEN_RULES[strategy][field]
    if strategy=="volume_initial_catch" and value<1.2:
        vol_points=0
    else:
        vol_points=v["max_points"] if value>=v["full_at"] else v["max_points"]/2
    # Actual turnover is supplied by the source and independently reproduced
    # from the same last five completed daily candles (close times volume).
    turnover=m["avg_turnover_5d"]
    reproduced=sum(b[3]*b[4] for b in window[-5:])/5
    if not math.isclose(turnover,reproduced,rel_tol=.0001,abs_tol=1):
        return None
    min_turnover=SCREEN_RULES[strategy]["avg_turnover_5d"][0]
    liquidity_points=2 if turnover>=2*min_turnover else 1
    volume_parts={"screen_volume_ratio":vol_points,"liquidity_turnover":liquidity_points}
    volume=sum(volume_parts.values())
    trend=sum(trend_parts.values());pattern=sum(pattern_parts.values())
    score=trend+pattern+momentum+volume
    if not (0<=score<=30 and 0<=volume<=weights["volume_liquidity"]):
        raise ValueError("v6 chart bounds")
    return dict(old,score=score,trend=trend,pattern=pattern,momentum=momentum,
                volume_liquidity=volume,weights=weights,trend_breakdown=trend_parts,
                pattern_breakdown=pattern_parts,volume_breakdown=volume_parts,
                volume_evidence=dict(field=field,value=value,screen_min=minimum,
                    screen_max=maximum,full_at=v["full_at"],turnover_5d=turnover,
                    turnover_min=min_turnover,turnover_full_at=2*min_turnover,
                    note="volume_ratio_20d_means_20_sessions_ago_not_average"),
                indicator_ownership="strategy_specific_chart_and_volume_v6")


def unavailable_credit(reason):
    return dict(status="unavailable",score=None,reason=reason)


def _credit_as_of(value):
    from datetime import datetime
    if not isinstance(value,str):
        raise ValueError("credit publication timestamp required")
    dt=datetime.fromisoformat(value)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("credit publication timezone required")
    return dt


def authorized_credit_scores(raw,base_date,sessions,now):
    """Input only: user-provided/licensed data expressly authorized for this
    private use. No web scraping, no provider subscription, no raw rows saved.
    Per-code freshness and consecutive period validation before scoring.
    """
    import json
    if not raw:
        return {}, "authorized_credit_input_not_configured"
    try:
        payload=json.loads(raw) if isinstance(raw,str) else raw
        if (not isinstance(payload,dict) or payload.get("schema_version")!=1
            or payload.get("authorized_private_use") is not True
            or payload.get("source_kind") not in ("user_provided_authorized","personal_licensed")
            or not isinstance(payload.get("rows"),list) or base_date not in sessions):
            return {}, "unverified_credit_input"
        rows=payload["rows"]
        codes=[r.get("code") for r in rows if isinstance(r,dict)]
        if len(codes)!=len(rows) or len(set(codes))!=len(codes):
            return {}, "duplicate_or_invalid_credit_codes"
        base_idx=sessions.index(base_date);result={}
        for r in rows:
            code=r["code"]
            if not isinstance(code,str) or len(code)!=4 or not code.isalnum():
                continue
            try:
                current,previous=r["current_date"],r["previous_date"]
                frequency=r["frequency"]
                if current not in sessions or previous not in sessions:
                    raise ValueError("credit_date_not_trading_session")
                i,j=sessions.index(current),sessions.index(previous)
                if not 0<=base_idx-i or not j<i:
                    raise ValueError("credit_future_or_reversed_date")
                if frequency=="daily":
                    if base_idx-i>2 or i-j!=1:
                        raise ValueError("credit_daily_stale_or_nonconsecutive")
                elif frequency=="weekly":
                    if base_idx-i>7 or not 3<=i-j<=7:
                        raise ValueError("credit_weekly_stale_or_nonconsecutive")
                else:
                    raise ValueError("credit_frequency_unknown")
                published=_credit_as_of(r["published_at"])
                prev_pub=_credit_as_of(r["previous_published_at"])
                from zoneinfo import ZoneInfo
                jst=ZoneInfo("Asia/Tokyo")
                if (published>now or prev_pub>published or
                    published.astimezone(jst).date().isoformat()<current or
                    prev_pub.astimezone(jst).date().isoformat()<previous):
                    raise ValueError("credit_publication_time_invalid")
                buy,sell,pbuy,psell=(r[k] for k in ("buy_current","sell_current","buy_previous","sell_previous"))
                if not all(number(x) and x>=0 and x==int(x) for x in (buy,sell,pbuy,psell)):
                    raise ValueError("credit_invalid_share_balances")
                # Level and changes are different risk diagnostics; credit
                # ratio change is not an additional point or a squeeze promise.
                if sell>0:
                    ratio=buy/sell
                    level=2 if ratio<=1 else 1 if ratio<=3 else 0
                else:
                    level=2 if buy==0 else 0  # verified no balances or buy-only imbalance
                if pbuy>0:
                    change=(buy-pbuy)/pbuy
                    buy_points=2 if change<=-.1 else 1 if change<.1 else 0
                else:
                    buy_points=1 if buy==0 else 0
                rapid_short_growth=(sell>0 if psell==0 else (sell-psell)/psell>=.2)
                sell_points=0 if rapid_short_growth else 1
                # Do not distribute raw balances, source credentials or source
                # response. Only private derived score, period and status.
                result[code]=dict(status="verified_authorized_input",score=level+buy_points+sell_points,
                                  components=dict(credit_ratio_level=level,buy_balance_change=buy_points,
                                                  no_rapid_sell_balance_growth=sell_points),
                                  frequency=frequency,current_date=current,previous_date=previous)
            except (KeyError,TypeError,ValueError,OverflowError):
                result[code]=unavailable_credit("invalid_stale_or_unpublished_credit_record")
        return result,"authorized_input_validated"
    except (TypeError,ValueError,OverflowError):
        return {},"invalid_credit_input"


def score_v6(row,plan,window,atr,v5_evaluation,credit=None):
    """Same entry/cap policy as v5. Missing credit is null, not zero,
    and legacy volume/supply points are never carried across."""
    credit=credit if isinstance(credit,dict) else unavailable_credit("authorized_credit_input_not_configured")
    try:
        chart=chart_score_v6(row,window,atr,v5_evaluation.get("chart_breakdown"))
        old=v5_evaluation["components"]
        parts={k:old.get(k) for k in ("sector","market","order_fit")}
        parts["chart"]=chart["score"] if chart else None
        c=credit.get("score")
        parts["credit"]=c if credit.get("status")=="verified_authorized_input" and number(c) and 0<=c<=5 else None
        parts={k:parts.get(k) for k in V6_WEIGHTS}
        missing=[k for k,v in parts.items() if v is None]
        maximum=sum(V6_WEIGHTS[k] for k,v in parts.items() if v is not None)
        raw=round(sum(v for v in parts.values() if v is not None),1) if maximum else None
        reasons=list(v5_evaluation.get("cap_reasons",[]))
        cap=v5_evaluation.get("score_cap")
        contract=v5_evaluation.get("screen_contract",{})
        directions="trend_unconfirmed" not in reasons
        complete=not missing and directions and contract.get("matched") is True and cap is not None
        final=min(raw,cap) if complete else None
        rank=next(l for cutoff,l in zip((90,80,70,60,50,0),LABELS) if final>=cutoff) if complete else None
        eligible=(complete and chart["entry_confirmed"] and plan.get("order")=="paper" and rank in ("S","A","B"))
        # Binary current v6 entry decision. Preserve incomplete, otherwise
        # promising configurations only as a research cohort, never a buy.
        research_reference=bool(not complete and chart and chart["entry_confirmed"]
            and plan.get("order")=="paper" and cap is not None and cap>=70)
        decision="eligible" if eligible else "skip"
        blockers=[]
        if not eligible:
            blockers.extend("missing:"+k for k in missing)
            if not directions:blockers.append("trend_unconfirmed")
            if contract.get("matched") is not True:blockers.append("strategy_screen_not_matched")
            if not chart or not chart["entry_confirmed"]:blockers.append("strategy_confirmation_required")
            if plan.get("order")!="paper":blockers.append("price_gate:"+str(plan.get("reason") or "not_eligible"))
            if rank not in ("S","A","B") and complete:blockers.append("below_buy_rank")
            if cap is None:blockers.append("missing_score_cap")
            if not blockers:blockers.append("entry_not_eligible")
        return dict(model=V6_MODEL,score=final,raw_score=raw,max_score=maximum,components=parts,
                    weights=V6_WEIGHTS,chart_breakdown=chart,credit_evaluation=credit,
                    order_breakdown=v5_evaluation.get("order_breakdown"),screen_contract=contract,
                    score_cap=cap,cap_reasons=reasons,missing_components=missing,rank=rank,
                    entry_decision=decision,decision_policy="binary_entry_v1",entry_blockers=blockers,
                    research_reference=research_reference,official_publication_allowed=False)
    except (KeyError,TypeError,ValueError,OverflowError):
        return dict(model=V6_MODEL,score=None,raw_score=None,max_score=0,components={k:None for k in V6_WEIGHTS},
                    weights=V6_WEIGHTS,chart_breakdown=None,credit_evaluation=credit,
                    score_cap=None,cap_reasons=["unverified_strategy_inputs"],missing_components=list(V6_WEIGHTS),
                    rank=None,entry_decision="skip",decision_policy="binary_entry_v1",
                    entry_blockers=["unverified_strategy_inputs"],research_reference=False,official_publication_allowed=False)


def evaluate_v6_strategies(row,atr,window,v5_result,credit=None):
    alternatives=[]
    for old in v5_result["alternatives"]:
        candidate=dict(row,primary_strategy=old["strategy"])
        ev=score_v6(candidate,old["plan"],window,atr,old["evaluation"],credit)
        alternatives.append(dict(strategy=old["strategy"],plan=old["plan"],evaluation=ev))
    if alternatives:
        def key(x):
            e=x["evaluation"]
            return (e["entry_decision"]=="eligible",e["score"] is not None,e["max_score"],
                    e["score"] if e["score"] is not None else e["raw_score"] if e["raw_score"] is not None else -1)
        best=max(alternatives,key=key)
    else:
        old=v5_result
        best=dict(strategy=old["strategy"],plan=old["plan"],
                  evaluation=score_v6(dict(row,primary_strategy=old["strategy"]),old["plan"],window,atr,old["evaluation"],credit))
    research=_compare_entry_shadow(row,atr,window,alternatives,credit,
                                   plan_role_reversal_trial,ROLE_REVERSAL_MODEL)
    price_research=_compare_entry_shadow(row,atr,window,alternatives,credit,
                                         plan_strategy_entry_trial,STRATEGY_ENTRY_MODEL)
    wide_research=_compare_entry_shadow(row,atr,window,alternatives,credit,
                                       plan_strategy_entry_wide_trial,STRATEGY_ENTRY_WIDE_MODEL)
    return dict(**best,matched_strategies=v5_result["matched_strategies"],
                screen_contracts=v5_result["screen_contracts"],alternatives=alternatives,
                role_reversal_research=dict(model=ROLE_REVERSAL_MODEL,official_publication_allowed=False,
                                            alternatives=research),
                strategy_entry_research=dict(model=STRATEGY_ENTRY_MODEL,official_publication_allowed=False,
                                              alternatives=price_research),
                strategy_entry_wide_research=dict(model=STRATEGY_ENTRY_WIDE_MODEL,official_publication_allowed=False,
                                                   alternatives=wide_research))


def _compare_entry_shadow(row,atr,window,alternatives,credit,planner,model):
    research=[]
    for original in alternatives:
        candidate=dict(row,primary_strategy=original["strategy"])
        trial=planner(candidate,atr,window)
        baseline=original["plan"]
        keys=("order","buy","stop","target1","target2","reason","order_fit")
        if all(trial.get(k)==baseline.get(k) for k in keys):
            trial_ev=original["evaluation"]
        else:
            market=original["evaluation"]["components"].get("market")
            trial_v5=score_v5(candidate,trial,window,atr,
                              market*15/10 if number(market) else -1)
            trial_ev=score_v6(candidate,trial,window,atr,trial_v5,credit)
        research.append(dict(strategy=original["strategy"],model=model,
            official_publication_allowed=False,baseline_price_eligible=baseline["order"]=="paper",
            baseline_decision=original["evaluation"]["entry_decision"],
            baseline_candidate_count=baseline["candidate_count"],
            price_eligible=trial["order"]=="paper",trial_decision=trial_ev["entry_decision"],
            plan=trial,evaluation=trial_ev))
    return research
