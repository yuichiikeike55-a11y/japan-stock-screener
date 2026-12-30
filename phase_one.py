"""Private paper ledger. No broker access. Independent of production score assignment."""
from collections import defaultdict
from itertools import combinations
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
import json
import math
import os
import statistics

from market_internal import evidence_from_ranking, combined_evidence_from_ranking
from order_optimizer import (MODEL as OPTIMIZER_MODEL, V3_MODEL, confirmed_pivots,
                             plan_v2, score_v2, plan_v3, score_v3, V4_MODEL, V4_WEIGHTS, score_v4, V5_MODEL, SCREEN_RULES,
                             V5_CHART_WEIGHTS, V5_RSI_IDEAL, evaluate_v5_strategies,
                             V6_MODEL, V6_WEIGHTS, V6_CHART_WEIGHTS, V6_VOLUME_THRESHOLDS,
                             authorized_credit_scores, unavailable_credit, evaluate_v6_strategies)

ROOT = Path("output")
BOOK = ROOT / "evaluation"
JST = ZoneInfo("Asia/Tokyo")
HORIZONS = (1, 3, 5)


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf8")
    temp.replace(path)


def capture(universe, metrics, prices, day, normalize):
    """Use the same price download as scoring, never a second market feed."""
    from sector_breadth import publish_breadth
    publish_breadth(universe, metrics, day, normalize, ROOT)
    import exchange_calendars as xcals
    import pandas as pd
    calendar = xcals.get_calendar("XTKS")
    sessions = [str(s.date()) for s in calendar.sessions_in_range(
        pd.Timestamp(day) - pd.Timedelta(days=100), pd.Timestamp(day) + pd.Timedelta(days=25))]
    pos = sessions.index(day)
    pending = set()
    for p in (BOOK / "plans").glob("*.json"):
        if sessions[0] <= p.stem <= day:
            snap = read(p)
            pending.update(x["code"] for x in snap["rows"] + snap.get("v3_rows", []))
    # Research-only plans are captured with the same authorized price feed.
    # Gate review validates the complete frozen source and base close later.
    for p in Path("research/order_gate/plans").glob("*.json"):
        if sessions[0] <= p.stem <= day:
            try:
                snap=read(p)
                if snap.get("model")=="frozen_order_gate_research_v1" and snap.get("official_publication_allowed") is False:
                    pending.update(x["code"] for x in snap["rows"])
            except (OSError,ValueError,KeyError,TypeError):
                print("Research plan unavailable:",p.name)
    bars, atr, pivots, windows = {}, {}, {}, {}
    for ticker, frame in prices.items():
        code = ticker.removesuffix(".T")
        if frame is None or frame.empty:
            continue
        data = {}
        for stamp, row in frame.sort_index().loc[:day].tail(65).iterrows():
            key = str(stamp.date())
            if key in data:
                data[key] = None
                continue
            vals = [float(row[k]) for k in ("Open", "High", "Low", "Close", "Volume")]
            o, h, l, c, v = vals
            data[key] = vals if (all(map(math.isfinite, vals)) and v > 0 and
                                 0 < l <= min(o, c) <= max(o, c) <= h) else None
        if code in pending:
            bars[code] = data
        window = [data.get(k) for k in sessions[pos-14:pos+1]]
        if len(window) == 15 and all(window):
            atr[code] = sum(max(b[1], a[3])-min(b[2], a[3])
                            for a, b in zip(window, window[1:])) / 14
            windows[code] = [data.get(k) for k in sessions[pos-19:pos+1]]
            pivots[code] = confirmed_pivots(windows[code], atr[code])
    write(Path(".phase_inputs.json"), dict(base_date=day, sessions=sessions,
                                          bars=bars, atr=atr, pivots=pivots, windows=windows, universe=len(universe)))


def floor_tick(x):
    # Common tick grid, also valid for liquid names in this screener's price range.
    if not 0 < x <= 30000:
        raise ValueError("price out of supported range")
    tick = 1 if x <= 3000 else 5 if x <= 5000 else 10
    return math.floor(x/tick)*tick


def plan(row, atr):
    m = row["metrics"]
    strategy = row["primary_strategy"]
    basis = {"25MA_pullback": m["ma25"], "reacceleration_pullback": m["ma25"],
             "initial_breakout_pullback": m["ma5"],
             "volume_initial_catch": max(m["ma25"], min(m["ma5"], m["previous_low"]))}[strategy]
    out = dict(basis=basis, atr14=atr, order="skip", market_adjustment=None)
    if basis >= m["close"]:
        return dict(out, reason="basis_at_or_above_close")
    b = floor_tick(basis)
    s = floor_tick(min(m["low"], m["previous_low"], m["ma25"]) * .995)
    t = floor_tick(m["high20"])
    u = floor_tick(max(t+b-s, (m.get("high52") or 0) if m.get("high52_available", True) else 0))
    out["baseline"] = [b, s, t, u]
    reasons = []
    if row["final_evaluation"]["safety"].get("strategy_negated"):
        reasons.append("negated")
    if not 0 < s < b < t < u or (t-b) < 1.5*(b-s):
        reasons.append("baseline_order_or_rr")
    profile = m.get("daily_volume_profile")
    if not reasons and profile and profile.get("window_sessions") == 20:
        width = profile["band_width"]
        volumes = {a["lower"]: a["volume"] for a in profile["bands"]}
        peaks = sorted(a["lower"] for a in profile["bands"] if a["sessions"] >= 2
                       and a["volume"] > max(volumes.get(a["lower"]-width,0),
                                             volumes.get(a["lower"]+width,0)))
        supports = [x for x in peaks if s <= x+width <= b]
        if supports:
            x = supports[-1]
            buy, stop = floor_tick(x+width-0.01), min(s, floor_tick(x-0.01))
            if 0 < buy-stop <= b-s:
                b, s = buy, stop
        ceilings = [floor_tick(x-0.01) for x in peaks if x > b]
        if ceilings:
            t = min(t, ceilings[0])
        if len(ceilings) > 1:
            u = min(u, ceilings[1])
    if not s < b < t < u or t-b < 1.5*(b-s):
        reasons.append("order_or_rr")
    if not atr or atr <= 0 or b-s < atr:
        reasons.append("atr_missing_or_stop_too_close")
    out.update(buy=b, stop=s, target1=t, target2=u, risk=b-s,
               order="skip" if reasons else "paper", reason=",".join(reasons))
    return out


def shadow(breadth):
    """Trial only. Percent breadth mapped to 25; unavailable sectors stay null."""
    groups = {}
    if breadth.get("method") != "prime_sector17_equal_weight" or len(breadth["results"]) != 17:
        return groups
    for r in breadth["results"]:
        if r["sector"] in groups:
            return {}
        groups[r["sector"]] = None
        if (r["status"] != "reference" or not 3 <= r["valid_count"] <= r["universe_count"]
                or r["valid_count"] < .8*r["universe_count"]):
            continue
        rates = [r[k] for k in ("above_ma25_pct", "ma25_rising_pct", "advancing_pct",
                                "volume_increasing_pct")]
        if all(isinstance(x, (int,float)) and 0 <= x <= 100 for x in rates):
            groups[r["sector"]] = round(sum(v*w for v,w in zip(rates,(8,7,6,4)))/100, 1)
    return groups


def make_rows(ranking, breadth, atr, prior=(), pivots=None):
    if (ranking["base_date"] != breadth["base_date"] or
            len(ranking["results"]) != ranking["unique_stock_count"] or
            len(set(x["code"] for x in ranking["results"])) != len(ranking["results"])):
        raise ValueError("date or candidate count mismatch")
    sectors = shadow(breadth)
    result = []
    for row in ranking["results"]:
        m, f = row["metrics"], row["final_evaluation"]
        code, day = row["code"], ranking["base_date"]
        if m["base_date"] != day or row["base_date"] != day or m["code"] != code:
            raise ValueError("inconsistent stock")
        b = f["score_breakdown"]
        parts = [b[k] for k in ("strategy_fit","technical","volume_supply")]
        if not all(0 <= x <= cap for x,cap in zip(parts,(35,15,10))):
            raise ValueError("invalid component")
        sector = sectors.get(m["sector17"].replace("(","（").replace(")","）"))
        streak = 0
        for codes in prior[:2]:
            if code not in codes:
                break
            streak += 1
        streak = f.get("consecutive_hit_bonus", streak)
        bonus = f["multi_strategy_bonus"] + streak
        if not (0 <= streak <= 2 and 0 <= f["multi_strategy_bonus"] <= 3):
            raise ValueError("invalid bonus")
        base = sum(parts) + bonus
        etf = b["sector"]
        if etf is not None and not 0 <= etf <= 25:
            raise ValueError("sector outside 0..25")
        alt = round(min(85, base+sector),1) if sector is not None else None
        dual = round(min(85, base+(etf+sector)/2),1) if None not in (etf,sector) else None
        try:
            order = plan(row, atr.get(code))
        except (TypeError, ValueError, KeyError):
            order = {"order":"skip","reason":"invalid_price_inputs"}
        optimized = plan_v2(row, atr.get(code), (pivots or {}).get(code))
        evaluation = score_v2(row, optimized)
        result.append(dict(code=code, name=row["name"], strategy=row["primary_strategy"],
            close=m["close"], sector=m["sector17"], score=f["final_score"], max_score=f["max_score"],
            rank=f.get("final_rank"), breakdown=b, multiple=f["multi_strategy_bonus"],
            streak_bonus=streak, breadth25=sector, breadth85=alt, combined85=dual,
            trial85=dual if dual is not None else alt if etf is None else round(min(85,base+etf),1),
            trial_source="blend" if dual is not None else "etf" if etf is not None else
                         "breadth" if sector is not None else "unavailable",
            market_internal=row.get("market_evaluation",{}).get("market_internal"),
            credit_ratio=None, plan=order, trend_summary=row.get("trend_summary"),
            optimized_plan=optimized, optimized_evaluation=evaluation))
    return result


def make_v3_rows(ranking, inputs, base_rows, expanded=None, credit_scores=None):
    """Source screening thresholds are unchanged. Add only genuine extra hits
    from the uncapped 25MA result. Never mix dates or change official scores.
    """
    day=ranking["base_date"]
    codes={r["code"] for r in base_rows}
    source={r["code"]:r for r in ranking["results"]}
    if set(source)!=codes:
        raise ValueError("v3 baseline code mismatch")
    coverage="unavailable"
    extra=[]
    if isinstance(expanded,dict) and expanded.get("base_date")==day:
        proposed=expanded.get("results")
        if isinstance(proposed,list):
            extra_codes=[r.get("code") for r in proposed]
            if len(set(extra_codes))==len(extra_codes) and not codes.intersection(extra_codes) and all(
                r.get("base_date")==day and r.get("metrics",{}).get("base_date")==day
                and r.get("metrics",{}).get("code")==r.get("code") for r in proposed):
                extra=proposed
                coverage="all_uncapped_25ma_hits"
    out=[]
    for row in list(source.values())+extra:
        code=row["code"]
        p=plan_v3(row,inputs["atr"].get(code),inputs.get("windows",{}).get(code))
        ev=score_v3(row,p)
        merged=score_v4(row,p)
        aligned=evaluate_v5_strategies(row,inputs["atr"].get(code),inputs.get("windows",{}).get(code))
        credit=(credit_scores or {}).get(code,unavailable_credit("no_authorized_credit_record_for_code"))
        with_credit=evaluate_v6_strategies(row,inputs["atr"].get(code),inputs.get("windows",{}).get(code),aligned,credit)
        # Price eligibility alone must not be described as a buy signal.
        tr=row.get("trend_summary") or {}
        both_down=tr.get("stock_ma25_direction")==tr.get("sector_ma25_direction")=="down"
        decision=("watch" if p["order"]=="paper" and not both_down and ev["rank"] is None
                  else "eligible" if p["order"]=="paper" and not both_down and ev["rank"] in ("S","A","B")
                  else "skip")
        old=plan_v2(row,inputs["atr"].get(code),inputs.get("pivots",{}).get(code))
        out.append(dict(code=code,name=row["name"],strategy=row["primary_strategy"],
                        close=row["metrics"]["close"],source="original" if code in codes else "uncapped_25ma",
                        plan=p,evaluation=ev,price_eligible=p["order"]=="paper",entry_decision=decision,
                        trend_summary=tr,v2_plan=old,v4_evaluation=merged,v5_result=aligned,v6_result=with_credit,official_publication_allowed=False))
    return out,coverage


def v3_review(rows, snapshot, bars, days):
    """Compare frozen v2 and v3 on the original cohort and expanded cohort
    separately; no retroactive recomputation of orders.
    """
    result=[]
    for row in rows:
        hist=bars.get(row["code"],{})
        base=hist.get(snapshot["base_date"])
        valid=base and abs(base[3]-row["close"])<=.001
        series=[hist.get(d) for d in days]
        x=dict(code=row["code"],source=row["source"],entry_decision=row["entry_decision"])
        for prefix,k in (("v2","v2_plan"),("v3","plan")):
            p=row[k]
            x[prefix+"_order"]=p["order"]
            if p["order"]=="paper":
                x[prefix+"_outcomes"]={t:outcome(p,series,t) if valid else {"state":"missing"}
                                       for t in ("target1","target2")}
        if "v4_evaluation" in row:
            # Only values frozen before market open are comparable.
            ev=row["v4_evaluation"]
            x["v4_entry_decision"]=ev["entry_decision"]
            x["v4_rank"]=ev["rank"]
            x["v4_score"]=ev["score"]
        if "v5_result" in row:
            aligned=row["v5_result"];ev=aligned["evaluation"];p5=aligned["plan"]
            x["v5_entry_decision"]=ev["entry_decision"]
            x["v5_rank"]=ev["rank"]
            x["v5_score"]=ev["score"]
            if ev["entry_decision"]=="eligible":
                x["v5_outcomes"]={t:outcome(p5,series,t) if valid else {"state":"missing"}
                                   for t in ("target1","target2")}
        if "v6_result" in row:
            aligned=row["v6_result"];ev=aligned["evaluation"];p6=aligned["plan"]
            x["v6_entry_decision"]=ev["entry_decision"]
            x["v6_rank"]=ev["rank"]
            x["v6_score"]=ev["score"]
            if ev["entry_decision"]=="eligible":
                x["v6_outcomes"]={t:outcome(p6,series,t) if valid else {"state":"missing"}
                                   for t in ("target1","target2")}
        result.append(x)
    return result


def v3_aggregate():
    groups=defaultdict(list)
    for path in sorted((BOOK/"v3_reviews").glob("*.json")):
        data=read(path)
        for row in data["rows"]:
            groups[(data["sessions"],row["source"])].append(row)
    result=[]
    for (n,source), rows in sorted(groups.items()):
        item=dict(sessions=n,source=source,common_candidates=len(rows))
        for model in ("v2","v3"):
            eligible=[r[model+"_outcomes"] for r in rows if r[model+"_order"]=="paper"]
            item[model]=dict(eligible=len(eligible),**{k:summarize(eligible,k) for k in ("target1","target2")})
        result.append(item)
    return result


def v4_aggregate():
    """Compare v3 and v4 actual entry gates on same frozen cohorts;
    do not count unknown market-dependent ranks as rejected trades.
    """
    groups=defaultdict(list)
    for path in sorted((BOOK/"v3_reviews").glob("*.json")):
        data=read(path)
        for row in data["rows"]:
            if "v4_entry_decision" in row:
                groups[(data["sessions"],row["source"])].append(row)
    report=[]
    for (n,source),rows in sorted(groups.items()):
        resolved=[r for r in rows if r["v4_rank"] is not None]
        item=dict(sessions=n,source=source,common_candidates=len(rows),
                  complete_v4_evaluations=len(resolved))
        for model, key in (("v3","entry_decision"),("v4","v4_entry_decision")):
            selected=[r.get("v3_outcomes",{}) for r in resolved if r[key]=="eligible"]
            item[model]=dict(eligible=len(selected),**{k:summarize(selected,k) for k in ("target1","target2")})
        report.append(item)
    return report


def v5_aggregate():
    """Only complete, frozen common v4/v5 evaluations; never backfill old
    snapshots with newly calculated signals."""
    groups=defaultdict(list)
    for path in sorted((BOOK/"v3_reviews").glob("*.json")):
        data=read(path)
        for row in data["rows"]:
            if "v5_entry_decision" in row:
                groups[(data["sessions"],row["source"])].append(row)
    result=[]
    for (n,source),rows in sorted(groups.items()):
        complete=[r for r in rows if r["v5_rank"] is not None and r.get("v4_rank") is not None]
        item=dict(sessions=n,source=source,common_candidates=len(rows),complete_evaluations=len(complete))
        for model,key,outcomes in (("v4","v4_entry_decision","v3_outcomes"),
                                   ("v5","v5_entry_decision","v5_outcomes")):
            selected=[r.get(outcomes,{}) for r in complete if r[key]=="eligible"]
            item[model]=dict(eligible=len(selected),**{k:summarize(selected,k) for k in ("target1","target2")})
        result.append(item)
    return result


def v6_aggregate():
    """Compare complete frozen v5/v6 scores only. Missing credit is an
    unassessed cohort, not a rejected trade."""
    groups=defaultdict(list)
    for path in sorted((BOOK/"v3_reviews").glob("*.json")):
        data=read(path)
        for row in data["rows"]:
            if "v6_entry_decision" in row:
                groups[(data["sessions"],row["source"])].append(row)
    result=[]
    for (n,source),rows in sorted(groups.items()):
        complete=[r for r in rows if r["v6_rank"] is not None and r.get("v5_rank") is not None]
        item=dict(sessions=n,source=source,common_candidates=len(rows),complete_evaluations=len(complete))
        for model in ("v5","v6"):
            selected=[r.get(model+"_outcomes",{}) for r in complete if r[model+"_entry_decision"]=="eligible"]
            item[model]=dict(eligible=len(selected),**{k:summarize(selected,k) for k in ("target1","target2")})
        result.append(item)
    return result



STRATEGY_REVIEW_MODEL = "frozen_strategy_performance_v1"
STRATEGY_MODELS = ("v5", "v6")
STRATEGY_SCOPES = ("selected_eligible", "independent_eligible", "reference_confirmed")
STRATEGY_TARGETS = ("target1", "target2")
MIN_RESOLVED_SAMPLE = 30  # descriptive threshold, not proof of profitability


def strategy_review(frozen, bars, days):
    """Replay only independently matched alternatives already frozen before open.
    Reference orders may have incomplete total scores; they are never buys.
    One stock/session/strategy/model per cohort. Selected model is separate.
    """
    result=[]
    for row in frozen.get("v3_rows", []):
        hist=bars.get(row["code"], {})
        base=hist.get(frozen["base_date"])
        valid=bool(base and abs(base[3]-row["close"])<=.001)
        series=[hist.get(d) for d in days]
        for model in STRATEGY_MODELS:
            prior=row.get(model+"_result")
            if not isinstance(prior,dict):
                continue
            seen=set()
            for alt in prior.get("alternatives", []):
                strategy=alt["strategy"]
                if strategy in seen:
                    raise ValueError("duplicate frozen strategy alternative")
                seen.add(strategy)
                ev=alt["evaluation"];p=alt["plan"]
                if strategy not in SCREEN_RULES or ev.get("screen_contract",{}).get("matched") is not True:
                    continue
                selected=prior.get("strategy")==strategy
                eligible=ev.get("entry_decision")=="eligible" and ev.get("rank") in ("S","A","B")
                # Legacy watch and binary skip/reference are research only.
                # Missing evidence cannot become a current buy.
                ch=ev.get("chart_breakdown") or {}
                cap=ev.get("score_cap")
                reference=( (ev.get("entry_decision") in ("watch","eligible")
                              or (ev.get("entry_decision")=="skip" and ev.get("research_reference") is True))
                           and ch.get("entry_confirmed") is True and p.get("order")=="paper"
                           and isinstance(cap,(int,float)) and cap>=70
                           and ev.get("components",{}).get("order_fit") is not None)
                if eligible and not reference:
                    raise ValueError("frozen eligible strategy lacks validated order")
                entry=dict(code=row["code"],strategy=strategy,model=model,selected=selected,
                           cohort=row["source"],eligible=eligible,reference=reference,
                           rank=ev.get("rank"),score=ev.get("score"),max_score=ev.get("max_score"),
                           decision=ev.get("entry_decision"),
                           missing_components=ev.get("missing_components",[]),
                           chart_score=ch.get("score"),chart_weights=ch.get("weights"),
                           chart_subscores={k:ch.get(k) for k in ("trend","pattern","momentum","volume_liquidity")},
                           volume_breakdown=ch.get("volume_breakdown"),components=ev.get("components"))
                if ev.get("decision_policy")=="binary_entry_v1":
                    entry["research_reference"]=ev.get("research_reference") is True
                if reference:
                    entry["planned_rr"]={t:(p[t]-p["buy"])/(p["buy"]-p["stop"]) for t in STRATEGY_TARGETS}
                    entry["outcomes"]={}
                    for target in STRATEGY_TARGETS:
                        event=outcome(p,series,target) if valid else {"state":"missing"}
                        if "return_pct" in event:
                            risk=event["entry"]-p["stop"]
                            if risk>0:
                                event["r_multiple"]=round((event["exit"]-event["entry"])/risk,4)
                        entry["outcomes"][target]=event
                result.append(entry)
    keys=[strategy_key(r) for r in result]
    if len(set(keys))!=len(keys):
        raise ValueError("duplicate strategy review key")
    return result


def strategy_key(row):
    return row["code"],row["model"],row["strategy"]


def preserve_strategy_outcomes(prior, current):
    """A completed historical decision/outcome is immutable. Only retry
    missing price observations; never replace a known loss with newer data.
    """
    old={strategy_key(x):x for x in prior}
    if set(old)!={strategy_key(x) for x in current}:
        raise ValueError("frozen strategy review cohort changed")
    for row in current:
        previous=old[strategy_key(row)]
        if {k:v for k,v in previous.items() if k!="outcomes"}!={k:v for k,v in row.items() if k!="outcomes"}:
            raise ValueError("frozen strategy metadata changed")
        for target,event in previous.get("outcomes",{}).items():
            if event["state"]!="missing":
                row["outcomes"][target]=event
    return current


def strategy_stats(rows, target):
    """Resolved wins/returns use filled cases only. Ambiguous and missing
    are explicit, unfilled/aborted orders are not losses. Gross paper returns.
    """
    events=[r.get("outcomes",{}).get(target,{"state":"missing"}) for r in rows]
    base=summarize([{"event":e} for e in events],"event")
    done=[e for e in events if "return_pct" in e and e.get("state") in ("stop","target","mark")]
    returns=[e["return_pct"] for e in done]
    wins=[r for r in returns if r>0];losses=[r for r in returns if r<0]
    rvalues=[e["r_multiple"] for e in done if "r_multiple" in e]
    def mean(xs): return round(statistics.mean(xs),4) if xs else None
    def pct(n,d): return round(100*n/d,2) if d else None
    n=len(done)
    # Wilson interval for resolved simulated wins; does not address correlated
    # trades, selection bias or missing/ambiguous bars.
    interval=None
    if n:
        z=1.959963984540054;phat=len(wins)/n;den=1+z*z/n
        center=(phat+z*z/(2*n))/den
        half=z*math.sqrt((phat*(1-phat)+z*z/(4*n))/n)/den
        interval=[round(100*max(0,center-half),2),round(100*min(1,center+half),2)]
    ambiguous=base["ambiguous"]
    base.update(wins=len(wins),losses=len(losses),breakeven=n-len(wins)-len(losses),
                unfilled=sum(e["state"]=="unfilled" for e in events),
                gap_below_stop=sum(e["state"]=="gap_below_stop" for e in events),
                missing=sum(e["state"]=="missing" for e in events),
                invalid=sum(e["state"]=="invalid" for e in events),
                missing_with_known_entry=sum(e["state"]=="missing" and "entry" in e for e in events),
                mean_win_pct=mean(wins),mean_loss_pct=mean(losses),
                payoff_ratio=round(statistics.mean(wins)/abs(statistics.mean(losses)),4) if wins and losses else None,
                profit_factor=round(sum(wins)/abs(sum(losses)),4) if losses else None,
                mean_r_multiple=mean(rvalues),
                mean_planned_rr=mean([r["planned_rr"][target] for r in rows if target in r.get("planned_rr",{})]),
                resolved_win_interval95_pct=interval,
                ambiguous_win_bounds_pct=([pct(len(wins),n+ambiguous),pct(len(wins)+ambiguous,n+ambiguous)]
                                          if n+ambiguous else None),
                sample_status="no_resolved_trades" if not n else "small_sample" if n<MIN_RESOLVED_SAMPLE else "descriptive_sample",
                resolved_sample_min=MIN_RESOLVED_SAMPLE)
    return base


def strategy_performance():
    groups=defaultdict(list);dates=defaultdict(set);review_count=0
    for path in sorted((BOOK/"strategy_reviews").glob("*.json")):
        data=read(path);review_count+=1
        horizon=data["sessions"];day=data["strategy_day"]
        if horizon not in HORIZONS or path.stem!=f"{day}-{horizon}":
            raise ValueError("invalid strategy review identity")
        for row in data["rows"]:
            key=(row["model"],row["strategy"],horizon)
            groups[key].append(row)
            dates[key].add(day)
    report=[]
    # Emit all 4 strategies/3 horizons even when no trades exist.
    for model in STRATEGY_MODELS:
        for strategy in SCREEN_RULES:
            for horizon in HORIZONS:
                rows=groups[(model,strategy,horizon)]
                selections=dict(
                    selected_eligible=[r for r in rows if r["selected"] and r["eligible"]],
                    independent_eligible=[r for r in rows if r["eligible"]],
                    reference_confirmed=[r for r in rows if r["reference"]])
                report.append(dict(model=model,strategy=strategy,sessions=horizon,
                    observed_sessions=len(dates[(model,strategy,horizon)]),
                    screened=len(rows),complete_score=sum(r["rank"] is not None for r in rows),
                    incomplete_score=sum(r["rank"] is None for r in rows),
                    selected=sum(r["selected"] for r in rows),
                    cohorts={k:dict(orders=len(v),**{t:strategy_stats(v,t) for t in STRATEGY_TARGETS})
                             for k,v in selections.items()}))
    return dict(review_count=review_count,groups=report)



RANK_REVIEW_MODEL = "frozen_rank_performance_v1"
RANK_BANDS = ("S","A","B","C","D","E","unranked")
RANK_MIN_RESOLVED_SESSIONS = 5


def rank_review_band(row):
    """A complete rank must agree with the frozen decision. Missing is
    unranked, never E, and cannot become a hypothetical buy."""
    rank=row["rank"]; score=row["score"]; eligible=row["eligible"]
    if (not isinstance(eligible,bool) or not isinstance(row["selected"],bool)
        or not isinstance(row["reference"],bool)):
        raise ValueError("invalid frozen decision flags")
    if rank is None:
        if score is not None or eligible or row["decision"]=="eligible":
            raise ValueError("unranked candidate cannot be a buy")
        return "unranked"
    if (rank not in RANK_BANDS[:-1] or not isinstance(score,(int,float))
        or isinstance(score,bool) or not math.isfinite(score) or not 0<=score<=100
        or row["max_score"]!=100 or row["missing_components"]):
        raise ValueError("invalid full rank")
    expected=next(label for lower,label in zip((90,80,70,60,50,0),"SABCDE") if score>=lower)
    if (rank!=expected or eligible!=(rank in ("S","A","B"))
        or eligible!=(row["decision"]=="eligible") or (eligible and not row["reference"])):
        raise ValueError("frozen rank and order decision disagree")
    return rank


def rank_target_stats(records,target):
    """Only eligible frozen orders; denominator for return/opportunity
    contains resolved fills and confirmed no-fill/cancel, not ambiguity."""
    orders=[(day,r) for day,r in records if r["eligible"]]
    stats=strategy_stats([r for _,r in orders],target)
    resolved_days=set()
    opportunities=[]
    for day,r in orders:
        e=r.get("outcomes",{}).get(target,{"state":"missing"})
        if e["state"] in ("stop","target","mark") and "return_pct" in e:
            opportunities.append(e["return_pct"]);resolved_days.add(day)
        elif e["state"] in ("unfilled","gap_below_stop"):
            opportunities.append(0)
    stats.update(resolved_sessions=len(resolved_days),
        opportunity_assessed=len(opportunities),
        opportunity_unknown=len(orders)-len(opportunities),
        opportunity_expectancy_pct=round(statistics.mean(opportunities),4) if opportunities else None,
        rank_comparison_ready=(stats["resolved"]>=MIN_RESOLVED_SAMPLE
                              and len(resolved_days)>=RANK_MIN_RESOLVED_SESSIONS))
    return stats


def rank_order_check(bands,target):
    """Descriptive adjacent comparison only. Never auto-adjust weights
    or claim statistical significance; no comparisons with missing ranks."""
    comparisons=[]
    for high,low in (("S","A"),("A","B")):
        a=bands[high][target];b=bands[low][target]
        ready=a["rank_comparison_ready"] and b["rank_comparison_ready"]
        values={}
        for metric in ("win_pct","expectancy_pct","opportunity_expectancy_pct"):
            if not ready or a[metric] is None or b[metric] is None:
                values[metric]=dict(difference=None,status="insufficient_sample")
            else:
                delta=round(a[metric]-b[metric],4)
                values[metric]=dict(difference=delta,
                    status="higher" if delta>0 else "equal" if delta==0 else "inverted")
        comparisons.append(dict(higher_rank=high,lower_rank=low,metrics=values))
    ordering={}
    for metric in ("win_pct","expectancy_pct","opportunity_expectancy_pct"):
        states=[x["metrics"][metric]["status"] for x in comparisons]
        ordering[metric]=("insufficient_sample" if "insufficient_sample" in states else
                          "inversion_observed" if "inverted" in states else
                          "nonincreasing_by_rank" if "equal" in states else "strictly_ordered")
    return dict(adjacent=comparisons,ordering=ordering)


def validated_strategy_records(as_of):
    """Shared identity and no-lookahead checks for research aggregators."""
    files=0;future_files=0;records=[]
    for path in sorted((BOOK/"strategy_reviews").glob("*.json")):
        doc=read(path);day=doc["strategy_day"];n=doc["sessions"];end=doc["end_date"]
        if (doc.get("model")!=STRATEGY_REVIEW_MODEL or n not in HORIZONS
            or path.stem!=f"{day}-{n}" or not day<=end
            or date.fromisoformat(day).isoformat()!=day or date.fromisoformat(end).isoformat()!=end
            or (n==1 and end!=day) or (n>1 and end<=day)):
            raise ValueError("invalid strategy review identity")
        if end>as_of:
            future_files+=1;continue
        files+=1
        seen=set();selected=set()
        for r in doc["rows"]:
            code,model,strategy=strategy_key(r)
            key=(code,model,strategy)
            if key in seen or model not in STRATEGY_MODELS or strategy not in SCREEN_RULES:
                raise ValueError("invalid or duplicate strategy review row")
            seen.add(key)
            band=rank_review_band(r)
            if r["selected"]:
                k=(code,model)
                if k in selected:
                    raise ValueError("duplicate selected stock review")
                selected.add(k)
            records.append((day,n,r,band))
    return records,files,future_files


def rank_performance(as_of):
    """Consume existing immutable pre-open strategy reviews, never re-rank.
    Aggregate separately by model, horizon, selected stock or independent
    strategy; no pooling of duplicated alternatives across strategies."""
    groups=defaultdict(list)
    records,files,future_files=validated_strategy_records(as_of)
    for day,n,r,band in records:
        model=r["model"];strategy=r["strategy"]
        groups[(model,n,"independent_strategy",strategy,band)].append((day,r))
        if r["selected"]:
            groups[(model,n,"selected_stock",None,band)].append((day,r))
    result=[]
    for model in STRATEGY_MODELS:
        for n in HORIZONS:
            for scope,strategy in [("selected_stock",None)]+[("independent_strategy",s) for s in SCREEN_RULES]:
                bands={}
                for band in RANK_BANDS:
                    records=groups[(model,n,scope,strategy,band)]
                    bands[band]=dict(candidates=len(records),observed_sessions=len({day for day,_ in records}),
                        orders=sum(r["eligible"] for _,r in records),
                        rank_status="entry_eligible" if band in ("S","A","B") else
                            "unrated_not_buy" if band=="unranked" else "skip_not_buy",
                        **{t:rank_target_stats(records,t) for t in STRATEGY_TARGETS})
                result.append(dict(model=model,sessions=n,scope=scope,strategy=strategy,bands=bands,
                    comparison={t:rank_order_check(bands,t) for t in STRATEGY_TARGETS}))
    return dict(review_count=files,future_reviews_excluded=future_files,groups=result,
        min_resolved_per_rank=MIN_RESOLVED_SAMPLE,min_resolved_sessions_per_rank=RANK_MIN_RESOLVED_SESSIONS,
        sample_policy="descriptive_only_not_statistical_proof",
        scope_note="selected_stock_one_per_code_day_model; independent_strategies_overlap_do_not_sum",
        return_policy="filled_resolved_expectancy; opportunity_includes_confirmed_unfilled_or_cancel_as_zero; unknown_excluded",
        nonentry_policy="CDE_and_unranked_counts_only_no_fabricated_trade_outcomes")



COMPONENT_REVIEW_MODEL="frozen_component_performance_v1"
COMPONENT_BANDS=("low","middle","high")
COMPONENT_MIN_OBSERVATIONS=30
COMPONENT_MIN_SESSIONS=5


def component_weights(model,strategy=None):
    """Only leaf chart items for strategy-specific breakdowns; never add
    them to the parent in an alternative total or correlate parent/child."""
    weights=dict(V6_WEIGHTS if model=="v6" else V4_WEIGHTS)
    if strategy is not None:
        if model=="v6":
            ch=V6_CHART_WEIGHTS[strategy]
            weights.update(chart_trend=ch["trend"],chart_pattern=ch["pattern"],chart_rsi=ch["momentum"],
                chart_volume_growth=V6_VOLUME_THRESHOLDS[strategy]["max_points"],chart_turnover=2)
        else:
            t,p,r=V5_CHART_WEIGHTS[strategy]
            weights.update(chart_trend=t,chart_pattern=p,chart_rsi=r)
    return weights


def component_values(row):
    """Read frozen points only. Invalid root or leaf breakdown omitted,
    with separate diagnostics; never fill a missing value with zero."""
    model=row["model"];strategy=row["strategy"];root=component_weights(model)
    weights=component_weights(model,strategy)
    values={k:None for k in weights};errors=[]
    parts=row.get("components")
    def valid(value,max_points):
        return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and 0<=value<=max_points
    if (not isinstance(parts,dict) or set(parts)!=set(root)
        or any(v is not None and not valid(v,root[k]) for k,v in parts.items())
        or sum(root[k] for k,v in parts.items() if v is not None)!=row.get("max_score")
        or (row.get("rank") is not None and any(v is None for v in parts.values()))):
        return values,["invalid_root_components"]
    values.update(parts)
    if parts["chart"] is not None:
        ch=row.get("chart_subscores");cw=row.get("chart_weights");bd=row.get("volume_breakdown")
        if model=="v6":
            expected=V6_CHART_WEIGHTS[strategy]
            leaf={"chart_trend":ch.get("trend"),"chart_pattern":ch.get("pattern"),"chart_rsi":ch.get("momentum"),
                  "chart_volume_growth":bd.get("screen_volume_ratio"),"chart_turnover":bd.get("liquidity_turnover")} if isinstance(ch,dict) and isinstance(bd,dict) else {}
            volume_ok=(isinstance(ch,dict) and valid(ch.get("volume_liquidity"),expected["volume_liquidity"])
                       and len(leaf)==5 and all(valid(leaf[k],weights[k]) for k in ("chart_volume_growth","chart_turnover"))
                       and math.isclose(leaf["chart_volume_growth"]+leaf["chart_turnover"],ch["volume_liquidity"],abs_tol=1e-8))
        else:
            t,p,r=V5_CHART_WEIGHTS[strategy];expected=dict(trend=t,pattern=p,momentum=r)
            leaf={"chart_trend":ch.get("trend"),"chart_pattern":ch.get("pattern"),"chart_rsi":ch.get("momentum")} if isinstance(ch,dict) else {}
            volume_ok=True
        if (cw==expected and volume_ok and set(leaf)==set(weights)-set(root)
            and all(valid(v,weights[k]) for k,v in leaf.items())
            and math.isclose(sum(leaf.values()),parts["chart"],abs_tol=1e-8)
            and row.get("chart_score")==parts["chart"]):
            values.update(leaf)
        else:
            errors.append("invalid_chart_breakdown")
    return values,errors


def component_band(value,maximum):
    return "low" if value<maximum*.5 else "middle" if value<maximum*.75 else "high"


def component_return(row,target,opportunity=False):
    e=row.get("outcomes",{}).get(target,{})
    if e.get("state") in ("target","stop","mark") and isinstance(e.get("return_pct"),(int,float)) and math.isfinite(e["return_pct"]):
        return e["return_pct"]
    if opportunity and e.get("state") in ("unfilled","gap_below_stop"):
        return 0
    return None


def component_association(pairs):
    """Pairwise-complete Pearson, descriptive only; enough observations
    AND realized session diversity, no coefficient for constant inputs."""
    n=len(pairs);sessions=len({d for d,_,_ in pairs})
    result=dict(n=n,sessions=sessions,r=None,status="insufficient_sample")
    if n<COMPONENT_MIN_OBSERVATIONS or sessions<COMPONENT_MIN_SESSIONS:
        return result
    a=[x for _,x,_ in pairs];b=[y for _,_,y in pairs]
    if len(set(a))<2 or len(set(b))<2:
        result["status"]="constant_input";return result
    result.update(r=round(statistics.correlation(a,b),4),status="descriptive_only")
    return result


def component_target(records,target):
    """Score band statistics on actual eligible or explicitly reference-only
    paper orders. The two scopes are never merged."""
    rows=[r for _,r,_ in records]
    stat=strategy_stats(rows,target)
    days={day for day,r,_ in records if component_return(r,target) is not None}
    opp=[component_return(r,target,True) for r in rows]
    use=[x for x in opp if x is not None]
    return dict(orders=len(rows),assessed=stat["assessed"],filled=stat["filled"],resolved=stat["resolved"],
        resolved_sessions=len(days),fill_pct=stat["fill_pct"],win_pct=stat["win_pct"],
        expectancy_pct=stat["expectancy_pct"],mean_r_multiple=stat["mean_r_multiple"],
        opportunity_assessed=len(use),opportunity_unknown=len(opp)-len(use),
        opportunity_expectancy_pct=round(statistics.mean(use),4) if use else None,
        ambiguous=stat["ambiguous"],missing=stat["missing"],unfilled=stat["unfilled"],cancelled=stat["gap_below_stop"],
        comparison_ready=stat["resolved"]>=COMPONENT_MIN_OBSERVATIONS and len(days)>=COMPONENT_MIN_SESSIONS)


def component_item(records,key,maximum):
    known=[(day,r,v[key]) for day,r,v in records if v[key] is not None]
    bands={}
    for b in COMPONENT_BANDS:
        members=[(day,r,value) for day,r,value in known if component_band(value,maximum)==b]
        bands[b]=dict(n=len(members),**{t:component_target(members,t) for t in STRATEGY_TARGETS})
    association={};contrasts={}
    for t in STRATEGY_TARGETS:
        assoc={}
        for opportunity in (False,True):
            pairs=[(d,val/maximum,x) for d,r,val in known
                   if (x:=component_return(r,t,opportunity)) is not None]
            assoc["opportunity_return" if opportunity else "resolved_return"]=component_association(pairs)
        association[t]=assoc
        high=bands["high"][t];low=bands["low"][t]
        contrasts[t]={k:round(high[k]-low[k],4) if high["comparison_ready"] and low["comparison_ready"]
                     and high[k] is not None and low[k] is not None else None
                     for k in ("win_pct","expectancy_pct","opportunity_expectancy_pct")}
    return dict(max_points=maximum,known=len(known),missing=len(records)-len(known),
        bands=bands,association=association,high_minus_low=contrasts)


def component_overlap(records,weights):
    """Only peer score pairs, not the chart total vs its constituents.
    Preserve pairwise sample size; missing credit never acts like zero."""
    main=[k for k in weights if not k.startswith("chart_")]
    leaves=[k for k in weights if k.startswith("chart_")]
    pairs=list(combinations(main,2))
    if leaves:
        pairs+=list(combinations(leaves,2))+[(a,b) for a in leaves for b in main if b!="chart"]
    return [dict(a=a,b=b,**component_association([(d,v[a]/weights[a],v[b]/weights[b])
              for d,_,v in records if v[a] is not None and v[b] is not None])) for a,b in pairs]


def component_performance(as_of):
    records,files,future=validated_strategy_records(as_of)
    grouped=defaultdict(list);invalid=defaultdict(lambda:defaultdict(int));excluded=0
    for day,n,row,band in records:
        model=row["model"];strategy=row["strategy"]
        if row["eligible"]:
            scopes=[("independent_eligible",strategy)]
            if row["selected"]:
                scopes.append(("selected_eligible",None))
        elif band=="unranked" and row["reference"] and (row["decision"]=="watch"
                or (row["decision"]=="skip" and row.get("research_reference") is True)):
            scopes=[("independent_watch_reference",strategy)]
        else:
            excluded+=1;continue
        values,errors=component_values(row)
        for scope,s in scopes:
            k=(model,n,scope,s)
            for err in errors:
                invalid[k][err]+=1
            # Broken root contract: no score is admitted. Broken leaf only:
            # keep validated main scores, leave leaf scores missing.
            grouped[k].append((day,row,values))
    groups=[]
    for model in STRATEGY_MODELS:
        for n in HORIZONS:
            scopes=[("selected_eligible",None)]+[(c,s) for c in ("independent_eligible","independent_watch_reference") for s in SCREEN_RULES]
            for scope,strategy in scopes:
                k=(model,n,scope,strategy);recs=grouped[k]
                weights=component_weights(model,strategy)
                groups.append(dict(model=model,sessions=n,scope=scope,strategy=strategy,orders=len(recs),
                    observed_sessions=len({d for d,_,_ in recs}),invalid_score_records=dict(invalid[k]),
                    items={item:component_item(recs,item,m) for item,m in weights.items()},
                    score_overlap=component_overlap(recs,weights)))
    return dict(review_count=files,future_reviews_excluded=future,excluded_nonreference_rows=excluded,
        score_bands=dict(low="0 <= fraction < .50",middle=".50 <= fraction < .75",high=".75 <= fraction <= 1"),
        min_observations=COMPONENT_MIN_OBSERVATIONS,min_sessions=COMPONENT_MIN_SESSIONS,
        sample_policy="descriptive_only_conditional_selection_no_causal_or_weight_updates",
        scope_note="selected eligible one stock per day/model; independent alternatives overlap; incomplete watch reference not buy",
        overlap_policy="pairwise_complete_Pearson_excludes_chart_parent_child; correlation_not_proof_of_duplicate_signal",
        costs="gross_before_fees_taxes_slippage",groups=groups)


def write_component_performance(day,now):
    """Keep JSON shards small enough for ordinary private GitHub reads."""
    report=component_performance(day);groups=report.pop("groups")
    head=dict(as_of=day,generated_at=now.isoformat(),model=COMPONENT_REVIEW_MODEL,
        official_publication_allowed=False,evaluation_status="paper_trial",
        source_ref=os.getenv("SOURCE_REF"),horizons=list(HORIZONS),targets=list(STRATEGY_TARGETS))
    shards=[]
    for model in STRATEGY_MODELS:
        for n in HORIZONS:
            selected=[g for g in groups if g["model"]==model and g["sessions"]==n]
            name=f"component_performance_{model}_{n}d_latest.json"
            write(BOOK/name,dict(head,score_model=model,sessions=n,groups=selected))
            shards.append(dict(score_model=model,sessions=n,path=f"output/evaluation/{name}",
                group_count=len(selected),eligible_orders=selected[0]["orders"],
                reference_orders_by_strategy={g["strategy"]:g["orders"] for g in selected
                    if g["scope"]=="independent_watch_reference"}))
    write(BOOK/"component_performance_latest.json",dict(head,**report,
        group_count=len(groups),reports=shards))


def outcome(plan, series, target):
    """One-day limit, first touch by horizon. No inference about intraday ordering."""
    b, s, t = plan["buy"], plan["stop"], plan[target]
    if not 0 < s < b < t:
        return {"state":"invalid"}
    if not series or not series[0]:
        return {"state":"missing"}
    o, h, l, c, _ = series[0]
    if o <= s:
        return {"state":"gap_below_stop"}
    if l > b:
        return {"state":"unfilled"}
    entry = min(o,b)
    best, worst = entry, entry
    def finish(state, exit_price, day):
        return dict(state=state, entry=entry, exit=exit_price, day=day,
                    return_pct=round(100*(exit_price/entry-1),4),
                    mfe_pct=round(100*(max(best,exit_price)/entry-1),4),
                    mae_pct=round(100*(min(worst,exit_price)/entry-1),4))
    for i, bar in enumerate(series,1):
        if not bar:
            return {"state":"missing","entry":entry}
        o,h,l,c,_ = bar
        if i > 1 and (o <= s or o >= t):
            return finish("stop" if o <= s else "target",o,i)
        if h >= t and (l <= s or (i == 1 and o > b and c < t)):
            return {"state":"ambiguous","entry":entry,"day":i}
        if l <= s:
            return finish("stop",s,i)
        if h >= t:
            return finish("target",t,i)
        best = max(best, c if i == 1 and o > b else h)
        worst = min(worst,l)
    return finish("mark",c,len(series))


def review(snapshot, bars, days):
    rows = []
    for x in snapshot["rows"]:
        hist = bars.get(x["code"],{})
        p = x["plan"]
        base = hist.get(snapshot["base_date"])
        line = {k:x[k] for k in ("code","strategy","score","max_score","rank","trial85","trial_source")}
        line["order"] = p["order"]
        if not base or abs(base[3]-x["close"]) > .001:
            line.update(state="missing_or_adjusted")
        else:
            series = [hist.get(d) for d in days]
            line["forward_pct"] = round(100*(series[-1][3]/x["close"]-1),4) if series[-1] else None
            if "buy" in p:
                for name in ("target1","target2"):
                    line[name] = outcome(p, series, name)
            else:
                line["state"] = "no_price"
        opt = x.get("optimized_plan")
        if isinstance(opt,dict) and opt.get("model")==OPTIMIZER_MODEL:
            line["optimized_order"]=opt["order"]
            if opt["order"]=="paper":
                line["optimized_outcomes"] = {name:(outcome(opt, [hist.get(d) for d in days], name)
                    if base and abs(base[3]-x["close"])<=.001 else {"state":"missing"})
                    for name in ("target1","target2")}
        rows.append(line)
    return rows


def summarize(rows, target):
    events = [r.get(target, {"state":r.get("state","missing")}) for r in rows]
    priced = [e for e in events if e["state"] in ("unfilled","gap_below_stop","target","stop","mark","ambiguous")]
    filled = [e for e in priced if "entry" in e]
    done = [e for e in filled if "return_pct" in e]
    def pct(n,total):
        return round(100*n/total,2) if total else None
    def avg(k):
        return round(statistics.mean(e[k] for e in done),4) if done else None
    returns = [r["forward_pct"] for r in rows if r.get("forward_pct") is not None]
    return dict(candidates=len(rows), assessed=len(priced), filled=len(filled), resolved=len(done),
        ambiguous=sum(e["state"] == "ambiguous" for e in events),
        fill_pct=pct(len(filled),len(priced)), win_pct=pct(sum(e["return_pct"]>0 for e in done),len(done)),
        target_pct=pct(sum(e["state"]=="target" for e in done),len(done)),
        stop_pct=pct(sum(e["state"]=="stop" for e in done),len(done)),
        expectancy_pct=avg("return_pct"), mean_mfe_pct=avg("mfe_pct"), mean_mae_pct=avg("mae_pct"),
        forward_mean_pct=round(statistics.mean(returns),4) if returns else None)


def tier(score, maximum):
    # Comparable paper-only bands, never the final market-adjusted rank.
    if score is None or not maximum:
        return "unknown"
    return next(label for cutoff,label in zip((90,80,70,60,50,0),"SABCDE")
                if score * 100 >= cutoff * maximum)


def aggregate():
    groups = defaultdict(list)
    for file in sorted((BOOK/"reviews").glob("*.json")):
        review_data = read(file)
        for row in review_data["rows"]:
            kind = row["order"]
            horizon = str(review_data["sessions"])
            for scope in ("all", "strategy:"+row["strategy"],
                          "rank:"+str(row["max_score"])+":"+str(row["rank"] or tier(row["score"],row["max_score"])),
                          "trial_rank:"+tier(row["trial85"],85),
                          "source:"+row["trial_source"], "market:"+str(review_data["market_band"])):
                groups[(horizon, kind, scope)].append(row)
    return [dict(sessions=int(n), group=group, order=order,
                 target1=summarize(items,"target1"), target2=summarize(items,"target2"))
            for (n,order,group),items in sorted(groups.items())]


def optimizer_aggregate():
    """Compare actual simulated-order subsets on common frozen v2 snapshots.
    Earlier v1-only plans are deliberately excluded (no hindsight reconstruction).
    """
    groups = defaultdict(list)
    for file in sorted((BOOK/"reviews").glob("*.json")):
        data=read(file)
        for row in data["rows"]:
            if "optimized_order" in row:
                groups[data["sessions"]].append(row)
    result=[]
    for horizon, rows in sorted(groups.items()):
        old=[r for r in rows if r["order"]=="paper"]
        new=[dict({k:v for k,v in r.items() if k not in ("target1","target2")},**{
            k:r.get("optimized_outcomes",{}).get(k,{"state":"missing"}) for k in ("target1","target2")})
            for r in rows if r["optimized_order"]=="paper"]
        result.append(dict(sessions=horizon,common_candidates=len(rows),
            baseline=dict(eligible=len(old),**{k:summarize(old,k) for k in ("target1","target2")}),
            optimized=dict(eligible=len(new),**{k:summarize(new,k) for k in ("target1","target2")})))
    return result


def execute(day, now, mode, verified):
    inputs = read(Path(".phase_inputs.json"))
    sessions = inputs["sessions"]
    idx = sessions.index(day)
    if inputs["base_date"] != day or day > str(now.date()) or (
            day == str(now.date()) and (now.hour,now.minute) < (15,30)):
        raise ValueError("not a completed session")
    official_path = ROOT/"strategy_hits_base_85_latest.json"
    official = read(official_path) if official_path.exists() else {}
    current = (official.get("base_date")==day and official.get("official_publication_allowed") is True
               and official.get("max_score")==85 and official.get("score_model")=="base_85_market_addon_15")
    ranking = official if current else read(ROOT/"strategy_hits_provisional_latest.json")
    if ranking["base_date"] != day or ranking["max_score"] not in (60,85):
        raise ValueError("invalid publication")
    if current:
        check_official(ranking)
    prior = []
    for past in reversed(sessions[idx-2:idx]):
        history = BOOK/"hits"/(past+".json")
        if not history.exists():
            break
        prior.append(set(read(history)))
    breadth = read(ROOT/"sector_breadth_latest.json")
    rows = make_rows(ranking, breadth, inputs["atr"], prior, inputs.get("pivots"))
    write(BOOK/"hits"/(day+".json"), [x["code"] for x in rows])
    ranked = sorted(rows,key=lambda x: -(x["trial85"] if x["trial85"] is not None else -1))
    trial = dict(base_date=day,generated_at=now.isoformat(),official_publication_allowed=False,
                 model="breadth_shadow_v1", source_run=os.getenv("GITHUB_RUN_ID"),
                 official85_available=current, fresh_etf_verified=verified and not Path(".phase_cached").exists(), cached_etf=Path(".phase_cached").exists(),
                 results=ranked, unique_stock_count=len(rows))
    write(BOOK/"trial_latest.json",trial)
    # Independent shadow results; never update official ranking or score fields.
    optimizer_rows=sorted(rows,key=lambda r:(r["optimized_evaluation"]["max_score"],
                          r["optimized_evaluation"]["score"]),reverse=True)
    write(BOOK/"optimizer_v2_latest.json",dict(base_date=day,generated_at=now.isoformat(),
        model=OPTIMIZER_MODEL, official_publication_allowed=False, evaluation_status="paper_trial",
        source_ref=os.getenv("SOURCE_REF"), source_ranking_status=ranking["publication_status"],
        market_adjustment="not_applied", unique_stock_count=len(rows),
        original_eligible=sum(r["plan"]["order"]=="paper" for r in rows),
        optimized_eligible=sum(r["optimized_plan"]["order"]=="paper" for r in rows),
        results=optimizer_rows))
    # v3 shadow output; missing expanded input is explicitly reported.
    expanded_path=Path(".phase_expanded.json")
    try:
        expanded=read(expanded_path) if expanded_path.exists() else None
    except (OSError,ValueError):
        expanded=None
    credit_scores,credit_status=authorized_credit_scores(os.getenv("CREDIT_SNAPSHOT_JSON"),
        day,sessions,now)
    v3_rows,coverage=make_v3_rows(ranking,inputs,rows,expanded,credit_scores)
    v3_rows.sort(key=lambda r:(r["evaluation"]["max_score"],
        -1 if r["evaluation"]["score"] is None else r["evaluation"]["score"]),reverse=True)
    write(BOOK/"optimizer_v3_latest.json",dict(base_date=day,generated_at=now.isoformat(),
        model=V3_MODEL,official_publication_allowed=False,evaluation_status="paper_trial",
        source_ref=os.getenv("SOURCE_REF"),source_ranking_status=ranking["publication_status"],
        market_adjustment="not_applied",expanded_coverage=coverage,
        entry_policy="price_eligible_and_B_or_better_and_not_both_MA25_down",
        original_stock_count=len(rows),unique_stock_count=len(v3_rows),
        extra_stock_count=len(v3_rows)-len(rows),
        price_eligible=sum(r["price_eligible"] for r in v3_rows),
        entry_eligible=sum(r["entry_decision"]=="eligible" for r in v3_rows),
        v2_combinations=sum(r["v2_plan"]["candidate_count"] for r in v3_rows),
        v3_combinations=sum(r["plan"]["candidate_count"] for r in v3_rows),
        results=[{k:v for k,v in r.items() if k not in ("v4_evaluation","v5_result","v6_result")} for r in v3_rows]))
    v4_rows=[dict(code=r["code"],name=r["name"],strategy=r["strategy"],close=r["close"],
                  source=r["source"],trend_summary=r["trend_summary"],plan=r["plan"],
                  price_eligible=r["price_eligible"],entry_decision=r["v4_evaluation"]["entry_decision"],
                  evaluation=r["v4_evaluation"],comparison_v3=r["evaluation"],
                  official_publication_allowed=False) for r in v3_rows]
    v4_rows.sort(key=lambda r:(r["evaluation"]["score"] is not None,
        r["evaluation"]["max_score"],r["evaluation"]["score"] if r["evaluation"]["score"] is not None
        else (r["evaluation"]["raw_score"] if r["evaluation"]["raw_score"] is not None else -1)),reverse=True)
    write(BOOK/"optimizer_v4_latest.json",dict(base_date=day,generated_at=now.isoformat(),
        model=V4_MODEL,weights=V4_WEIGHTS,official_publication_allowed=False,
        evaluation_status="paper_trial",source_ref=os.getenv("SOURCE_REF"),
        source_ranking_status=ranking["publication_status"],market_adjustment="not_applied",
        expanded_coverage=coverage,unique_stock_count=len(v4_rows),
        complete_evaluations=sum(r["evaluation"]["score"] is not None for r in v4_rows),
        entry_eligible=sum(r["entry_decision"]=="eligible" for r in v4_rows),results=v4_rows))
    v5_rows=[dict(code=r["code"],name=r["name"],close=r["close"],source=r["source"],
                  trend_summary=r["trend_summary"],comparison_v4=r["v4_evaluation"],
                  original_strategy=r["strategy"],**r["v5_result"],
                  official_publication_allowed=False) for r in v3_rows]
    v5_rows.sort(key=lambda r:(r["evaluation"]["score"] is not None,r["evaluation"]["max_score"],
        r["evaluation"]["score"] if r["evaluation"]["score"] is not None else
        r["evaluation"]["raw_score"] if r["evaluation"]["raw_score"] is not None else -1),reverse=True)
    write(BOOK/"optimizer_v5_latest.json",dict(base_date=day,generated_at=now.isoformat(),model=V5_MODEL,
        weights=V4_WEIGHTS,screen_contract=SCREEN_RULES,strategy_chart_weights=V5_CHART_WEIGHTS,
        strategy_rsi_ideal=V5_RSI_IDEAL,official_publication_allowed=False,evaluation_status="paper_trial",
        source_ref=os.getenv("SOURCE_REF"),source_ranking_status=ranking["publication_status"],
        market_adjustment="not_applied",expanded_coverage=coverage,unique_stock_count=len(v5_rows),
        matched_stock_count=sum(bool(r["matched_strategies"]) for r in v5_rows),
        complete_evaluations=sum(r["evaluation"]["score"] is not None for r in v5_rows),
        entry_eligible=sum(r["evaluation"]["entry_decision"]=="eligible" for r in v5_rows),results=v5_rows))
    v6_rows=[dict(code=r["code"],name=r["name"],close=r["close"],source=r["source"],
                  trend_summary=r["trend_summary"],comparison_v5=r["v5_result"]["evaluation"],
                  original_strategy=r["strategy"],**r["v6_result"],
                  official_publication_allowed=False) for r in v3_rows]
    v6_rows.sort(key=lambda r:(r["evaluation"]["score"] is not None,r["evaluation"]["max_score"],
        r["evaluation"]["score"] if r["evaluation"]["score"] is not None else
        r["evaluation"]["raw_score"] if r["evaluation"]["raw_score"] is not None else -1),reverse=True)
    internal_evidence=evidence_from_ranking(ranking,day,now.isoformat())
    combined_evidence=combined_evidence_from_ranking(ranking,day,now.isoformat(),internal_evidence)
    write(BOOK/"optimizer_v6_latest.json",dict(base_date=day,generated_at=now.isoformat(),model=V6_MODEL,
        weights=V6_WEIGHTS,screen_contract=SCREEN_RULES,strategy_chart_weights=V6_CHART_WEIGHTS,
        volume_thresholds=V6_VOLUME_THRESHOLDS,credit_source_status=credit_status,
        official_publication_allowed=False,evaluation_status="paper_trial",source_ref=os.getenv("SOURCE_REF"),
        source_ranking_status=ranking["publication_status"],market_adjustment="not_applied",
        market_internal_evidence=internal_evidence,combined_market_evidence=combined_evidence,
        decision_policy="binary_entry_v1",
        expanded_coverage=coverage,unique_stock_count=len(v6_rows),
        credit_evaluated_count=sum(r["evaluation"]["components"].get("credit") is not None for r in v6_rows),
        complete_evaluations=sum(r["evaluation"]["score"] is not None for r in v6_rows),
        entry_eligible=sum(r["evaluation"]["entry_decision"]=="eligible" for r in v6_rows),
        entry_skipped=sum(r["evaluation"]["entry_decision"]=="skip" for r in v6_rows),
        research_reference_count=sum(bool(r["evaluation"]["research_reference"]) for r in v6_rows),results=v6_rows))
    # A pre-open morning snapshot supersedes the previous evening's fallback.
    # Never reconstruct a plan from an already-open session.
    strategy_day = sessions[idx+1]
    planned = BOOK/"plans"/(strategy_day+".json")
    before_open = now < datetime.fromisoformat(strategy_day+"T09:00:00+09:00")
    if before_open and (not planned.exists() or (mode=="morning" and read(planned)["mode"]=="evening")):
        snap = dict(strategy_day=strategy_day, base_date=day, created_at=now.isoformat(),
            mode=mode, run_id=os.getenv("GITHUB_RUN_ID"), model="base_levels_v1",
            source_sha=os.getenv("SOURCE_REF"), ranking_generated_at=ranking["generated_at"],
            status=ranking["publication_status"], rows=rows, v3_rows=v3_rows)
        write(BOOK/"snapshots"/(strategy_day+"-"+mode+".json"),snap)
        write(planned,snap)
    for p in sorted((BOOK/"plans").glob("*.json")):
        if p.stem not in sessions or p.stem > day:
            continue
        start = sessions.index(p.stem)
        frozen = read(p)
        if start < 1 or frozen["base_date"] != sessions[start-1] or frozen["strategy_day"] != p.stem:
            continue
        if datetime.fromisoformat(frozen["created_at"]) >= datetime.fromisoformat(p.stem+"T09:00:00+09:00"):
            raise ValueError("late snapshot")
        for n in HORIZONS:
            if start+n > idx+1:
                continue
            if "v3_rows" in frozen:
                # Separate strategy-level ledger; original selected model
                # reviews, snapshots and production scores remain untouched.
                strategy_path=BOOK/"strategy_reviews"/f"{p.stem}-{n}.json"
                if not strategy_path.exists() or read(strategy_path).get("pending",True):
                    strategy_dates=sessions[start:start+n]
                    strategy_rows=strategy_review(frozen,inputs["bars"],strategy_dates)
                    if strategy_path.exists():
                        strategy_rows=preserve_strategy_outcomes(read(strategy_path)["rows"],strategy_rows)
                    strategy_pending=any(e["state"]=="missing" for r in strategy_rows for e in r.get("outcomes",{}).values())
                    write(strategy_path,dict(model=STRATEGY_REVIEW_MODEL,strategy_day=p.stem,sessions=n,
                        end_date=strategy_dates[-1],pending=strategy_pending,rows=strategy_rows))
                v3_path=BOOK/"v3_reviews"/f"{p.stem}-{n}.json"
                if not v3_path.exists() or read(v3_path).get("pending",True):
                    v3_dates=sessions[start:start+n]
                    outcomes=v3_review(frozen["v3_rows"],frozen,inputs["bars"],v3_dates)
                    if v3_path.exists():
                        old={r["code"]:r for r in read(v3_path)["rows"]}
                        for r in outcomes:
                            for k in ("v2_outcomes","v3_outcomes","v5_outcomes","v6_outcomes"):
                                previous=old.get(r["code"],{}).get(k,{})
                                for t,event in previous.items():
                                    if event["state"]!="missing":
                                        r.setdefault(k,{})[t]=event
                    pending=any(e["state"]=="missing" for r in outcomes for k in ("v2_outcomes","v3_outcomes","v5_outcomes","v6_outcomes")
                                for e in r.get(k,{}).values())
                    write(v3_path,dict(strategy_day=p.stem,sessions=n,end_date=v3_dates[-1],
                                        pending=pending,rows=outcomes))
            path = BOOK/"reviews"/f"{p.stem}-{n}.json"
            if path.exists() and not read(path)["pending"]:
                continue
            dates = sessions[start:start+n]
            outcome_rows = review(frozen,inputs["bars"],dates)
            if path.exists():
                previous = {z["code"]:z for z in read(path)["rows"]}
                outcome_rows = [previous[z["code"]] if not missing(previous[z["code"]]) else z
                                for z in outcome_rows]
            internal = (frozen["rows"][0].get("market_internal") or {}) if frozen["rows"] else {}
            ratio = internal.get("advancing_ratio")
            band = "unknown" if ratio is None else "up60" if ratio>=60 else "down40" if ratio<40 else "middle"
            write(path,dict(strategy_day=p.stem, sessions=n, end_date=dates[-1], market_band=band,
                            pending=any(map(missing,outcome_rows)),rows=outcome_rows))
    write(BOOK/"summary.json",dict(as_of=day, generated_at=now.isoformat(), groups=aggregate(),
          horizons=list(HORIZONS), plan_count=len(list((BOOK/"plans").glob("*.json"))),
          review_count=len(list((BOOK/"reviews").glob("*.json")))))
    write(BOOK/"optimizer_v2_summary.json",dict(as_of=day,generated_at=now.isoformat(),
        model=OPTIMIZER_MODEL,official_publication_allowed=False,horizons=list(HORIZONS),
        comparison=optimizer_aggregate()))
    write(BOOK/"optimizer_v3_summary.json",dict(as_of=day,generated_at=now.isoformat(),
        model=V3_MODEL,official_publication_allowed=False,horizons=list(HORIZONS),
        comparison=v3_aggregate()))
    write(BOOK/"optimizer_v4_summary.json",dict(as_of=day,generated_at=now.isoformat(),
        model=V4_MODEL,official_publication_allowed=False,horizons=list(HORIZONS),
        comparison=v4_aggregate()))
    write(BOOK/"optimizer_v5_summary.json",dict(as_of=day,generated_at=now.isoformat(),
        model=V5_MODEL,official_publication_allowed=False,horizons=list(HORIZONS),comparison=v5_aggregate()))
    write(BOOK/"optimizer_v6_summary.json",dict(as_of=day,generated_at=now.isoformat(),
        model=V6_MODEL,official_publication_allowed=False,horizons=list(HORIZONS),comparison=v6_aggregate()))
    write(BOOK/"strategy_performance_latest.json",dict(as_of=day,generated_at=now.isoformat(),
        model=STRATEGY_REVIEW_MODEL,official_publication_allowed=False,evaluation_status="paper_trial",
        horizons=list(HORIZONS),targets=list(STRATEGY_TARGETS),
        entry_policy="next_session_limit_only_skip_open_at_or_below_stop",
        exit_policy="first_stop_or_target_else_horizon_close_ambiguous_excluded",
        costs="gross_before_fees_taxes_slippage",scope_note="cohorts_overlap_do_not_sum; reference_not_buy",
        **strategy_performance()))
    write(BOOK/"rank_performance_latest.json",dict(as_of=day,generated_at=now.isoformat(),
        model=RANK_REVIEW_MODEL,official_publication_allowed=False,evaluation_status="paper_trial",
        horizons=list(HORIZONS),targets=list(STRATEGY_TARGETS),
        costs="gross_before_fees_taxes_slippage",**rank_performance(day)))
    write_component_performance(day,now)
    print("Phase one:",day,"ETF official",current,"trial",len(rows),"snapshot",planned.exists())


def missing(row):
    return (row.get("forward_pct") is None or any(row.get(k,{}).get("state")=="missing"
                                                 for k in ("target1","target2"))
            or any(x.get("state")=="missing" for x in row.get("optimized_outcomes",{}).values()))


def check_official(ranking):
    from sector_indices import SECTORS
    sector = read(ROOT/"sector_indices_latest.json")
    day = ranking["base_date"]
    expected = {(a["sector"],a["symbol"]) for a in SECTORS}
    if (sector.get("latest_base_date") != day or sector.get("failure_count") != 0
        or sector.get("sector_count") != 18 or sector.get("processed_count") != 18
        or len(sector["results"]) != 18 or {(r["sector"],r["symbol"]) for r in sector["results"]} != expected
        or not all(r["base_date"]==day and 0 < r["close"] < math.inf for r in sector["results"])):
        raise ValueError("ETF identity/date mismatch")
    if (not ranking["results"] or ranking["publication_status"]!="official" or
        ranking["evaluation_status"]!="official" or ranking["market_max_score"]!=15 or
        len({r["code"] for r in ranking["results"]}) != ranking["unique_stock_count"]
        or len(ranking["results"]) != ranking["unique_stock_count"]):
        raise ValueError("official metadata")
    for item in ranking["results"]:
        code = item["code"]
        f = item["final_evaluation"]
        b = f["score_breakdown"]
        parts = [b[k] for k in ("strategy_fit","sector","technical","volume_supply")]
        total = round(min(85,sum(parts)+f["multi_strategy_bonus"]+f["consecutive_hit_bonus"]),1)
        if (item["base_date"]!=day or item["metrics"]["base_date"]!=day or item["metrics"]["code"]!=code
            or f["max_score"]!=85 or f["evaluation_status"]!="official" or f["publication_status"]!="official"
            or not f["official_publication_allowed"] or b["market"] is not None
            or not (0<=f["multi_strategy_bonus"]<=3 and 0<=f["consecutive_hit_bonus"]<=2)
            or not all(0<=v<=cap for v,cap in zip(parts,(35,25,15,10))) or total!=f["final_score"]
            or read(ROOT/"stocks_base_85"/(code+".json")) != item):
            raise ValueError("official mismatch: "+code)


if __name__ == "__main__":
    execute(os.environ["BASE_DATE"],datetime.now(JST),os.environ["PLAN_MODE"],
            os.environ["SECTOR_VALIDATION"]=="success" and os.environ["SECTOR_UPDATE"]=="success")


def reuse_etf():
    """An unsuccessful download may only reuse a verified snapshot for exactly this close."""
    from sector_indices import SECTORS
    data = read(ROOT/"sector_indices_latest.json")
    day = os.environ["BASE_DATE"]
    expected = {(r["sector"],r["symbol"]) for r in SECTORS}
    if (data["latest_base_date"] != day or data["sector_count"] != 18
        or data["failure_count"] or data["processed_count"] != 18 or len(data["results"]) != 18
        or {(r["sector"],r["symbol"]) for r in data["results"]} != expected
        or not all(r["base_date"]==day and 0 < r["close"] < math.inf
                   and r["data_quality_status"]=="ok"
                   and r.get("history_validation")=="xtks_consecutive_v1" for r in data["results"])):
        raise ValueError("No verified same-session ETF backup")
    Path(".phase_cached").touch()
    print("Using verified same-session ETF snapshot",day)

