"""Scoring (§9): map check outcomes onto rubric criteria. Pure functions."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

TWO = Decimal("0.01")


def round2(value: Decimal | float) -> float:
    return float(Decimal(str(value)).quantize(TWO, rounding=ROUND_HALF_UP))


def _fraction(result: dict | None) -> Decimal:
    if not result:
        return Decimal(0)
    if result.get("outcome") == "passed":
        if result.get("fraction") is not None:
            return Decimal(str(result["fraction"]))
        return Decimal(1)
    return Decimal(0)


def score_run(results: list[dict], spec: dict, rubric_criteria: list) -> dict:
    """Return criterion points, totals and per-check awarded points.

    ``rubric_criteria`` is a sequence of objects (or dicts) with ``id``, ``key``
    and ``max_points``. ``spec`` is the stored spec (criteria keyed by rubric
    key). Outcomes other than ``passed`` earn nothing.
    """
    by_id = {r.get("id"): r for r in results if r.get("id")}
    criteria_points: dict[str, float | None] = {}
    criterion_detail: dict[str, dict] = {}
    check_points: dict[str, float] = {}

    for criterion in rubric_criteria:
        cid, key = str(_get(criterion, "id")), _get(criterion, "key")
        max_points = Decimal(str(_get(criterion, "max_points")))
        sc = (spec.get("criteria") or {}).get(key)
        if sc is None or sc.get("manual"):
            criteria_points[cid] = None
            criterion_detail[cid] = {"key": key, "points": None,
                                     "max_points": float(max_points), "manual": True}
            continue
        scored = [c for c in sc.get("checks") or [] if c.get("scored", True)]
        total_w = sum(Decimal(str(c.get("points", 0))) for c in scored)
        earned_w = Decimal(0)
        for check in scored:
            result = by_id.get(check.get("id"))
            fraction = _fraction(result)
            awarded = Decimal(str(check.get("points", 0))) * fraction
            earned_w += awarded
            check_points[check.get("id")] = round2(awarded)
        if total_w <= 0:
            criteria_points[cid] = 0.0
            criterion_detail[cid] = {"key": key, "points": 0.0,
                                     "max_points": float(max_points), "manual": False}
            continue
        frac = earned_w / total_w
        if sc.get("all_or_nothing"):
            frac = Decimal(1) if earned_w == total_w else Decimal(0)
        points = min(round2(frac * max_points), float(max_points))
        criteria_points[cid] = points
        criterion_detail[cid] = {"key": key, "points": points,
                                 "max_points": float(max_points), "manual": False}

    auto_ids = [cid for cid, p in criteria_points.items() if p is not None]
    auto_score = round2(sum(Decimal(str(criteria_points[cid])) for cid in auto_ids))
    auto_max = round2(sum(Decimal(str(_get(c, "max_points"))) for c in rubric_criteria
                         if str(_get(c, "id")) in auto_ids))
    return {
        "criteria": criteria_points,
        "detail": criterion_detail,
        "check_points": check_points,
        "auto_score": auto_score,
        "auto_max": auto_max,
    }


def _get(obj, name):
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name)
