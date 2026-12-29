"""Auditable component and tier arithmetic for a scoped monthly estimate."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP

from dss.workload import UNIT_BYTES, Workload

ZERO = Decimal(0)
CENT = Decimal("0.01")


def usd(amount: Decimal) -> Decimal:
    """Round a subtotal once, at the same precision used by the budget gate."""
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class CostLine:
    component: str
    quantity: Decimal | None
    quantity_unit: str
    rate: Decimal | None
    rate_unit: str | None
    amount: Decimal | None
    source: dict | None
    assumptions: str
    status: str

    @property
    def rounded_amount(self) -> Decimal | None:
        return usd(self.amount) if self.amount is not None else None


@dataclass(frozen=True)
class CostEstimate:
    lines: tuple[CostLine, ...]
    partial_subtotal: Decimal | None
    total: Decimal | None
    pricing_version: str
    catalog_version: str
    destination: str
    exclusions: tuple[str, ...]
    conditions: str

    @property
    def complete(self) -> bool:
        return self.total is not None


def convert_quantity(value: float, from_unit: str, to_unit: str) -> Decimal:
    return Decimal(str(value)) * UNIT_BYTES[from_unit] / UNIT_BYTES[to_unit]


def charge(name: str, quantity: Decimal | None, quantity_unit: str, quote: dict | None, assumptions: str) -> CostLine:
    if quote is not None:
        rate = Decimal(quote["rate"]) if quote["rate"] is not None else None
        return CostLine(name, quantity, quantity_unit, rate, quote["unit"],
                        quantity * rate if quantity is not None and rate is not None else None,
                        quote["source"], f"{assumptions} {quote['limitations']}".strip(),
                        "priced" if quantity is not None and rate is not None else "unavailable")
    return CostLine(name, quantity, quantity_unit, None, None, None, None, assumptions, "unavailable")


def disk_charge(name: str, size_gib: Decimal, retention: Decimal, maximum_gib: Decimal | None,
                disk: dict) -> CostLine:
    provisioned = max(size_gib.to_integral_value(rounding=ROUND_CEILING), Decimal(disk["minimum_gib"]))
    assumptions = (
        f"{disk['product']}; {provisioned} GiB needed after whole-GiB rounding and the size minimum. "
        f"Retained for {retention} billing month, regardless of VM runtime."
    )
    if maximum_gib is None or provisioned > maximum_gib:
        return charge(name, provisioned, "GiB", None,
                      f"{assumptions} The requested disk is outside the documented configuration in this snapshot.")
    rate = disk["capacity_rate"]
    if rate is not None:
        return charge(name, provisioned * retention, "GiB-month", rate, assumptions)
    tier = next((tier for tier in disk["tiers"] if tier["max_gib"] >= provisioned), None)
    if tier is None:
        return charge(name, provisioned, "GiB", None, f"{assumptions} No matching disk tier is available.")
    return charge(name, retention, "disk-month", tier["price"],
                  f"{assumptions} Billed at the {tier['max_gib']} GiB tier.")


def egress_charges(workload: Workload, egress: dict) -> list[CostLine]:
    unit = egress["unit"]
    traffic = convert_quantity(workload.outbound_traffic, workload.traffic_unit, unit)
    assumptions = f"{egress['route']}. {egress['limitations']}"
    if traffic == 0:
        return [CostLine("Internet egress", ZERO, unit, None, None, ZERO, None,
                         "Zero outbound traffic was requested.", "no_usage")]
    allowance = min(traffic, Decimal(egress["allowance"]))
    lines = []
    if allowance > 0:
        lines.append(CostLine("Internet egress allowance", allowance, unit, ZERO, f"USD/{unit}", ZERO,
                              egress["allowance_source"], assumptions, "allowance"))

    remaining = traffic - allowance
    previous = ZERO
    for tier in egress["tiers"]:
        if remaining <= 0:
            break
        upper = Decimal(tier["up_to"]) if tier["up_to"] is not None else None
        quantity = min(remaining, upper - previous) if upper is not None else remaining
        label = f"{previous}–{upper} {unit}" if upper is not None else f"above {previous} {unit}"
        lines.append(charge(f"Internet egress · {label}", quantity, unit, tier["price"], assumptions))
        remaining -= quantity
        if upper is not None:
            previous = upper
    if remaining > 0:
        lines.append(charge("Internet egress beyond published tiers", remaining, unit, None, assumptions))
    return lines


def estimate_monthly_cost(workload: Workload, alternative: dict) -> CostEstimate | None:
    if "pricing_scope" not in alternative:
        return None  # The explicitly isolated illustrative fixture uses its historical fixed estimate.

    scope = alternative["pricing_scope"]
    profile = alternative["pricing_profile"]
    runtime = Decimal(str(workload.monthly_runtime))
    storage = convert_quantity(workload.storage_capacity, workload.storage_unit, "GiB")
    boot = Decimal(scope["boot_gib"])
    if profile is None:
        reason = "No pricing profile matches the catalog revision, region, SKU, OS, and purchasing model."
        lines = [
            charge("Compute", runtime, "hours", None, reason),
            charge("Data disk", storage, "GiB requested", None, reason),
            charge("Boot disk", boot, "GiB", None, reason),
            charge("Internet egress", Decimal(str(workload.outbound_traffic)), workload.traffic_unit, None, reason),
        ]
        conditions = reason
    else:
        retention = Decimal(scope["retention_months"])
        available = alternative["normalized_capacity"]["storage"]["value"]
        data_limit = Decimal(str(available)) if available is not None else None
        lines = [
            charge("Compute", runtime, "hours", profile["compute"],
                   "One Linux VM; runtime is total billable hours for the month."),
            disk_charge("Data disk", storage, retention, data_limit, profile["disk"]),
            disk_charge("Boot disk", boot, retention, boot, profile["disk"]),
            *egress_charges(workload, profile["egress"]),
        ]
        for item in profile["additional"]:
            operations = workload.monthly_disk_operations
            quantity = Decimal(operations) / Decimal(10_000) if operations is not None else None
            assumptions = (
                "Monthly billable disk operations supplied by the workload model."
                if operations is not None else "Monthly billable disk operations were not supplied."
            )
            lines.append(charge(item["name"], quantity, "10,000 operations", item["price"], assumptions))
        conditions = profile["conditions"]

    known = [line.amount for line in lines if line.amount is not None]
    subtotal = usd(sum(known, ZERO)) if known else None
    total = subtotal if len(known) == len(lines) else None
    return CostEstimate(tuple(lines), None if total is not None else subtotal, total,
                        alternative["pricing_version"], alternative["catalog_version"], scope["destination"],
                        tuple(scope["exclusions"]), conditions)
