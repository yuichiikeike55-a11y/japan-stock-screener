"""Private internal-market evidence contract. No fetch or scoring changes."""
from datetime import datetime
from decimal import Decimal,ROUND_CEILING,ROUND_FLOOR
import math

SCHEMA="internal_market_evidence_v1"
THRESHOLDS={
    "above_ma25":("above_ma25_ratio","above_ma25",((70,4),(65,3),(50,2),(40,1))),
    "ma25_up":("ma25_up_ratio","ma25_direction",((65,3),(50,2),(40,1))),
    "advancing":("advancing_ratio","advancing",((60,2),(50,1))),
}


def aware(s):
    t=datetime.fromisoformat(s)
    if t.tzinfo is None or t.utcoffset() is None:
        raise ValueError("timezone required")
    return t


def num(x):
    return type(x) in (int,float) and math.isfinite(x)


def points(k,n,denominator):
    # Exact integer comparison at existing screening thresholds.
    return next((p for floor,p in THRESHOLDS[k][2] if 100*n>=floor*denominator),0)


def verify_internal(metrics,breakdown,claimed,base_date):
    if not isinstance(metrics,dict) or metrics.get("base_date")!=base_date:
        raise ValueError("internal market base date mismatch")
    total=metrics.get("sample_count")
    if type(total) is not int or total<=0:
        raise ValueError("invalid internal sample count")
    counts=metrics["valid_counts"];coverage=metrics["coverage"]
    if set(counts)!=set(coverage) or set(counts)!={x[1] for x in THRESHOLDS.values()}:
        raise ValueError("internal metrics coverage keys")
    expected={}
    for k,(field,c,_) in THRESHOLDS.items():
        n=counts[c];cv=coverage[c];ratio=metrics[field]
        if (type(n) is not int or not 0<n<=total or 100*n<95*total
            or not num(cv) or not math.isclose(cv,round(n/total,4),abs_tol=1e-9)
            or not num(ratio) or not 0<=ratio<=100):
            raise ValueError("invalid or insufficient internal market coverage")
        # Source ratios are rounded to two decimals. Recover possible integer
        # numerators conservatively; do not guess points at ambiguous thresholds.
        r=Decimal(str(ratio))
        lo=max(0,int(((r-Decimal(".005"))*n/100).to_integral_value(rounding=ROUND_CEILING)))
        hi=min(n,int(((r+Decimal(".005"))*n/100).to_integral_value(rounding=ROUND_FLOOR)))
        if lo>hi or points(k,lo,n)!=points(k,hi,n):
            raise ValueError("rounded ratio cannot verify score")
        expected[k]=points(k,lo,n)
    internal=sum(expected.values())
    if (type(claimed) is not int or claimed!=internal or not isinstance(breakdown,dict)
        or any(type(breakdown.get(k)) is not int or breakdown[k]!=v for k,v in expected.items())
        or type(breakdown.get("internal")) is not int or breakdown["internal"]!=internal):
        raise ValueError("internal market scoring mismatch")
    return internal,expected


def evidence_from_ranking(ranking,base_date,generated_at):
    """Bind one identical same-run internal observation to the v6 output.
    Missing evidence is diagnostic, not a change to screening or ranks."""
    unavailable=lambda reason:dict(schema=SCHEMA,status="unavailable",base_date=base_date,reason=reason)
    try:
        if (ranking["base_date"]!=base_date or ranking["publication_status"] not in ("official","provisional")
            or not aware(base_date+"T15:30:00+09:00")<=aware(ranking["generated_at"])<=aware(generated_at)):
            return unavailable("wrong_ranking_date_or_time")
        rows=ranking["results"]
        if not rows or len(rows)!=ranking["unique_stock_count"] or len({r["code"] for r in rows})!=len(rows):
            return unavailable("missing_or_duplicate_market_source_rows")
        values=[]
        for row in rows:
            if row["base_date"]!=base_date or row["metrics"]["base_date"]!=base_date:
                return unavailable("wrong_market_source_row_date")
            e=row["market_evaluation"];m=e["market_internal"];b=e["market_score_breakdown"];s=e["market_internal_score"]
            score,parts=verify_internal(m,b,s,base_date)
            # Keep only the internal metrics/points, never provider data.
            clean={k:m[k] for k in ("above_ma25_ratio","ma25_up_ratio","advancing_ratio","sample_count","valid_counts","coverage","base_date")}
            values.append((score,parts,clean))
        if any(v!=values[0] for v in values):
            return unavailable("inconsistent_market_evidence_across_rows")
        score,parts,metrics=values[0]
        return dict(schema=SCHEMA,status="verified_internal",base_date=base_date,
            source_ranking_generated_at=ranking["generated_at"],source_ranking_status=ranking["publication_status"],
            internal_score_9=score,breakdown=dict(parts,internal=score),metrics=metrics)
    except (KeyError,TypeError,ValueError,ArithmeticError,OverflowError):
        return unavailable("invalid_or_missing_internal_evidence")


def validate_evidence(evidence,base_date,snapshot_generated_at,source_ranking_status):
    if (not isinstance(evidence,dict) or evidence.get("schema")!=SCHEMA or evidence.get("status")!="verified_internal"
        or evidence.get("base_date")!=base_date or evidence.get("source_ranking_status")!=source_ranking_status
        or source_ranking_status not in ("official","provisional")
        or not aware(base_date+"T15:30:00+09:00")<=aware(evidence["source_ranking_generated_at"])<=aware(snapshot_generated_at)):
        raise ValueError("unverified internal market evidence")
    return verify_internal(evidence["metrics"],evidence["breakdown"],evidence["internal_score_9"],base_date)
