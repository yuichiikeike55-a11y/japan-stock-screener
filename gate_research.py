"""Private prospective gate research. No broker access, no production scoring.
Only plans observed before the session open; never reconstruct from later bars.
"""
import json, math, re, statistics, hashlib
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from limit_depth_research import variants as limit_variants, aggregate as limit_aggregate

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
            if ev.get('entry_decision')=='eligible' and (p['order']!='paper' or ev.get('rank') not in ('S','A','B') or (ev.get('chart_breakdown') or {}).get('entry_confirmed') is not True):
                raise ValueError('invalid eligible decision')
            if selected and (p!=row['plan'] or ev!=row['evaluation']): raise ValueError('selected row mismatch')
            parts=ev['components']; missing=[k for k,v in parts.items() if v is None]
            if set(parts)!=set(weights) or any(v is not None and (not number(v) or not 0<=v<=weights[k]) for k,v in parts.items()) or set(missing)!=set(ev['missing_components']): raise ValueError('invalid components')
            result.append(dict(code=code,strategy=st,selected=selected,base_close=close,price=prices,
                original_order=p['order'],original_decision=ev['entry_decision'],reason=p.get('reason'),
                chart_confirmed=(ev.get('chart_breakdown') or {}).get('entry_confirmed') is True,
                stock_direction=tr.get('stock_ma25_direction'),sector_direction=tr.get('sector_ma25_direction'),
                missing_components=missing,score=ev.get('score'),rank=ev.get('rank'),
                cap_reasons=ev.get('cap_reasons',[]),components=parts,limit_variants=limit_variants(prices,close)))
        if row['strategy'] not in seen: raise ValueError('missing selected strategy')
    return dict(model=MODEL,source_model=SOURCE,official_publication_allowed=False,mode=mode,
        base_date=base,strategy_day=day,generated_at=s['generated_at'],recorded_at=recorded,
        source_ref=s['source_ref'],source_provenance=provenance,source_digest=digest(s),limit_depth_model='prospective_limit_depth_v1',rows=result,excluded_unmatched=excluded)

def good_bar(v):
    return isinstance(v,(list,tuple)) and len(v)==5 and all(number(x) for x in v) and v[4]>0 and 0<v[2]<=min(v[0],v[3])<=max(v[0],v[3])<=v[1]

def replay(p,series,target):
    if not series or not good_bar(series[0]): return {'state':'missing'}
    b,s,t=p['buy'],p['stop'],p[target]; o,h,l,c,_=series[0]
    # Existing paper policy: cancel if open through stop; not a fill guarantee.
    if o<=s: return {'state':'gap_below_stop'}
    if l>b: return {'state':'unfilled'}
    entry=min(o,b)
    def done(state,px,i):
        return dict(state=state,entry=entry,exit=px,day=i,return_pct=round(100*(px/entry-1),4),r_multiple=round((px-entry)/(b-s),4))
    for i,v in enumerate(series,1):
        if not good_bar(v): return dict(state='missing',entry=entry)
        o,h,l,c,_=v
        if i>1 and (o<=s or o>=t): return done('stop' if o<=s else 'target',o,i)
        if h>=t and (l<=s or (i==1 and o>b and c<t)): return dict(state='ambiguous',entry=entry,day=i)
        if l<=s: return done('stop',s,i)
        if h>=t: return done('target',t,i)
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
    return dict(model=MODEL,strategy_day=day,end_date=dates[-1],horizon=horizon,official_publication_allowed=False,plan_digest=digest(frozen),rows=rows)

def merge_review(old,new):
    if old['plan_digest']!=new['plan_digest'] or old['horizon']!=new['horizon'] or old['end_date']!=new['end_date']: raise ValueError('frozen cohort changed')
    a={(x['code'],x['strategy']):x for x in old['rows']}
    if len(a)!=len(old['rows']) or set(a)!={(x['code'],x['strategy']) for x in new['rows']}: raise ValueError('review identity changed')
    for x in new['rows']:
        prev=a[(x['code'],x['strategy'])]
        for t,e in prev['outcomes'].items():
            if e['state']!='missing': x['outcomes'][t]=e
        for name,events in prev.get('limit_outcomes',{}).items():
            for t,e in events.items():
                if e['state']!='missing': x['limit_outcomes'].setdefault(name,{})[t]=e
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
        comparison_ready=n>=30 and ds>=5)

def grouped(reviews,as_of):
    report=[]; seen=set()
    for doc in reviews:
        if doc['model']!=MODEL or doc['official_publication_allowed'] is not False or doc['end_date']>as_of: raise ValueError('invalid review or future data')
        key=(doc['strategy_day'],doc['horizon'])
        if key in seen: raise ValueError('duplicate review')
        seen.add(key)
    for h in HORIZONS:
        cohort=[(d['strategy_day'],r) for d in reviews if d['horizon']==h for r in d['rows']]
        for scope,st in [('selected_stock',None)]+[('independent_strategy',x) for x in STRATEGIES]:
            rows=[(d,r) for d,r in cohort if (r['selected'] if st is None else r['strategy']==st)]
            priced=[(d,r) for d,r in rows if r['price']]
            buckets={'all':rows,'original_eligible':[(d,r) for d,r in rows if r['original_decision']=='eligible'], 'original_skip':[(d,r) for d,r in rows if r['original_decision']=='skip']}
            for label in ATR_BANDS: buckets['atr:'+label]=[(d,r) for d,r in priced if ratio_band(r['price']['atr_ratio'],(.5,.75,1,1.5000000001),ATR_BANDS)==label]
            for label in RR_BANDS: buckets['rr:'+label]=[(d,r) for d,r in priced if ratio_band(r['price']['rr1'],(1,1.5,2),RR_BANDS)==label]
            for k,v in VARIANTS.items():
                passed=[(d,r) for d,r in priced if gate_pass(r['price'],v)]
                buckets['price_gate:'+k]=passed
                # This is still not a buy: chart and both directions merely filter the diagnostic.
                buckets['confirmed_price_gate:'+k]=[(d,r) for d,r in passed if r['chart_confirmed']
                    and r['stock_direction'] in ('up','flat','down') and r['sector_direction'] in ('up','flat','down')
                    and not r['stock_direction']==r['sector_direction']=='down']
            report.append(dict(horizon=h,scope=scope,strategy=st,limit_depth=limit_aggregate(rows,TARGETS),cohorts={k:{t:stats(v,t) for t in TARGETS} for k,v in buckets.items()}))
    return dict(model=MODEL,as_of=as_of,official_publication_allowed=False,evaluation_status='paper_trial',review_count=len(reviews),variants=VARIANTS,groups=report,policy='price-gate-only counterfactual; never a promoted entry; fixed frozen prices; gross before costs; no weight updates',minimum_resolved=30,minimum_sessions=5)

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
    return collect_reviews(root,inputs,day,now,review_only=False)

def capture_review_inputs(prices,day,path=".gate_inputs.json",root="research/order_gate"):
    """Use only the stock data already downloaded by this job; no second feed."""
    import pandas as pd
    import exchange_calendars as xcals
    sessions=[str(v.date()) for v in xcals.get_calendar("XTKS").sessions_in_range(
        pd.Timestamp(day)-pd.Timedelta(days=100),pd.Timestamp(day)+pd.Timedelta(days=25))]
    calendar(sessions)
    if day not in sessions: raise ValueError("not a trading day")
    pending=set()
    for f in Path(root).joinpath("plans").glob("*.json"):
        if not sessions[0]<=f.stem<=day: continue
        snap=read(f)
        if snap.get("model")==MODEL and snap.get("official_publication_allowed") is False and snap.get("strategy_day")==f.stem:
            pending.update(r["code"] for r in snap["rows"])
    bars={}
    for ticker,frame in prices.items():
        code=ticker.removesuffix(".T")
        if code not in pending or frame is None or frame.empty: continue
        if not {"Open","High","Low","Close","Volume"}<=set(frame.columns): continue
        data={}
        for stamp,row in frame.sort_index().loc[:day].tail(65).iterrows():
            key=str(stamp.date())
            if key not in sessions or key>day: continue
            if key in data:
                data[key]=None
                continue
            try:
                vals=[float(row[k]) for k in ("Open","High","Low","Close","Volume")]
                data[key]=vals if good_bar(vals) else None
            except (ValueError,TypeError,KeyError): data[key]=None
        bars[code]=data
    write(Path(path),dict(base_date=day,sessions=sessions,bars=bars,source="same_job_stock_download_review_only"))

def collect_reviews(root,inputs,day,now,review_only=True):
    root=Path(root); sessions=calendar(inputs["sessions"])
    if inputs.get("base_date",day)!=day or day not in sessions or aware(now.isoformat())<aware(day+"T15:30:00+09:00"):
        raise ValueError("not a closed verified trading day")
    docs=[]
    for p in sorted((root/"plans").glob("*.json")):
        if p.stem>day: continue
        s=read(p)
        if s["strategy_day"]!=p.stem or s.get("model")!=MODEL or s.get("official_publication_allowed") is not False: raise ValueError("plan filename or schema mismatch")
        # Keep already-validated older observations when provider lookback rolls forward.
        # Never reconstruct them from new data, and never overwrite a known result.
        if p.stem not in sessions or s["base_date"] not in sessions:
            if p.stem>=sessions[0] and s["base_date"]>=sessions[0]:
                raise ValueError("frozen plan not in verified calendar")
            for h in HORIZONS:
                f=root/"reviews"/f"{p.stem}-{h}.json"
                if not f.exists(): continue
                d=read(f)
                if d.get("plan_digest")!=digest(s) or d.get("strategy_day")!=p.stem or d.get("horizon")!=h or not p.stem<=d.get("end_date","")<=day:
                    raise ValueError("archived review identity mismatch")
                docs.append(d)
            continue
        for h in HORIZONS:
            d=review(s,inputs["bars"],sessions,h,day)
            if d is None: continue
            f=root/"reviews"/f"{p.stem}-{h}.json"
            if f.exists(): d=merge_review(read(f),d)
            write(f,d);docs.append(d)
    out=grouped(docs,day);out["generated_at"]=now.isoformat();out["plan_count"]=len(list((root/"plans").glob("*.json")))
    out["research_run_mode"]="review_only" if review_only else "freeze_and_review"
    write(root/"performance_latest.json",out)
    return out

if __name__=='__main__':
    import os,sys
    day=os.environ['BASE_DATE']
    if sys.argv[1:]==['--review-only']:
        inputs=read(Path('.gate_inputs.json'))
        if inputs.get('base_date')!=day or inputs.get('source')!='same_job_stock_download_review_only': raise ValueError('stale or wrong review-only inputs')
        out=collect_reviews('research/order_gate',inputs,day,datetime.now(JST),review_only=True)
        print('Research-only:',out['plan_count'],'plans,',out['review_count'],'completed-horizon reviews; no new candidate or publication')
        sys.exit(0)
    mode=os.environ['PLAN_MODE']; inputs=read(Path('.phase_inputs.json'))
    if inputs['base_date']!=day: raise ValueError('stale gate inputs')
    s=read(Path('output/evaluation/optimizer_v6_latest.json'))
    if s['base_date']!=day or s['source_ref']!=os.environ['SOURCE_REF']: raise ValueError('stale or wrong gate source')
    out=run('research/order_gate',s,inputs,day,datetime.now(JST),mode)
    print('Gate research:',out['plan_count'],'plans,',out['review_count'],'completed-horizon reviews; paper only')
