from __future__ import annotations

from dss.pricing import load_priced_alternatives
from dss.data import load_illustrative_alternatives
from dss.engine import run_decision
from dss.workload import DEFAULT_WORKLOAD_FORM

SCENARIOS = {
    "A": {
        "label": "A. Cost-sensitive startup",
        "priority": "Cost and budget fit",
        "form": {
            **DEFAULT_WORKLOAD_FORM,
            "scenario": "A",
            "max_budget": "32",
            "required_certification": "",
            "weight_cost": "45",
            "weight_security": "15",
            "weight_scalability": "15",
            "weight_performance": "15",
            "weight_ease": "10",
            "workload_notes": "Early-stage team hosting a small web app with a hard monthly cap.",
        },
    },
    "B": {
        "label": "B. Security-sensitive workload",
        "priority": "Mandatory security needs",
        "form": {
            **DEFAULT_WORKLOAD_FORM,
            "scenario": "B",
            "max_budget": "50",
            "required_certification": "PCI DSS",
            "weight_cost": "15",
            "weight_security": "40",
            "weight_scalability": "15",
            "weight_performance": "15",
            "weight_ease": "15",
            "workload_notes": "Payment-related workload that must show PCI DSS in the recorded controls.",
        },
    },
    "C": {
        "label": "C. Rapidly growing application",
        "priority": "Scalability and performance",
        "form": {
            **DEFAULT_WORKLOAD_FORM,
            "scenario": "C",
            "max_budget": "50",
            "required_certification": "",
            "weight_cost": "10",
            "weight_security": "15",
            "weight_scalability": "35",
            "weight_performance": "30",
            "weight_ease": "10",
            "workload_notes": "Traffic may grow quickly; scalability and performance dominate the weights.",
        },
    },
}


WORKLOAD_SCENARIOS = {
    "D": {
        "label": "D. Startup development environment",
        "priority": "Cost and ease of management",
        "budget_basis": "Stakeholder planning cap for a part-time development environment.",
        "form": {
            **DEFAULT_WORKLOAD_FORM, "scenario": "D", "max_budget": "20",
            "required_certification": "", "min_vcpu": "1", "min_ram_gib": "2",
            "storage_capacity": "25", "outbound_traffic": "25", "monthly_runtime": "160",
            "weight_cost": "50", "weight_security": "10", "weight_scalability": "5",
            "weight_performance": "10", "weight_ease": "25",
            "workload_notes": "A small team runs a development API during working hours and keeps its disk between sessions.",
        },
    },
    "E": {
        "label": "E. Payment operations service",
        "priority": "Security and mandatory PCI DSS evidence",
        "budget_basis": "Stakeholder cap for the scoped Linux VM, storage and egress. It omits compliance program costs.",
        "form": {
            **DEFAULT_WORKLOAD_FORM, "scenario": "E", "max_budget": "65",
            "required_certification": "PCI DSS", "min_vcpu": "2", "min_ram_gib": "4",
            "storage_capacity": "80", "outbound_traffic": "100", "monthly_runtime": "730",
            "weight_cost": "15", "weight_security": "50", "weight_scalability": "5",
            "weight_performance": "20", "weight_ease": "10",
            "workload_notes": "An always-on payment operations service uses a small API and requires deployment-level PCI DSS evidence.",
        },
    },
    "F": {
        "label": "F. Growing public web application",
        "priority": "Scalability and response performance",
        "budget_basis": "Stakeholder planning cap for one VM. Capacity requirements take priority over the cap.",
        "form": {
            **DEFAULT_WORKLOAD_FORM, "scenario": "F", "max_budget": "110",
            "required_certification": "", "min_vcpu": "4", "min_ram_gib": "8",
            "storage_capacity": "150", "outbound_traffic": "600", "monthly_runtime": "730",
            "weight_cost": "10", "weight_security": "15", "weight_scalability": "35",
            "weight_performance": "35", "weight_ease": "5",
            "workload_notes": "A growing public application anticipates higher traffic and needs more CPU and RAM than the baseline.",
        },
    },
}
ALL_SCENARIOS = {**SCENARIOS, **WORKLOAD_SCENARIOS}


def run_all_scenarios(scenarios: dict | None = None, alternatives: list[dict] | None = None) -> list[dict]:
    output = []
    if alternatives is None:
        alternatives = load_priced_alternatives()
    for key, spec in (SCENARIOS if scenarios is None else scenarios).items():
        decision = run_decision(spec["form"], alternatives)
        output.append({"key": key, **spec, "decision": decision})
    return output


def sensitivity_table(base_form: dict, alternatives: list[dict] | None = None, *, mode: str = "evidence") -> list[dict]:
    """Historical four-point sensitivity sweep, retained for Phase 1–6 regression checks."""
    other_keys = ["security", "scalability", "performance", "ease"]
    if alternatives is None:
        alternatives = load_illustrative_alternatives() if mode == "illustrative" else load_priced_alternatives()
    base_decision = run_decision(base_form, alternatives, mode=mode)
    base_weights = base_decision["inputs"]["weights"]
    other_total = sum(base_weights[key] for key in other_keys)
    base_key = outcome_key(base_decision)

    rows = []
    for cost_weight in (20, 30, 40, 50):
        form = dict(base_form)
        form["weight_cost"] = str(cost_weight)
        remaining = 100 - cost_weight
        if other_total <= 0:
            share = remaining / len(other_keys)
            for key in other_keys:
                form[f"weight_{key}"] = str(share)
        else:
            for key in other_keys:
                original = base_weights[key]
                form[f"weight_{key}"] = str(remaining * original / other_total)
        decision = run_decision(form, alternatives, mode=mode)
        winner = decision["winner"]
        top_id = winner["id"] if winner else None
        rows.append(
            {
                "cost_weight": cost_weight,
                "top_id": top_id,
                "top_name": winner["name"] if winner else outcome_label(decision),
                "top_display": winner.get("total_display") if winner else None,
                "outcome": decision["outcome"],
                "top_score": winner["total"] if winner else None,
                "changed_from_base": outcome_key(decision) != base_key,
            }
        )
    return rows


def outcome_key(decision: dict) -> tuple:
    if decision["mode"] == "illustrative":
        names = (decision["winner"]["id"],) if decision["winner"] else ()
    else:
        names = tuple(item["id"] for item in decision["recommendations"])
    return decision["outcome"], names


def outcome_label(decision: dict) -> str:
    if decision["outcome"] == "tie":
        return "Exact tie: " + ", ".join(item["name"] for item in decision["recommendations"])
    if decision["outcome"] == "provisional":
        return "No defensible recommendation"
    return "No eligible alternative"
