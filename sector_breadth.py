"""Equal-weight Prime stock statistics, independent of official ETF scoring."""
from datetime import datetime, timezone
import math
import json

from sector_indices import SECTOR_NAMES, atomic_json


def _summarize(rows, total):
    n = len(rows)
    result = {"universe_count": total, "valid_count": n,
              "coverage_pct": round(100*n/total, 2) if total else None}
    if n < 3 or n < 0.8 * total:
        return dict(result, status="insufficient_coverage")
    def pct(predicate):
        return round(100 * sum(bool(predicate(r)) for r in rows) / n, 2)
    result.update(
        status="reference",
        equal_weight_return_1d_pct=round(100 * sum(r.close / r.previous_close - 1 for r in rows) / n, 4),
        advancing_pct=pct(lambda r: r.close > r.previous_close),
        above_ma25_pct=pct(lambda r: r.close > r.ma25),
        ma25_rising_pct=pct(lambda r: r.ma25 > r.ma25_previous),
        volume_increasing_pct=pct(lambda r: r.volume > r.previous_volume),
    )
    return result


def publish_breadth(universe, metrics, day, normalize, output):
    if metrics.empty or not metrics.base_date.eq(day).all():
        raise ValueError("metrics date mismatch")
    if any(frame.code.duplicated().any() for frame in (universe, metrics)):
        raise ValueError("duplicate code")
    members = {str(r.code): normalize(r.sector17) for r in universe.itertuples()}
    groups = {name: [] for name in SECTOR_NAMES}
    for r in metrics.itertuples():
        name = members.get(str(r.code))
        if name not in groups or name != normalize(r.sector17):
            continue
        values = (r.close, r.previous_close, r.ma25, r.ma25_previous, r.volume, r.previous_volume)
        if all(math.isfinite(v) for v in values) and min(values[:4]) > 0 and min(values[4:]) >= 0:
            groups[name].append(r)
    etfs = {}
    path = output / "sector_indices_provisional_latest.json"
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("requested_base_date") == day:
            for row in data.get("results", []):
                if (row.get("base_date") == day and row.get("data_quality_status") == "ok"
                        and row.get("proxy_type") == "ETF"):
                    etfs[row["sector"]] = row
    results = []
    for name, rows in groups.items():
        stats = _summarize(rows, sum(m == name for m in members.values()))
        etf = etfs.get(name, {})
        price_return = etf.get("return_1d_pct")
        stats.update(sector=name, etf_symbol=etf.get("symbol"), etf_return_1d_pct=price_return)
        if price_return is not None and stats["status"] == "reference":
            stats["divergence"] = ((price_return > 0 and stats["advancing_pct"] < 50)
                                   or (price_return < 0 and stats["advancing_pct"] > 50))
        results.append(stats)
    payload = {"base_date": day, "generated_at": datetime.now(timezone.utc).isoformat(),
               "method": "prime_sector17_equal_weight", "publication_status": "reference",
               "official_publication_allowed": False, "sector_count": len(results),
               "unclassified_count": sum(m not in groups for m in members.values()),
               "results": results}
    atomic_json(output / "sector_breadth_latest.json", payload)
    print("[SECTOR BREADTH]", day, sum(r["status"] == "reference" for r in results), "/17")
