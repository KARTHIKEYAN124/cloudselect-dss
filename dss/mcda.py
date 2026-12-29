"""Evidence-backed utility and exact weighted aggregation."""

from fractions import Fraction

from dss.data import CRITERIA
from dss.rubrics import evaluate_rubric


def comparable_costs(results: list[dict], *, require_capacity: bool = True) -> dict:
    """Find complete costs in one shared scope, optionally requiring verified capacity."""
    groups = {}
    for item in results:
        estimate = item["cost_estimate"]
        capacity = item["capacity_checks"]
        if estimate is None or not estimate.complete or not capacity:
            continue
        if require_capacity and not all(
            check["status"] == "met" and check["evidence"] == "verified" for check in capacity
        ):
            continue
        billing = item.get("pricing_scope", {})
        scope = (estimate.catalog_version, estimate.pricing_version, estimate.destination, estimate.exclusions,
                 billing.get("boot_gib"), billing.get("retention_months"))
        groups.setdefault(scope, {})[item["id"]] = estimate.total

    return next(iter(groups.values())) if len(groups) == 1 else {}


def cost_ratings(results: list[dict], *, require_capacity: bool = True) -> dict[str, dict]:
    """Anchor a relative cost score using complete costs in a shared scope."""
    group = comparable_costs(results, require_capacity=require_capacity)
    if len(group) < 2:
        return {}
    low, high = min(group.values()), max(group.values())
    spread = Fraction(high) - Fraction(low)
    return {
        identifier: {
            "status": "verified",
            "rating": Fraction(3) if not spread else 1 + 4 * (Fraction(high) - Fraction(total)) / spread,
            "notes": (f"USD {total}; all comparable estimates are equal."
                      if low == high else f"USD {total}; anchors are USD {low} (5) and USD {high} (1)."),
            "checks": [],
        }
        for identifier, total in group.items()
    }


def hundredths(value: Fraction) -> int:
    """Half-up rounding to score hundredths, for non-negative values."""
    scaled = value * 100 + Fraction(1, 2)
    return scaled.numerator // scaled.denominator


def format_hundredths(value: int) -> str:
    return f"{value // 100}.{value % 100:02d}"


def score_evidence(alternative: dict, weights: dict, workload, costs: dict) -> dict:
    contributions = []
    for key, label in CRITERIA:
        if key == "cost":
            evidence = costs.get(alternative["id"])
            if evidence is None:
                estimate = alternative["cost_estimate"]
                note = ("At least two complete estimates in one shared scope, with confirmed capacity, are required."
                        if estimate and estimate.complete else "The monthly estimate is incomplete or unavailable.")
                evidence = {"status": "unknown", "rating": None, "notes": note, "checks": []}
        else:
            evidence = evaluate_rubric(alternative, key, workload)
        rating = evidence["rating"]
        exact = weights[key] * rating if rating is not None else (Fraction(0) if not weights[key] else None)
        contributions.append({
            **evidence, "key": key, "label": label,
            "weight_percent": format_hundredths(hundredths(weights[key] * 100)),
            "rating_display": format_hundredths(hundredths(rating)) if rating is not None else None,
            "contribution": exact, "display": None,
        })
    if any(item["contribution"] is None for item in contributions):
        for item in contributions:
            if item["contribution"] is not None:
                item["display"] = format_hundredths(hundredths(item["contribution"]))
        return {"total": None, "total_display": None, "contributions": contributions}

    total = sum((item["contribution"] for item in contributions), Fraction(0))
    pennies = [item["contribution"] * 100 for item in contributions]
    floors = [value.numerator // value.denominator for value in pennies]
    order = sorted(range(len(pennies)), key=lambda index: (-(pennies[index] - floors[index]), index))
    rounded_total = hundredths(total)
    for index in order[:rounded_total - sum(floors)]:
        floors[index] += 1
    for item, amount in zip(contributions, floors):
        item["display"] = format_hundredths(amount)
    return {"total": total, "total_display": format_hundredths(rounded_total), "contributions": contributions}
