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
