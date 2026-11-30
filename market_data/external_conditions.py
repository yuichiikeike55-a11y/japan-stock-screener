"""Verified closing prices and weighted market scoring."""
import math
from decimal import Decimal

# (display name, Yahoo ticker, integer percentage weight)
COMPONENTS = {
    "nikkei_basis": ("日経225夜間先物・現物終値乖離率", None, 40),
    "sp500": ("S&P500", "^GSPC", 20),
    "nasdaq": ("NASDAQ総合指数", "^IXIC", 15),
    "dow": ("NYダウ", "^DJI", 10),
    "sox": ("SOX半導体指数", "^SOX", 10),
    "vix": ("VIX", "^VIX", 5),
}


def index_points(rate):
    for threshold, points in ((2, 100), (1, 90), ("0.5", 75), ("0.2", 60)):
        if rate >= Decimal(threshold):
            return points
    for threshold, points in ((-2, 0), (-1, 10), ("-0.5", 25), ("-0.2", 40)):
        if rate <= Decimal(threshold):
            return points
    return 50


def vix_points(level):
    return next((points for ceiling, points in ((15, 100), (20, 75), (25, 50), (30, 25))
                 if level < ceiling), 0)


def condition(points):
    return next((label for floor, label in (
        (80, "超強気"), (60, "強気"), (40, "中立"), (20, "弱気")
    ) if points >= floor), "全面安")


def price(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError("invalid closing price")
    return Decimal(str(value))


def score_external(rows):
    """Score verified observations without renormalizing incomplete inputs."""
    if set(rows) != set(COMPONENTS):
        raise ValueError("all external market components are required")

    scored = {}
    weighted = Decimal(0)
    for key, (name, _, percent) in COMPONENTS.items():
        row = rows[key]
        close = price(row["close"])
        weight = Decimal(percent) / 100
        if key == "vix":
            points = vix_points(close)
            measures = {"level": float(close)}
        else:
            rate = (close / price(row["comparison_close"]) - 1) * 100
            if key == "nikkei_basis" and abs(rate) >= 5:
                raise ValueError("Nikkei basis requires manual review")
            points = index_points(rate)
            field = "basis_pct" if key == "nikkei_basis" else "change_pct"
            measures = {field: float(rate)}
        weighted += points * weight
        scored[key] = {
            **row, **measures, "name": name, "score": points, "weight": float(weight),
            "weighted_score": float(points * weight), "validation_status": "ok",
        }

    return {
        "external_score_100": float(weighted),
        "external_score_6": float(weighted * Decimal("0.06")),
        "external_market_condition": condition(weighted),
        "external_coverage_pct": 100,
        "external_missing_components": [],
        "external_components": scored,
        "official_publication_allowed": True,
    }
