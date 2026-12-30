"""Private prospective gate research. No broker access, no production scoring.
Only plans observed before the session open; never reconstruct from later bars.
"""
import json, math, re, statistics, hashlib
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from limit_depth_research import variants as limit_variants, aggregate as limit_aggregate, excursion_summary, post_target_summary, unfilled_summary, paired as limit_pair, DEPTHS
from market_internal import frozen_regimes, market_regime, REGIME_BASES, REGIMES

MODEL='frozen_order_gate_research_v1'
SOURCE='strategy_volume_credit_v6'
STRATEGIES=('25MA_pullback','reacceleration_pullback','initial_breakout_pullback','volume_initial_catch')
HORIZONS=(1,3,5)
TARGETS=('target1','target2')
ATR_BANDS=('<0.50','0.50-<0.75','0.75-<1.00','1.00-1.50','>1.50')
RR_BANDS=('<1.0','1.0-<1.5','1.5-<2.0','>=2.0')
# Predeclared variants; only thresholds change, prices never change.
VARIANTS={'baseline':(.75,1.5),'atr_025':(.25,1.5),'atr_040':(.4,1.5),
          'atr_050':(.5,1.5),'atr_100':(1.,1.5),'rr_100':(.75,1.),'rr_200':(.75,2.)}
JST=ZoneInfo('Asia/Tokyo')
RESOLVED={'stop','target','mark'}

def number(v): return type(v) in (int,float) and math.isfinite(v)
def aware(v):
    d=datetime.fromisoformat(v)
    if d.tzinfo is None: raise ValueError('time zone required')
    return d.astimezone(JST)
def digest(v): return hashlib.sha256(json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def calendar(sessions):
    if not isinstance(sessions,list) or sessions!=sorted(set(sessions)) or any(date.fromisoformat(d).isoformat()!=d for d in sessions): raise ValueError('invalid verified sessions')
    return sessions

def window(base,day,generated,recorded,sessions):
    i=calendar(sessions).index(day)
    if i<1 or sessions[i-1]!=base or not aware(base+'T15:30:00+09:00')<=aware(generated)<=aware(recorded)<aware(day+'T09:00:00+09:00'):
        raise ValueError('not a prospective pre-open observation')

def ratio_band(v,limits,labels): return next((s for t,s in zip(limits,labels) if v<t),labels[-1])
def gate_pass(p, thresholds): return thresholds[0]<=p['atr_ratio']<=1.5 and p['rr1']>=thresholds[1]

def plan_data(p):
    values=[p.get(k) for k in ('buy','stop','target1','target2','atr14')]
    if not all(number(v) and v>0 for v in values): return None
    b,s,t,u,a=values
    if not 0<s<b<t<u: return None
    # Only the existing optimizer's anchored combinations; no invented price.
    if p.get('model')!='support_resistance_v3' or p.get('official_publication_allowed') is not False or not all(number(p.get(k)) and p[k]>0 for k in ('entry_anchor','stop_anchor','target1_anchor','target2_anchor')): return None
    risk=b-s; at=risk/a; rr=(t-b)/risk; rr2=(u-b)/risk
    if at>1.5 or any(not number(p.get(k)) or not math.isclose(p[k],v,rel_tol=1e-8,abs_tol=1e-8) for k,v in [('risk',risk),('atr_ratio',at),('rr1',rr),('rr2',rr2)]): return None
    if (p.get('order')=='paper')!=gate_pass(dict(atr_ratio=at,rr1=rr),VARIANTS['baseline']): return None
    if p.get('order') not in ('paper','skip'): return None
    if p['order']=='skip' and p.get('reason') not in ('atr_below_0.75','rr1_below_1.5','atr_below_0.75,rr1_below_1.5'): return None
    return dict(buy=b,stop=s,target1=t,target2=u,atr14=a,atr_ratio=at,rr1=rr,rr2=rr2,order=p['order'])

SHADOW_MODELS={
    "strategy_entry":("strategy_entry_research","strategy_observed_entry_v1"),
    "strategy_entry_wide":("strategy_entry_wide_research","strategy_observed_entry_wide_v1"),
    "role_reversal":("role_reversal_research","confirmed_resistance_retest_v1"),
}
ADJUSTMENT_POLICY=dict(lookback_signal_sessions=20,review_every_new_sessions=5,
    primary_horizon=3,minimum_paired=30,minimum_sessions=5,minimum_fills_each=10,
    hypothetical_cost_pct=.10,minimum_net_delta_pct=.05,
    max_stop_rate_increase_pp=5,max_fill_rate_decrease_pp=10,
    official_publication_allowed=False,auto_apply=False)


def frozen_shadows(row,st,baseline,ev,close):
    """Freeze only contemporaneous validated comparisons. No old-plan backfill."""
    out={}
    for name,(field,model) in SHADOW_MODELS.items():
        if field not in row: continue
        unknown=dict(model=model,status="unavailable",official_publication_allowed=False)
        out[name]=unknown
        try:
            block=row[field]
            if block["model"]!=model or block["official_publication_allowed"] is not False:
                continue
            matched=[a for a in block["alternatives"] if a["strategy"]==st]
            if len(matched)!=1: continue
            a=matched[0];p=a["plan"];e=a["evaluation"]
            if (a["model"]!=model or a["official_publication_allowed"] is not False
                or p.get("official_publication_allowed") is not False
                or p.get(name,{}).get("status")!="evaluated"
                or e.get("model")!=SOURCE or e.get("official_publication_allowed") is not False
                or e.get("weights")!=ev["weights"] or e.get("screen_contract")!=ev["screen_contract"]
                or e.get("chart_breakdown")!=ev.get("chart_breakdown")
                or any(e["components"].get(k)!=ev["components"].get(k)
                       for k in ("chart","sector","market","credit"))
                or a["baseline_decision"]!=ev["entry_decision"]
                or a["baseline_price_eligible"]!=(baseline.get("order")=="paper")
                or a["trial_decision"]!=e["entry_decision"] or a["price_eligible"]!=(p.get("order")=="paper")):
                continue
            base,trial=plan_data(baseline),plan_data(p)
            if any(v is not None and v["buy"]>=close for v in (base,trial)): continue
            # A true no-combination is observed no order, not missing input.
            if any(v is None and q.get("reason")!="no_anchored_price_combination"
                   for v,q in ((base,baseline),(trial,p))): continue
            if p["order"]=="paper" and trial is None: continue
            decision=e["entry_decision"]
            if decision not in ("eligible","watch","skip"): continue
            if decision=="eligible" and (p["order"]!="paper" or e.get("rank") not in ("S","A","B")
                    or (e.get("chart_breakdown") or {}).get("entry_confirmed") is not True): continue
            out[name]=dict(model=model,status="observed",official_publication_allowed=False,
                           price=trial,decision=decision,
                           changed=base!=trial,reason=p.get("reason"))
        except (KeyError,TypeError,ValueError,AttributeError):
            continue
    return out


def shadow_comparison(rows,name,target,scope):
    """Same opportunity denominator, no trade = zero only for known skip.
    Missing/ambiguous outcomes exclude both sides. Never optimize on old data.
    """
    paired=[];missing=ambiguous=known=0;unavailable=0
    for day,r in rows:
        v=r.get("shadow_variants",{}).get(name)
        if not v or v.get("status")!="observed":
            unavailable+=1;continue
        baseline,trial=r.get("price"),v.get("price")
        use_a=bool(baseline and baseline["order"]=="paper")
        use_b=bool(trial and trial["order"]=="paper")
        if scope=="entry_decision":
            use_a=use_a and r["original_decision"]=="eligible"
            use_b=use_b and v["decision"]=="eligible"
        if not (use_a or use_b): continue
        # Compare policy changes, not days when both policies do the same.
        if use_a==use_b and baseline==trial: continue
        known+=1
        a=r["outcomes"].get(target,{"state":"missing"}) if use_a else {"state":"no_order"}
        b=r.get("shadow_outcomes",{}).get(name,{}).get(target,{"state":"missing"}) if use_b else {"state":"no_order"}
        states={a["state"],b["state"]}
        if "missing" in states: missing+=1;continue
        if "ambiguous" in states: ambiguous+=1;continue
        if not states<=RESOLVED|{"no_order","unfilled","gap_below_stop"}:
            raise ValueError("unknown shadow outcome")
        paired.append((day,a,b))
    def side(i):
        events=[p[i] for p in paired]
        filled=[e for e in events if e["state"] in RESOLVED]
        def pct(x,n):return round(100*x/n,2) if n else None
        net=[e["return_pct"]-ADJUSTMENT_POLICY["hypothetical_cost_pct"] if e["state"] in RESOLVED else 0 for e in events]
        raw=[e["return_pct"] if e["state"] in RESOLVED else 0 for e in events]
        return dict(fills=len(filled),no_order=sum(e["state"]=="no_order" for e in events),
                    fill_pct=pct(len(filled),len(events)),stop_pct=pct(sum(e["state"]=="stop" for e in filled),len(filled)),
                    win_pct=pct(sum(e["return_pct"]>0 for e in filled),len(filled)),
                    opportunity_pct=round(statistics.mean(raw),4) if raw else None,
                    net_opportunity_pct=round(statistics.mean(net),4) if net else None,
                    excursions=excursion_summary(filled),post_target=post_target_summary(filled),
                    unfilled_diagnostics=unfilled_summary(events))
    a,b=side(1),side(2);n=len(paired);days=len(set(p[0] for p in paired));pol=ADJUSTMENT_POLICY
    delta=round(b["net_opportunity_pct"]-a["net_opportunity_pct"],4) if n else None
    ready=n>=pol["minimum_paired"] and days>=pol["minimum_sessions"] and min(a["fills"],b["fills"])>=pol["minimum_fills_each"]
    status="insufficient_evidence"
    if ready:
        improvement=(delta>=pol["minimum_net_delta_pct"] and
                     b["stop_pct"]<=a["stop_pct"]+pol["max_stop_rate_increase_pp"] and
                     b["fill_pct"]>=a["fill_pct"]-pol["max_fill_rate_decrease_pp"])
        status="candidate_for_forward_validation" if improvement else "retain_baseline"
    return dict(changed_opportunities=known,paired=n,paired_sessions=days,missing_pairs=missing,
                ambiguous_pairs=ambiguous,unavailable_rows=unavailable,baseline=a,alternative=b,
                net_opportunity_delta_pct=delta,comparison_ready=ready,review_status=status,
                official_publication_allowed=False,auto_apply=False)


def freeze(s,day,recorded,sessions,mode,provenance):
    if mode not in ('morning','evening') or s.get('model')!=SOURCE or s.get('evaluation_status')!='paper_trial' or s.get('official_publication_allowed') is not False or not re.fullmatch(r'[0-9a-f]{40}',s.get('source_ref','')): raise ValueError('unverified v6 source')
    base=s['base_date']; window(base,day,s['generated_at'],recorded,sessions)
    if not isinstance(provenance,dict) or not provenance.get('kind') or not provenance.get('id'): raise ValueError('provenance required')
    result=[]; excluded=[]; codes=set(); weights={'chart':30,'sector':25,'market':10,'credit':5,'order_fit':30}
    if s.get('weights')!=weights or len(s['results'])!=s['unique_stock_count']: raise ValueError('invalid cohort')
    for row in s['results']:
        code=row['code'];tr=row['trend_summary'];close=row['close']
        if code in codes or not re.fullmatch('[0-9A-Z]{4}',code) or row.get('official_publication_allowed') is not False or tr.get('base_date')!=base or not number(close) or close<=0: raise ValueError('invalid source row')
        codes.add(code); seen=set()
        if not row['alternatives']:
            if row['plan'].get('order')!='skip' or row['plan'].get('reason')!='no_matching_screen':
                raise ValueError('unexpected empty alternatives')
            excluded.append(dict(code=code,reason='no_matching_screen'))
            continue
        for a in row['alternatives']:
            st=a['strategy'];ev=a['evaluation'];p=a['plan']
            if st in seen or st not in STRATEGIES or ev.get('model')!=SOURCE or ev.get('weights')!=weights or ev.get('official_publication_allowed') is not False or ev.get('screen_contract',{}).get('matched') is not True: raise ValueError('invalid alternative')
            seen.add(st); selected=st==row['strategy']; prices=plan_data(p)
            if p.get('order') not in ('paper','skip') or (p['order']=='paper' and prices is None):
                raise ValueError('unverified paper order')
            if ev.get('entry_decision') not in ('eligible','watch','skip'):raise ValueError('unknown entry decision')
            if s.get('decision_policy')=='binary_entry_v1':
                blockers=ev.get('entry_blockers')
                if (ev.get('decision_policy')!='binary_entry_v1' or ev['entry_decision'] not in ('eligible','skip')
                    or not isinstance(blockers,list) or any(not isinstance(x,str) or not x for x in blockers)
                    or bool(blockers)!=(ev['entry_decision']=='skip') or type(ev.get('research_reference')) is not bool
                    or (ev['research_reference'] and ev['entry_decision']!='skip')):
                    raise ValueError('binary entry contract')
            if ev.get('entry_decision')=='eligible' and (p['order']!='paper' or ev.get('rank') not in ('S','A','B') or (ev.get('chart_breakdown') or {}).get('entry_confirmed') is not True):
                raise ValueError('invalid eligible decision')
            if selected and (p!=row['plan'] or ev!=row['evaluation']): raise ValueError('selected row mismatch')
            parts=ev['components']; missing=[k for k,v in parts.items() if v is None]
            if set(parts)!=set(weights) or any(v is not None and (not number(v) or not 0<=v<=weights[k]) for k,v in parts.items()) or set(missing)!=set(ev['missing_components']): raise ValueError('invalid components')
            if s.get('decision_policy')=='binary_entry_v1' and (
                    (ev['entry_decision']=='eligible' and (missing or ev.get('research_reference')))
                    or (ev['entry_decision']=='skip' and ev.get('rank') in ('S','A','B'))):
                raise ValueError('binary decision contradicts missing evidence or rank')
            result.append(dict(code=code,strategy=st,selected=selected,base_close=close,price=prices,
                original_order=p['order'],original_decision=ev['entry_decision'],reason=p.get('reason'),
                research_reference=ev.get('research_reference') is True,entry_blockers=ev.get('entry_blockers'),
                chart_confirmed=(ev.get('chart_breakdown') or {}).get('entry_confirmed') is True,
                stock_direction=tr.get('stock_ma25_direction'),sector_direction=tr.get('sector_ma25_direction'),
                missing_components=missing,score=ev.get('score'),rank=ev.get('rank'),
                cap_reasons=ev.get('cap_reasons',[]),components=parts,limit_variants=limit_variants(prices,close)))
            shadows=frozen_shadows(row,st,p,ev,close)
            if shadows: result[-1]["shadow_variants"]=shadows
        if row['strategy'] not in seen: raise ValueError('missing selected strategy')
    return dict(model=MODEL,source_model=SOURCE,official_publication_allowed=False,mode=mode,
        base_date=base,strategy_day=day,generated_at=s['generated_at'],recorded_at=recorded,
        source_ref=s['source_ref'],source_provenance=provenance,source_digest=digest(s),limit_depth_model='prospective_limit_depth_v1',
        market_regimes=frozen_regimes(s),rows=result,excluded_unmatched=excluded)

def good_bar(v):
    return isinstance(v,(list,tuple)) and len(v)==5 and all(number(x) for x in v) and v[4]>0 and 0<v[2]<=min(v[0],v[3])<=max(v[0],v[3])<=v[1]

def replay(p,series,target):
    if not series or not good_bar(series[0]): return {'state':'missing'}
    b,s,t=p['buy'],p['stop'],p[target]; o,h,l,c,_=series[0]
    # Existing paper policy: cancel if open through stop; not a fill guarantee.
    if o<=s: return {'state':'gap_below_stop'}
    if l>b:
        # Entry orders are valid on the entry session only. Later touches
        # describe the price path, not a delayed entry or a missed profit.
        def pct(x):return round(100*(x/b-1),4)
        observation=dict(method="unfilled_limit_target_path_v1",
            first_day_target_hit=h>=t, opened_at_or_above_target=o>=t,
            first_day_gap_pct=pct(l),first_day_gap_atr=round((l-b)/p["atr14"],4),
            horizon_complete=all(good_bar(v) for v in series),
            horizon_target_hit=None)
        if observation["horizon_complete"]:
            observation["horizon_target_hit"]=any(v[1]>=t for v in series)
        return dict(state="unfilled",unfilled_observation=observation)
    entry=min(o,b)
    best=possible_best=worst=possible_worst=entry
    def known(px):
        nonlocal best,possible_best,worst,possible_worst
        best=max(best,px); possible_best=max(possible_best,px)
        worst=min(worst,px); possible_worst=min(possible_worst,px)
    def done(state,px,i):
        known(px)
        def pct(x): return round(100*(x/entry-1),4)
        event=dict(state=state,entry=entry,exit=px,day=i,return_pct=pct(px),r_multiple=round((px-entry)/(b-s),4),
            excursion=dict(method="daily_ohlc_holding_bounds_v1",
                mfe_pct_min=pct(best),mfe_pct_max=pct(possible_best),
                mae_pct_min=pct(possible_worst),mae_pct_max=pct(worst)))
        if state=="target":
            # Only complete sessions strictly AFTER the simulated exit day.
            # The exit bar's high/low may precede exit; never infer chronology.
            tail=series[i:]
            already=(px>=p["target2"]) if target=="target1" else None
            follow=dict(method="later_session_price_path_v1",later_sessions=len(tail),
                        status="no_later_session" if not tail else "missing_later_bar",
                        target2_already_at_exit=already,target2_later_hit=None,
                        later_high_vs_exit_pct=None,later_low_vs_exit_pct=None,
                        horizon_close_vs_exit_pct=None)
            if tail and all(good_bar(v) for v in tail):
                high=max(v[1] for v in tail); low=min(v[2] for v in tail)
                def from_exit(v):return round(100*(v/px-1),4)
                follow.update(status="observed",later_high_vs_exit_pct=from_exit(high),
                    later_low_vs_exit_pct=from_exit(low),horizon_close_vs_exit_pct=from_exit(tail[-1][3]),
                    target2_later_hit=(high>=p["target2"]) if already is False else None)
            event["post_target"]=follow
        return event
    for i,v in enumerate(series,1):
        if not good_bar(v): return dict(state='missing',entry=entry)
        o,h,l,c,_=v
        if i>1 and (o<=s or o>=t): return done('stop' if o<=s else 'target',o,i)
        from_open=i>1 or o<=b
        if from_open: known(o)
        if h>=t and (l<=s or (i==1 and o>b and c<t)): return dict(state='ambiguous',entry=entry,day=i)
        if l<=s:
            # The high may precede entry or follow the stop. The stop
            # itself is known; prices below it do not belong to the trade.
            possible_best=max(possible_best,h)
            return done('stop',s,i)
        if h>=t:
            # The low may precede entry or follow the target. The target
            # itself is known; prices above it do not belong to the trade.
            possible_worst=min(possible_worst,l)
            return done('target',t,i)
        # Full held bar: H/L are both known. For a limit filled after
        # the open, the day's high may precede entry; low and close are
        # observed at/after fill in the no-exit path.
        known(l); known(c)
        if from_open: known(h)
        else: possible_best=max(possible_best,h)
    return done('mark',series[-1][3],len(series))

def review(frozen,bars,sessions,horizon,as_of):
    if frozen.get('model')!=MODEL or frozen.get('official_publication_allowed') is not False or horizon not in HORIZONS: raise ValueError('wrong research schema')
    day=frozen['strategy_day'];base=frozen['base_date'];window(base,day,frozen['generated_at'],frozen['recorded_at'],sessions)
    i=sessions.index(day); dates=sessions[i:i+horizon]
    if len(dates)!=horizon or dates[-1]>as_of: return None
    rows=[]
    for r in frozen['rows']:
        hist=bars.get(r['code'],{});b=hist.get(base); series=[hist.get(d) for d in dates]
        valid=good_bar(b) and math.isclose(b[3],r['base_close'],rel_tol=0,abs_tol=.001)
        p=r['price'];event={};forward=None;post={}
        if valid and good_bar(series[-1]): forward=round(100*(series[-1][3]/r['base_close']-1),4)
        if p:
            for t in TARGETS:
                e=replay(p,series,t) if valid else {'state':'missing'};event[t]=e
                # Later-session rebound; no same-bar chronological inference.
                if e['state']=='stop':
                    tail=series[e['day']:]; post[t]=dict(recovered_to_entry=(series[-1][3]>=e['entry'] if good_bar(series[-1]) else None),
                        later_target_hit=any(v[1]>=p[t] for v in tail if good_bar(v)) if tail and all(good_bar(v) for v in tail) else None)
        depth={}
        if frozen.get('limit_depth_model')=='prospective_limit_depth_v1':
            for name,v in r.get('limit_variants',{}).items():
                depth[name]={t:replay(v,series,t) if valid else {'state':'missing'} for t in TARGETS}
        rows.append(dict(**r,forward_pct=forward,outcomes=event,stop_followup=post,limit_outcomes=depth))
        if r.get("shadow_variants"):
            rows[-1]["shadow_outcomes"]={}
            for name,v in r["shadow_variants"].items():
                p=v.get("price")
                if v.get("status")=="observed" and p and p["order"]=="paper":
                    rows[-1]["shadow_outcomes"][name]={t:replay(p,series,t) if valid else {"state":"missing"} for t in TARGETS}
    return dict(model=MODEL,strategy_day=day,end_date=dates[-1],horizon=horizon,official_publication_allowed=False,plan_digest=digest(frozen),rows=rows,
                market_regimes=frozen.get('market_regimes'))

def merge_review(old,new):
    if old['plan_digest']!=new['plan_digest'] or old['horizon']!=new['horizon'] or old['end_date']!=new['end_date']: raise ValueError('frozen cohort changed')
    if old.get('market_regimes') is not None and old['market_regimes']!=new.get('market_regimes'):raise ValueError('frozen market regime changed')
    new['market_regimes']=old.get('market_regimes')  # never backfill legacy review context
    a={(x['code'],x['strategy']):x for x in old['rows']}
    if len(a)!=len(old['rows']) or set(a)!={(x['code'],x['strategy']) for x in new['rows']}: raise ValueError('review identity changed')
    for x in new['rows']:
        prev=a[(x['code'],x['strategy'])]
        for t,e in prev['outcomes'].items():
            if e['state']!='missing': x['outcomes'][t]=e
        for name,events in prev.get('limit_outcomes',{}).items():
            for t,e in events.items():
                if e['state']!='missing': x['limit_outcomes'].setdefault(name,{})[t]=e
        for name,events in prev.get("shadow_outcomes",{}).items():
            for t,e in events.items():
                if e["state"]!="missing": x.setdefault("shadow_outcomes",{}).setdefault(name,{})[t]=e
        if prev['forward_pct'] is not None: x['forward_pct']=prev['forward_pct']
        for t,p in prev['stop_followup'].items():
            for k,v in p.items():
                if v is not None: x['stop_followup'].setdefault(t,{})[k]=v
    return new

def stats(rows,t):
    events=[(d,r,r['outcomes'][t]) for d,r in rows if t in r['outcomes']]; done=[(d,r,e) for d,r,e in events if e['state'] in RESOLVED]
    counts=Counter(e['state'] for _,_,e in events); filled=len(done)+counts['ambiguous']; assessed=filled+counts['unfilled']+counts['gap_below_stop']; returns=[e['return_pct'] for _,_,e in done]
    def pct(x,y): return round(x/y*100,2) if y else None
    def mean(xs): return round(statistics.mean(xs),4) if xs else None
    n=len(done); ds=len({d for d,_,_ in done}); winners=sum(v>0 for v in returns)
    stopped=[r['stop_followup'].get(t,{}) for _,r,e in done if e['state']=='stop']; known=[x['recovered_to_entry'] for x in stopped if x.get('recovered_to_entry') is not None]
    later=[x['later_target_hit'] for x in stopped if x.get('later_target_hit') is not None]
    return dict(candidates=len(rows),priced=len(events),no_price=len(rows)-len(events),assessed=assessed,filled=filled,resolved=n,resolved_sessions=ds,missing=counts['missing'],missing_with_known_entry=sum(e['state']=='missing' and 'entry' in e for _,_,e in events),ambiguous=counts['ambiguous'],unfilled=counts['unfilled'],cancelled=counts['gap_below_stop'],
        fill_pct=pct(filled,assessed),win_pct=pct(winners,n),stop_pct=pct(counts['stop'],n),expectancy_pct=mean(returns),mean_r=mean([e['r_multiple'] for _,_,e in done]),worst_return_pct=min(returns) if returns else None,
        opportunity_expectancy_pct=mean(returns+[0]*(counts['unfilled']+counts['gap_below_stop'])),ambiguous_win_bounds_pct=[pct(winners,n+counts['ambiguous']),pct(winners+counts['ambiguous'],n+counts['ambiguous'])] if n+counts['ambiguous'] else None,
        stopped_recovery_known=len(known),stopped_recovery_pct=pct(sum(known),len(known)),later_target_known=len(later),later_target_pct=pct(sum(later),len(later)),forward_mean_pct=mean([r['forward_pct'] for _,r in rows if r['forward_pct'] is not None]),
        comparison_ready=n>=30 and ds>=5,excursions=excursion_summary([e for _,_,e in done]),
        post_target=post_target_summary([e for _,_,e in done]),
        unfilled_diagnostics=unfilled_summary([e for _,_,e in events]))

def regime_key(review,basis):
    evidence=(review.get("market_regimes") or {}).get(basis)
    if not isinstance(evidence,dict) or evidence.get("status")!="verified":
        return "unknown"
    if evidence.get("basis")!=basis or evidence.get("maximum")!=REGIME_BASES[basis] or evidence.get("regime")!=market_regime(evidence.get("score"),REGIME_BASES[basis]):
        raise ValueError("inconsistent frozen market regime")
    if not isinstance(evidence.get("base_date"),str) or not evidence["base_date"]<review["strategy_day"]:
        raise ValueError("market regime not pre-entry")
    if not aware(evidence["base_date"]+"T15:30:00+09:00")<=aware(evidence["source_ranking_generated_at"])<aware(review["strategy_day"]+"T09:00:00+09:00"):
        raise ValueError("market regime timestamp not pre-entry")
    return evidence["regime"]

def compact_regime_pair(pair,horizon,target,scope,regime):
    """Paired descriptive metrics; stricter primary comparison readiness.
    Keep costs, stops and fills on both arms and never promote an entry."""
    n=pair["paired"]; days=pair["paired_sessions"]; p=ADJUSTMENT_POLICY
    keys=("fills","fill_pct","win_pct","stop_pct","opportunity_after_hypothetical_010pct_cost")
    a={k:pair["baseline"][k] for k in keys}; b={k:pair["alternative"][k] for k in keys}
    delta=round(b[keys[-1]]-a[keys[-1]],4) if n else None
    ready=(n>=p["minimum_paired"] and days>=p["minimum_sessions"] and
           min(a["fills"],b["fills"])>=p["minimum_fills_each"])
    primary=horizon==p["primary_horizon"] and target=="target1" and scope=="both_price_gate_pass"
    if regime=="unknown":status="unknown_regime"
    elif not primary:status="descriptive_only"
    elif not ready:status="insufficient_evidence"
    else:
        good=(delta>=p["minimum_net_delta_pct"] and b["stop_pct"]<=a["stop_pct"]+p["max_stop_rate_increase_pp"]
              and b["fill_pct"]>=a["fill_pct"]-p["max_fill_rate_decrease_pp"])
        status="candidate_for_forward_validation" if good else "retain_baseline"
    return {**{k:pair[k] for k in ("candidate_pairs","paired","paired_sessions","missing_pairs","ambiguous_pairs")},
            "baseline":a,"alternative":b,"net_opportunity_delta_pct":delta,"comparison_ready":ready,
            "review_status":status,"official_publication_allowed":False,"auto_apply":False}

def regime_groups(rows,regimes,horizon):
    """Sparse stratified report; complete coverage counts including unknown.
    All data are from the pre-open frozen plan, not the evaluated bars."""
    recent_days=set(sorted({d for d,_ in rows})[-ADJUSTMENT_POLICY["lookback_signal_sessions"]:])
    out={}
    for basis in REGIME_BASES:
        bins={r:[] for r in REGIMES}
        for d,row in rows:bins[regimes.get(d,{}).get(basis,"unknown")].append((d,row))
        items=[]
        for regime,cohort in bins.items():
            if not cohort:continue
            recent=[(d,r) for d,r in cohort if d in recent_days]
            pairs=[]; best=None; comparable=False
            for scope in ("all_research_pairs","both_price_gate_pass","both_gates_original_eligible"):
                pair_rows=[(d,r) for d,r in recent if r["original_decision"]=="eligible"] if scope=="both_gates_original_eligible" else recent
                for name in DEPTHS:
                    for target in TARGETS:
                        x=limit_pair(pair_rows,target,name,scope!="all_research_pairs")
                        if not x["candidate_pairs"]:continue
                        item=dict(scope=scope,depth=name,target=target,
                                  **compact_regime_pair(x,horizon,target,scope,regime))
                        pairs.append(item)
                        if item["review_status"] in ("candidate_for_forward_validation","retain_baseline"):
                            comparable=True
                        if item["review_status"]=="candidate_for_forward_validation" and (best is None or item["net_opportunity_delta_pct"]>best["net_opportunity_delta_pct"]):
                            best=item
            status=("unknown_regime" if regime=="unknown" else "descriptive_only" if horizon!=ADJUSTMENT_POLICY["primary_horizon"] else
                    "candidate_for_forward_validation" if best else "retain_baseline" if comparable else "insufficient_evidence")
            items.append(dict(regime=regime,candidates=len(cohort),priced=sum(bool(r["price"]) for _,r in cohort),
                original_buy_eligible=sum(r["original_decision"]=="eligible" for _,r in cohort),
                original_no_buy=sum(r["original_decision"]!="eligible" for _,r in cohort),
                signal_sessions=len({d for d,_ in cohort}),recent_candidates=len(recent),pairs=pairs,
                best_depth_for_forward_validation=best["depth"] if best else None,review_status=status,
                official_publication_allowed=False,auto_apply=False))
        out[basis]=dict(total_candidates=len(rows),known_candidates=len(rows)-len(bins["unknown"]),
                        unknown_candidates=len(bins["unknown"]),strata=items)
    return dict(model="preopen_market_regime_limit_v1",basis=out,official_publication_allowed=False,auto_apply=False)

def grouped(reviews,as_of):
    report=[]; seen=set()
    for doc in reviews:
        if doc['model']!=MODEL or doc['official_publication_allowed'] is not False or doc['end_date']>as_of: raise ValueError('invalid review or future data')
        key=(doc['strategy_day'],doc['horizon'])
        if key in seen: raise ValueError('duplicate review')
        seen.add(key)
    for h in HORIZONS:
        regimes={d["strategy_day"]:{b:regime_key(d,b) for b in REGIME_BASES} for d in reviews if d["horizon"]==h}
        cohort=[(d['strategy_day'],r) for d in reviews if d['horizon']==h for r in d['rows']]
        for scope,st in [('selected_stock',None)]+[('independent_strategy',x) for x in STRATEGIES]:
            rows=[(d,r) for d,r in cohort if (r['selected'] if st is None else r['strategy']==st)]
            priced=[(d,r) for d,r in rows if r['price']]
            if any(r.get('original_decision') not in ('eligible','watch','skip') for _,r in rows):raise ValueError('unknown frozen decision')
            buckets={'all':rows,**{'original_'+decision:[(d,r) for d,r in rows if r['original_decision']==decision]
                                  for decision in ('eligible','watch','skip')}}
            buckets['data_blocked_reference']=[(d,r) for d,r in rows if r['original_decision']=='skip' and r.get('research_reference') is True]
            for label in ATR_BANDS: buckets['atr:'+label]=[(d,r) for d,r in priced if ratio_band(r['price']['atr_ratio'],(.5,.75,1,1.5000000001),ATR_BANDS)==label]
            for label in RR_BANDS: buckets['rr:'+label]=[(d,r) for d,r in priced if ratio_band(r['price']['rr1'],(1,1.5,2),RR_BANDS)==label]
            for k,v in VARIANTS.items():
                passed=[(d,r) for d,r in priced if gate_pass(r['price'],v)]
                buckets['price_gate:'+k]=passed
                # This is still not a buy: chart and both directions merely filter the diagnostic.
                buckets['confirmed_price_gate:'+k]=[(d,r) for d,r in passed if r['chart_confirmed']
                    and r['stock_direction'] in ('up','flat','down') and r['sector_direction'] in ('up','flat','down')
                    and not r['stock_direction']==r['sector_direction']=='down']
            last_days=set(sorted({d["strategy_day"] for d in reviews if d["horizon"]==h})[-ADJUSTMENT_POLICY["lookback_signal_sessions"]:])
            recent=[(d,r) for d,r in rows if d in last_days]
            shadows={name:{policy:{t:shadow_comparison(recent,name,t,policy) for t in TARGETS}
                           for policy in ("price_gate","entry_decision")} for name in SHADOW_MODELS}
            report.append(dict(horizon=h,scope=scope,strategy=st,limit_depth=limit_aggregate(rows,TARGETS),
                               entry_adjustment=shadows,market_regime_research=regime_groups(rows,regimes,h),cohorts={k:{t:stats(v,t) for t in TARGETS} for k,v in buckets.items()}))
    return dict(model=MODEL,as_of=as_of,official_publication_allowed=False,evaluation_status='paper_trial',review_count=len(reviews),variants=VARIANTS,groups=report,policy='price-gate-only counterfactual; never a promoted entry; fixed frozen prices; gross before costs; no weight updates',minimum_resolved=30,minimum_sessions=5,entry_adjustment_policy=ADJUSTMENT_POLICY)

def read(path): return json.loads(path.read_text(encoding='utf8'))
def write(path,payload):
    path.parent.mkdir(parents=True,exist_ok=True); tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(payload,ensure_ascii=False,allow_nan=False),encoding='utf8');tmp.replace(path)

def run(root,snapshot,inputs,day,now,mode):
    root=Path(root); sessions=inputs['sessions'];calendar(sessions)
    if snapshot['base_date']!=day or inputs.get('base_date',day)!=day: raise ValueError('wrong run base date')
    ix=sessions.index(day); next_day=sessions[ix+1]
    path=root/'plans'/(next_day+'.json'); current=now.isoformat()
    if aware(current)<aware(next_day+'T09:00:00+09:00') and (not path.exists() or mode=='morning' and read(path)['mode']=='evening'):
        snap=freeze(snapshot,next_day,current,sessions,mode,{'kind':'private_workflow','id':snapshot['source_ref']+':'+snapshot['generated_at']})
        write(path,snap)
    docs=[]
    for p in sorted((root/'plans').glob('*.json')):
        if p.stem not in sessions or p.stem>day: continue
        s=read(p)
        if s['strategy_day']!=p.stem: raise ValueError('plan filename mismatch')
        for h in HORIZONS:
            d=review(s,inputs['bars'],sessions,h,day)
            if d is None: continue
            f=root/'reviews'/f'{p.stem}-{h}.json'
            if f.exists(): d=merge_review(read(f),d)
            write(f,d);docs.append(d)
    out=grouped(docs,day);out['generated_at']=current;out['plan_count']=len(list((root/'plans').glob('*.json')))
    write(root/'performance_latest.json',out)
    return out

if __name__=='__main__':
    import os
    day=os.environ['BASE_DATE']; mode=os.environ['PLAN_MODE']; inputs=read(Path('.phase_inputs.json'))
    if inputs['base_date']!=day: raise ValueError('stale gate inputs')
    s=read(Path('output/evaluation/optimizer_v6_latest.json'))
    if s['base_date']!=day or s['source_ref']!=os.environ['SOURCE_REF']: raise ValueError('stale or wrong gate source')
    out=run('research/order_gate',s,inputs,day,datetime.now(JST),mode)
    print('Gate research:',out['plan_count'],'plans,',out['review_count'],'completed-horizon reviews; paper only')
