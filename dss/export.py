"""CloudSelect evaluation record v1. The input projection excludes user text."""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import fields
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache

from dss.catalog import CATALOG_FILE, load_catalog
from dss.costing import CostLine
from dss.data import ROOT
from dss.export_validation import validate_record
from dss.pricing import PRICING_FILE, load_pricing
from dss.sensitivity import analyze_weights
from dss.workload import DEFAULT_WORKLOAD_FORM, ESTIMATION_MONTH_HOURS

SCHEMA = "cloudselect.evaluation/1"


def canonical_json(value) -> bytes:
    def encode(number):
        if isinstance(number, Fraction):
            return f"{number.numerator}/{number.denominator}"
        if isinstance(number, Decimal) and number.is_finite():
            return format(number, "f")
        raise TypeError("Unsupported evaluation value.")

    return (json.dumps(value, default=encode, sort_keys=True, ensure_ascii=False,
                       separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


@lru_cache(maxsize=1)
def software_revision() -> str:
    paths = [ROOT / "app.py", ROOT / "requirements.txt", *sorted((ROOT / "dss").glob("*.py"))]
    manifest = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    return hashlib.sha256(canonical_json(manifest)).hexdigest()


def exact_decimal(value):
    return None if value is None else Decimal(str(value))


def project(mapping: dict, keys: tuple) -> dict:
    return {key: mapping[key] for key in keys}


def monthly_cost(estimate) -> dict | None:
    if estimate is None:
        return None
    return {
        "complete": estimate.complete, "currency": "USD",
        "total": estimate.total, "partial_subtotal": estimate.partial_subtotal,
        "destination": estimate.destination, "exclusions": estimate.exclusions,
        "conditions": estimate.conditions,
        "lines": [
            {**{field.name: getattr(line, field.name) for field in fields(CostLine)},
             "displayed_amount": line.rounded_amount}
            for line in estimate.lines
        ],
    }


def alternative_record(item: dict) -> dict:
    capacity = [
        {**check, "required": exact_decimal(check["required"]), "available": exact_decimal(check["available"])}
        for check in item["capacity_checks"]
    ]
    criteria = [
        project(entry, ("key", "label", "status", "rating", "rating_display", "contribution",
                        "display", "weight_percent", "notes", "checks"))
        for entry in item["contributions"]
    ]
    return {
        **project(item, ("id", "name", "sku", "region", "provider", "rank", "status", "eligible",
                         "failures", "unknown_constraints", "budget_status")),
        "capacity_checks": capacity, "certification_evidence": item["certification"],
        "provisional_reasons": item.get("provisional_reasons", []),
        "criteria": criteria, "score_exact": item["total"], "score_display": item["total_display"],
        "monthly_cost": monthly_cost(item["cost_estimate"]),
    }


def snapshot_files() -> tuple:
    """Load and fingerprint the same immutable bytes used for this evaluation."""
    catalog, pricing = CATALOG_FILE.read_bytes(), PRICING_FILE.read_bytes()
    fingerprints = {"catalog": digest(catalog), "pricing": digest(pricing)}
    return load_catalog(content=catalog), load_pricing(content=pricing), fingerprints


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def matches_digest(expected: str, content: bytes) -> bool:
    return expected.isascii() and hmac.compare_digest(expected, digest(content))


def evaluation_record(
    decision: dict, *, synthetic: bool = False, fingerprints: dict | None = None, live_pricing: bool = False,
) -> dict:
    """Build an evidence record, marking live-priced records as non-replayable."""
    if decision["mode"] != "evidence" or not decision["results"]:
        raise ValueError("An evidence evaluation with alternatives is required.")
    inputs = decision["inputs"]
    workload = inputs["workload"]
    workload_record = {
        key: exact_decimal(getattr(workload, key)) if isinstance(getattr(workload, key), float)
        else getattr(workload, key)
        for key in DEFAULT_WORKLOAD_FORM
        if key != "monthly_disk_operations" or workload.monthly_disk_operations is not None
    }
    sources = decision["results"][0]
    # Scenario text, raw request fields and workload notes never enter the record or input hash.
    effective_inputs = {
        "workload": workload_record, "workload_schema_version": 1,
        "estimation_month_hours": ESTIMATION_MONTH_HOURS,
        "max_budget_usd": exact_decimal(inputs["max_budget"]),
        "required_certification": inputs["required_certification"],
        "original_weights_percent": {key: exact_decimal(value) for key, value in inputs["weights"].items()},
        "normalized_weights": decision["weight_fractions"],
    }
    snapshots = {
        label: {"version": sources[f"{label}_version"],
                "file_sha256": None if synthetic else (fingerprints[label] if fingerprints is not None
                                                        else digest(path.read_bytes()))}
        for label, path in (("catalog", CATALOG_FILE), ("pricing", PRICING_FILE))
    }
    record = {
        "schema": SCHEMA, "evidence_kind": "synthetic_functional" if synthetic else "provider_catalog_evaluation",
        "software_sha256": software_revision(),
        "inputs_sha256": hashlib.sha256(canonical_json(effective_inputs)).hexdigest(),
        "inputs": effective_inputs, "snapshots": snapshots, "billing_scope": sources["pricing_scope"],
        "assumptions": decision["assumptions"],
        "outcome": decision["outcome"],
        "winner_id": decision["winner"]["id"] if decision["winner"] else None,
        "recommendation_ids": [item["id"] for item in decision["recommendations"]],
        "alternatives": [alternative_record(item) for item in decision["results"]],
        "sensitivity": analyze_weights(decision),
    }
    if live_pricing:
        record["pricing_mode"] = "live_non_replayable"
    return record


def read_evaluation(content: bytes) -> dict:
    """Validate canonical bytes, input digest and nested v1 consistency."""
    record = json.loads(content)
    expected = {"schema", "evidence_kind", "software_sha256", "inputs_sha256", "inputs", "snapshots",
                "billing_scope", "assumptions", "outcome", "winner_id", "recommendation_ids",
                "alternatives", "sensitivity"}
    optional = {"pricing_mode"}
    if (not isinstance(record, dict) or not expected <= record.keys() <= expected | optional
            or record["schema"] != SCHEMA
            or record["evidence_kind"] not in ("provider_catalog_evaluation", "synthetic_functional")
            or record["outcome"] not in ("confirmed", "tie", "excluded", "provisional")
            or not isinstance(record["inputs"], dict)
            or not isinstance(record["alternatives"], list) or not record["alternatives"]
            or not isinstance(record["sensitivity"], list)):
        raise ValueError("Unsupported evaluation record.")
    if "pricing_mode" in record and record["pricing_mode"] != "live_non_replayable":
        raise ValueError("Unsupported pricing mode.")
    if canonical_json(record) != content:
        raise ValueError("Expected canonical evaluation bytes.")
    if hashlib.sha256(canonical_json(record["inputs"])).hexdigest() != record["inputs_sha256"]:
        raise ValueError("Evaluation input digest mismatch.")
    validate_record(record)
    return record
