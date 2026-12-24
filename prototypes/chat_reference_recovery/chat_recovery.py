"""Temporary on-demand recovery using observed public facts supplied by ChatGPT.

This is a reference-only calculation, NOT a data acquisition service or an
official publisher. No external requests, provider files, writes or credentials.
The caller checks source identity, session date, price adjustment, final close
and use rights. Never send these source bars/balances to the public repository.
"""
from datetime import date
from math import isfinite
from statistics import mean

NAMES = ("食品","エネルギー資源","建設・資材","素材・化学","医薬品","自動車・輸送機",
         "鉄鋼・非鉄","機械","電機・精密","情報通信・サービスその他","電力・ガス","運輸・物流",
         "商社・卸売","小売","銀行","金融（除く銀行）","不動産","半導体")
SECTORS = dict(zip([str(x) for x in range(1617,1634)]+["2644"], NAMES))
WEIGHTS = {"chart":30,"sector":25,"market":10,"credit":5,"order_fit":30}

def number(x):
    return type(x) in (int,float) and isfinite(x)

def sessions_for(base_date):
    """Production CLI/caller should use this official-calendar-derived list."""
    import exchange_calendars as xcals
    from datetime import timedelta
    day=date.fromisoformat(base_date)
    cal=xcals.get_calendar("XTKS")
    seq=[x.date().isoformat() for x in cal.sessions_in_range(day-timedelta(days=70),day)]
    if len(seq)<26 or seq[-1]!=base_date:
        raise ValueError("base date is not a completed XTKS session")
    return seq[-26:]

def validate_sessions(sessions, base_date):
    if (len(sessions)!=26 or list(sessions)!=sorted(set(sessions)) or sessions[-1]!=base_date
        or any(date.fromisoformat(x).isoformat()!=x for x in sessions)):
        raise ValueError("26 consecutive verified exchange sessions required")

def _bar(b):
    o,h,l,c,v=(b[k] for k in ("open","high","low","close","volume"))
    if not (all(number(x) for x in (o,h,l,c,v)) and 0<l<=min(o,c)<=max(o,c)<=h and v>=0 and int(v)==v):
        raise ValueError("invalid OHLCV/share volume")
    return o,h,l,c,v

def sector_reference(bundle, base_date, sessions, rank_sectors, score_sector):
    """Use the *existing* relative-rank and 25-point scorers, not new weights.

    sessions must come from sessions_for(); callbacks are the actual source
    functions build_sector_relative_ranks and score_sector_25. Dependency
    injection permits isolated regression tests without importing the screener.
    A 52-week high is optional under the existing scoring rules.
    """
    validate_sessions(sessions,base_date)
    if bundle.get("base_date")!=base_date or bundle.get("mode")!="chat_reference":
        raise ValueError("stale or wrong scope")
    supplied=bundle["sectors"]
    if len(supplied)!=18 or {r.get("code") for r in supplied}!=set(SECTORS):
        raise ValueError("all 18 exact ETFs needed")
    rows=[]
    for r in supplied:
        code=r["code"]
        if (r.get("base_date")!=base_date or not isinstance(r.get("source"),str)
            or not r["source"].strip() or r.get("final_session_observed") is not True
            or r.get("same_price_share_basis") is not True):
            raise ValueError("source/date/price basis not verified")
        bars=r["bars"]
        if [b["date"] for b in bars]!=list(sessions):
            raise ValueError("missing/duplicate/future/nonconsecutive daily bar")
        x=[_bar(b) for b in bars]
        close=[b[3] for b in x]; high=[b[1] for b in x]; volume=[b[4] for b in x]
        ma=mean(close[-25:]); prior=mean(close[-26:-1])
        if mean(volume[-20:])<=0: raise ValueError("zero reference volume")
        rate=lambda n:(close[-1]/close[-n-1]-1)*100
        high52=r.get("high52")
        if high52 is not None and (not number(high52) or high52<max(high)
                                   or r.get("high52_same_basis") is not True):
            raise ValueError("unverified 52-week high")
        row=dict(sector=SECTORS[code],symbol=code+".T",base_date=base_date,
                 close=close[-1],ma25=ma,ma25_previous=prior,
                 ma25_direction="up" if ma>prior else "down" if ma<prior else "flat",
                 ma25_gap_pct=(close[-1]/ma-1)*100,
                 return_1d_pct=rate(1),return_5d_pct=rate(5),return_20d_pct=rate(20),
                 volume_ratio_20d=volume[-1]/mean(volume[-20:]),
                 high20_gap_pct=(close[-1]/max(high[-20:])-1)*100,
                 high52_gap_pct=(close[-1]/high52-1)*100 if high52 else None)
        rows.append(row)
    ranks=rank_sectors(rows)
    if set(ranks)!=set(NAMES) or sorted(r["rank"] for r in ranks.values())!=list(range(1,19)):
        raise ValueError("relative ranks incomplete")
    result=[]
    for row in rows:
        rank=ranks[row["sector"]]["rank"]
        ev=score_sector(row,relative_rank=rank,sector_count=18)
        score=ev.get("sector_score")
        if ev.get("evaluation_status")!="ok" or not number(score) or not 0<=score<=25:
            raise ValueError("sector scoring rejected")
        result.append(dict(sector=row["sector"],symbol=row["symbol"],base_date=base_date,
                           ma25_direction=row["ma25_direction"],sector_score=score,
                           relative_rank=rank,breakdown=ev["sector_score_breakdown"],
                           ma25_gap_pct=row["ma25_gap_pct"],return_1d_pct=row["return_1d_pct"],
                           return_5d_pct=row["return_5d_pct"],return_20d_pct=row["return_20d_pct"],
                           official_publication_allowed=False))
    return dict(base_date=base_date,mode="chat_reference",coverage=18,
                official_publication_allowed=False,results=sorted(result,key=lambda r:r["relative_rank"]))

def credit_reference(rows, base_date, sessions):
    """Same v6 credit point thresholds; only reference, not authorized input.

    No claims about actual publication timestamps or provider reuse rights.
    The daily source must have two adjacent observed periods in share units.
    """
    validate_sessions(sessions,base_date)
    out={}
    for r in rows:
        c=r["code"]; i=sessions.index(r["current_date"]); j=sessions.index(r["previous_date"])
        if (not isinstance(c,str) or len(c)!=4 or not c.isalnum() or c in out
            or r.get("frequency")!="daily" or r.get("unit")!="shares"
            or r.get("same_balance_definition") is not True or len(sessions)-1-i>2 or i-j!=1):
            raise ValueError("invalid daily credit scope or stale date")
        b,s,pb,ps=(r[k] for k in ("buy_current","sell_current","buy_previous","sell_previous"))
        if not all(number(x) and 0<=x and int(x)==x for x in (b,s,pb,ps)):
            raise ValueError("invalid share balances")
        ratio=b/s if s else None
        level=(2 if ratio<=1 else 1 if ratio<=3 else 0) if ratio is not None else (2 if b==0 else 0)
        buychange=(b-pb)/pb if pb else None
        buypts=(2 if buychange<=-.1 else 1 if buychange<.1 else 0) if buychange is not None else (1 if b==0 else 0)
        rapid=s>0 if ps==0 else (s-ps)/ps>=.2
        out[c]=dict(score=level+buypts+(0 if rapid else 1),status="reference_only",base_date=base_date,
                    current_date=r["current_date"],previous_date=r["previous_date"])
    return out

def replay_reference(snapshot, sectors, credit, market_points, base_date, expected_source_ref):
    """Only calculate a reference score; never make an actual order or rank.
    Preserve the frozen primary strategy and price plan, and all existing caps.
    """
    if (snapshot.get("base_date")!=base_date or snapshot.get("source_ref")!=expected_source_ref
        or snapshot.get("model")!="strategy_volume_credit_v6" or snapshot.get("weights")!=WEIGHTS
        or snapshot.get("official_publication_allowed") is not False
        or snapshot.get("evaluation_status")!="paper_trial" or sectors.get("base_date")!=base_date
        or sectors.get("official_publication_allowed") is not False or sectors.get("coverage")!=18
        or not number(market_points) or not 0<=market_points<=10):
        raise ValueError("invalid frozen source or reference")
    lookup={r["sector"]:r for r in sectors["results"]}
    if set(lookup)!=set(NAMES) or len(sectors["results"])!=18: raise ValueError("incomplete sectors")
    source_rows=snapshot["results"]
    if len({r["code"] for r in source_rows})!=len(source_rows):
        raise ValueError("duplicate frozen codes")
    results=[]
    for row in source_rows:
        e=row["evaluation"]; t=row["trend_summary"]; code=row["code"]; s=lookup[t["sector_name"]]
        c=credit.get(code)
        if (t["base_date"]!=base_date or t["stock_ma25_direction"] not in ("up","down","flat")
            or s["ma25_direction"] not in ("up","down","flat") or not c
            or c["status"]!="reference_only" or e.get("weights")!=WEIGHTS
            or e.get("official_publication_allowed") is not False or e["screen_contract"].get("matched") is not True
            or e["components"].get("sector") is not None or e["components"].get("credit") is not None
            or e["components"].get("market") is not None):
            raise ValueError("missing or conflicting frozen component")
        p=dict(e["components"],sector=s["sector_score"],credit=c["score"],market=market_points)
        if set(p)!=set(WEIGHTS) or not all(number(v) and 0<=v<=WEIGHTS[k] for k,v in p.items()):
            raise ValueError("bad point values")
        cap=e["score_cap"]
        if not number(cap) or not 0<=cap<=100: raise ValueError("missing frozen cap")
        if row["plan"]["order"]!="paper" or not e["chart_breakdown"]["entry_confirmed"]:
            cap=min(cap,69.9)
        if t["stock_ma25_direction"]==s["ma25_direction"]=="down": cap=min(cap,69.9)
        raw=round(sum(p.values()),1)
        results.append(dict(code=code,components=p,reference_raw=raw,reference_score=min(raw,cap),
          stock_ma25_direction=t["stock_ma25_direction"],sector_ma25_direction=s["ma25_direction"],
          frozen_order=row["plan"]["order"],entry_decision="skip" if row["plan"]["order"]!="paper" or not e["chart_breakdown"]["entry_confirmed"] else "reference_only",
          rank=None,official_publication_allowed=False))
    return dict(base_date=base_date,mode="chat_reference",official_publication_allowed=False,
                results=sorted(results,key=lambda r:r["reference_score"],reverse=True))
