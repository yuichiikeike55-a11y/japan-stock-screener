"""Mandatory, date-aligned MA25 direction disclosure; no scoring changes."""
import math

LABEL = {"up": "上向き", "flat": "横ばい", "down": "下向き"}
SECTOR_FIELDS = ("ma25", "ma25_previous", "ma25_slope", "ma25_direction",
                 "return_1d_pct", "return_5d_pct")


def finite(value):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value))


def check_direction(metrics, expected, label, date_key="base_date"):
    if not isinstance(metrics, dict) or metrics.get(date_key) != expected:
        raise ValueError(f"{label}: MA25 base_date missing or mismatch")
    current, previous, slope = (metrics.get(k) for k in
                                ("ma25", "ma25_previous", "ma25_slope"))
    if not all(finite(x) for x in (current, previous, slope)) or min(current, previous) <= 0:
        raise ValueError(f"{label}: MA25 values missing/invalid")
    delta = current - previous
    direction = "up" if delta > 0 else "down" if delta < 0 else "flat"
    if not math.isclose(slope, delta, rel_tol=1e-8, abs_tol=1e-9):
        raise ValueError(f"{label}: MA25 slope mismatch")
    if metrics.get("ma25_direction") != direction:
        raise ValueError(f"{label}: MA25 direction missing/mismatch")
    return direction


def verify_sector_row(row, expected):
    if not isinstance(row, dict) or not isinstance(row.get("sector"), str) or not row["sector"].strip():
        raise ValueError("sector identity missing")
    check_direction(row, expected, row["sector"])
    for key in ("return_1d_pct", "return_5d_pct"):
        if not finite(row.get(key)):
            raise ValueError(f"{row['sector']}: {key} missing/invalid")


def verify_sector_snapshot(data, expected):
    if (data.get("latest_base_date") != expected or data.get("sector_count") != 18
            or data.get("processed_count") != 18 or data.get("failure_count") != 0
            or not isinstance(data.get("results"), list) or len(data["results"]) != 18):
        raise ValueError("18-sector snapshot incomplete/date mismatch")
    lookup = {}
    for row in data["results"]:
        verify_sector_row(row, expected)
        name = row["sector"]
        if name in lookup:
            raise ValueError(f"duplicate sector {name}")
        lookup[name] = row
    return lookup


def build_summary(stock, expected, sector_required, *, estimated=False):
    code = str(stock.get("code", ""))
    if stock.get("base_date") != expected:
        raise ValueError(f"{code}: stock base_date mismatch")
    metrics = stock.get("metrics")
    stock_direction = check_direction(metrics, expected, code)
    sector = stock.get("sector_evaluation")
    if not isinstance(sector, dict):
        raise ValueError(f"{code}: sector evaluation missing")
    if sector.get("evaluation_status") == "ok":
        sector_name = sector.get("sector")
        if sector_name != sector.get("normalized_sector"):
            raise ValueError(f"{code}: sector identity mismatch")
        raw = dict(sector, base_date=sector.get("sector_base_date"))
        verify_sector_row(raw, expected)
        sector_direction = raw["ma25_direction"]
        ret1, ret5 = raw["return_1d_pct"], raw["return_5d_pct"]
        status = "estimated" if estimated else "verified"
        reason = None
    elif sector_required:
        raise ValueError(f"{code}: required sector MA25 unavailable")
    else:
        sector_name = sector.get("normalized_sector") or metrics.get("sector17")
        sector_direction, ret1, ret5 = None, None, None
        status = "unavailable"
        reason = sector.get("stop_reason")
        if not isinstance(reason, str) or not reason:
            raise ValueError(f"{code}: unavailable sector reason missing")
    if not isinstance(sector_name, str) or not sector_name.strip():
        sector_name = "所属未確認"
    alert = stock_direction == "up" and sector_direction == "down"
    sector_label = LABEL[sector_direction] if sector_direction else "未確認"
    if estimated and sector_direction:
        sector_label += "（参考）"
    direction_display = f"{LABEL[stock_direction]}／{sector_label}"
    if alert:
        direction_display += " ⚠️ セクター下げトレンド"
    move_display = (f"{sector_name} 前日比 {ret1:+.2f}%／5日 {ret5:+.2f}%"
                    if sector_direction else f"{sector_name} 未確認（{reason}）")
    if estimated and sector_direction:
        move_display += "（参考）"
    return {
        "base_date": expected, "stock_ma25_direction": stock_direction,
        "sector_ma25_direction": sector_direction, "sector_name": sector_name,
        "sector_direction_status": status, "sector_unavailable_reason": reason,
        "sector_return_1d_pct": ret1, "sector_return_5d_pct": ret5,
        "sector_downtrend_alert": alert, "ma25_display": direction_display,
        "sector_move_display": move_display,
    }


def trend_table(rows):
    def escaped(value):
        return str(value).replace("|", "｜").replace("\r", " ").replace("\n", " ")
    out = ["| 銘柄（コード） | 所属セクターの動き | 25日線（銘柄／セクター） |",
           "|---|---|---|"]
    for row in rows:
        trend = row["trend_summary"]
        fields = (f"{row['name']}（{row['code']}）", trend["sector_move_display"],
                  trend["ma25_display"])
        out.append("| " + " | ".join(map(escaped, fields)) + " |")
    return "\n".join(out)


def validate_ranking_trends(data, sector_required, sector_lookup=None, *, estimated=False):
    expected = data["base_date"]
    for row in data["results"]:
        expected_summary = build_summary(row, expected, sector_required, estimated=estimated)
        if row.get("trend_summary") != expected_summary:
            raise ValueError(f"{row.get('code')}: mandatory trend_summary missing or mismatch")
        if not sector_required and expected_summary["sector_direction_status"] != "unavailable":
            raise ValueError(f"{row.get('code')}: excluded sector cannot be marked verified")
        if sector_required and sector_lookup is not None:
            source = sector_lookup.get(expected_summary["sector_name"])
            if not source:
                raise ValueError(f"{row.get('code')}: sector source missing")
            sector = row["sector_evaluation"]
            if any(sector.get(k) != source.get(k) for k in SECTOR_FIELDS):
                raise ValueError(f"{row.get('code')}: sector source mismatch")
    if data.get("trend_table_markdown") != trend_table(data["results"]):
        raise ValueError("mandatory trend table missing or mismatch")
