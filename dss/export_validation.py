"""Schema and internal consistency checks for evaluation v1."""

from __future__ import annotations

import re
from decimal import Decimal
from fractions import Fraction
from urllib.parse import urlsplit

from dss.catalog import SOURCE_DOMAINS, check_date, check_fields, check_source, check_text, require
from dss.costing import CostEstimate, CostLine, usd
from dss.data import CERTIFICATION_OPTIONS, CRITERIA
from dss.eligibility import evaluate_eligibility
from dss.mcda import cost_ratings, score_evidence
from dss.ranking import rank_evidence
from dss.rubrics import RUBRICS
from dss.scoring import normalise_weights
from dss.sensitivity import analyze_weights, decision_snapshot
from dss.workload import DEFAULT_WORKLOAD_FORM, ESTIMATION_MONTH_HOURS, WORKLOAD_FIELDS, parse_workload

KEYS = {key for key, _ in CRITERIA}
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")
RATIONAL = re.compile(r"-?(?:0|[1-9][0-9]*)/[1-9][0-9]*")
SHA = re.compile(r"[a-f0-9]{64}")


def array(value, path, *, nonempty=False):
    require(isinstance(value, list) and (not nonempty or bool(value)), path, "expected an array")
    return value


def texts(value, path):
    for entry in array(value, path):
        check_text(entry, path)


def integer(value, path, *, minimum=1):
    require(type(value) is int and value >= minimum, path, "expected a whole number in the supported range")
    return value


def decimal(value, path, *, optional=False, limit=512):
    if optional and value is None:
        return None
    require(isinstance(value, str) and len(value) <= limit and NUMBER.fullmatch(value),
            path, "expected a finite decimal string")
    number = Decimal(value)
    require(number >= 0, path, "expected a nonnegative amount")
    return number


def rational(value, path):
    require(isinstance(value, str) and len(value) <= 1500 and RATIONAL.fullmatch(value),
            path, "expected an exact rational string")
    result = Fraction(value)
    require(value == f"{result.numerator}/{result.denominator}", path, "expected a reduced rational")
    return result


def source(value, provider, path, synthetic):
    if not synthetic:
        check_source(value, provider, path)
        return
    check_fields(value, path, {"url", "accessed_on", "scope"})
    check_text(value["scope"], path)
    check_date(value["accessed_on"], path)
    check_text(value["url"], path)
    link = urlsplit(value["url"])
    require(link.scheme == "https" and link.hostname and link.netloc == link.hostname,
            path, "expected an HTTPS provenance URL")


def input_form(inputs):
    return {**inputs["workload"], "max_budget": inputs["max_budget_usd"] or "",
            "required_certification": inputs["required_certification"] or "",
            **{f"weight_{key}": value for key, value in inputs["original_weights_percent"].items()}}


def validate_inputs(inputs):
    check_fields(inputs, "inputs", {"workload", "workload_schema_version", "estimation_month_hours", "max_budget_usd",
                                    "required_certification", "original_weights_percent", "normalized_weights"})
    require(type(inputs["workload_schema_version"]) is int and inputs["workload_schema_version"] == 1
            and type(inputs["estimation_month_hours"]) is int
            and inputs["estimation_month_hours"] == ESTIMATION_MONTH_HOURS,
            "inputs", "unsupported workload revision")
    check_fields(inputs["workload"], "workload", set(DEFAULT_WORKLOAD_FORM) - {"monthly_disk_operations"},
                 {"monthly_disk_operations"})
    for field in WORKLOAD_FIELDS:
        if field.optional and inputs["workload"].get(field.name) is None:
            continue
        if field.step == "1":
            integer(inputs["workload"][field.name], field.name, minimum=int(field.minimum))
        else:
            decimal(inputs["workload"][field.name], field.name)
    workload = parse_workload(inputs["workload"])
    budget = decimal(inputs["max_budget_usd"], "budget", optional=True)
    require(budget is None or 0 < budget <= Decimal("1.7976931348623157e308"), "budget", "invalid budget")
    require(inputs["required_certification"] in (None, *CERTIFICATION_OPTIONS[1:]),
            "certification", "unsupported constraint")
    original, normalized = inputs["original_weights_percent"], inputs["normalized_weights"]
    check_fields(original, "original weights", KEYS)
    check_fields(normalized, "normalized weights", KEYS)
    expected = normalise_weights({key: decimal(value, key) for key, value in original.items()})
    weights = {key: rational(value, key) for key, value in normalized.items()}
    require(sum(weights.values()) == 1 and weights == expected, "weights", "inconsistent normalization")
    return workload, weights, budget


def validate_metadata(record, synthetic):
    for key in ("software_sha256", "inputs_sha256"):
        require(isinstance(record[key], str) and SHA.fullmatch(record[key]), key, "expected a SHA-256 digest")
    check_fields(record["snapshots"], "snapshots", {"catalog", "pricing"})
    for key, snapshot in record["snapshots"].items():
        check_fields(snapshot, key, {"version", "file_sha256"})
        check_text(snapshot["version"], key)
        digest = snapshot["file_sha256"]
        if synthetic:
            require(digest is None, key, "synthetic catalog has no file digest")
        else:
            date, _, revision = snapshot["version"].rpartition(".")
            check_date(date, key)
            require(re.fullmatch(r"[1-9][0-9]*", revision) is not None, key, "invalid snapshot revision")
            require(isinstance(digest, str) and SHA.fullmatch(digest), key, "expected a SHA-256 digest")
    scope = record["billing_scope"]
    check_fields(scope, "billing scope", {"boot_gib", "retention_months", "destination", "exclusions"})
    integer(scope["boot_gib"], "boot disk")
    require(0 < decimal(scope["retention_months"], "retention") <= 1, "retention", "invalid retention")
    check_text(scope["destination"], "destination")
    texts(scope["exclusions"], "exclusions")
    texts(record["assumptions"], "assumptions")


def capacity(row, workload, synthetic):
    parsed = {}
    dimensions = (("vcpu", "vCPU", workload.min_vcpu), ("ram", "GiB RAM", workload.min_ram_gib),
                  ("storage", "GiB storage", workload.storage_gib))
    checks = array(row["capacity_checks"], "capacity checks")
    require(len(checks) == len(dimensions), "capacity", "expected three capacity checks")
    for check, (key, unit, required) in zip(checks, dimensions):
        check_fields(check, unit, {"status", "required", "available", "unit", "evidence", "source"})
        available = decimal(check["available"], unit, optional=True)
        require(decimal(check["required"], unit) == Decimal(str(required)) and check["unit"] == unit,
                unit, "capacity requirement differs from workload")
        require(available is None or available <= 10**12, unit, "capacity exceeds catalog range")
        state = "unknown" if available is None else "met" if available >= Decimal(str(required)) else "unmet"
        require(check["status"] == state, unit, "contradictory capacity status")
        if available is None:
            require(check["evidence"] is None, unit, "unavailable capacity cannot have evidence status")
        else:
            require(check["evidence"] in ("verified", "illustrative"), unit, "unsupported capacity evidence")
        if isinstance(check["source"], dict):
            source(check["source"], row["provider"], unit, synthetic)
        else:
            require((available is None and check["source"] in (None, "")) or
                    (synthetic and isinstance(check["source"], str) and bool(check["source"])),
                    unit, "missing or unsupported capacity provenance")
        parsed[key] = {"value": float(available) if available is not None else None,
                       "status": check["evidence"], "source": check["source"]}
    return parsed


def validate_certificate(row, synthetic):
    cert = row["certification_evidence"]
    check_fields(cert, "certification evidence", {"status", "programs", "references", "limitations"})
    require(cert["status"] == "unavailable" and cert["programs"] == list(CERTIFICATION_OPTIONS[1:]),
            "certification evidence", "deployment evidence is unavailable in v1")
    check_text(cert["limitations"], "certification limitations")
    for entry in array(cert["references"], "certification references"):
        source(entry, row["provider"], "certification reference", synthetic)


def validate_cost_line(line, provider, synthetic):
    check_fields(line, "cost component", {"component", "quantity", "quantity_unit", "rate", "rate_unit", "amount",
                                         "displayed_amount", "source", "assumptions", "status"})
    for key in ("component", "quantity_unit", "assumptions"):
        check_text(line[key], key)
    numbers = {key: decimal(line[key], key, optional=True)
               for key in ("quantity", "rate", "amount", "displayed_amount")}
    quantity, rate, amount, display = (numbers[key] for key in ("quantity", "rate", "amount", "displayed_amount"))
    require(line["quantity_unit"] in ("hours", "GiB requested", "GiB", "GB", "GiB-month",
                                     "disk-month", "10,000 operations"),
            "quantity unit", "unsupported cost unit")
    require(line["rate_unit"] in (None, "USD/hour", "USD/GiB-month", "USD/disk-month",
                                 "USD/GB", "USD/GiB", "USD/10,000 operations"),
            "rate unit", "unsupported rate unit")
    require(all(number is None or number <= 10**24 for number in numbers.values()),
            "cost component", "amount exceeds supported range")
    require(rate is None or (line["rate_unit"] is not None and line["source"] is not None),
            "rate", "rate requires units and provenance")
    if line["source"] is not None:
        source(line["source"], provider, "cost source", synthetic)
    state = line["status"]
    if state == "no_usage":
        valid = quantity == amount == 0 and rate is None and line["source"] is None
    elif state == "allowance":
        valid = quantity is not None and quantity > 0 and rate == amount == 0
    elif state == "priced":
        valid = quantity is not None and rate is not None and amount == quantity * rate
    else:
        valid = state == "unavailable" and amount is None and (quantity is None or rate is None)
    require(valid and display == (usd(amount) if amount is not None else None),
            "cost component", "contradictory amount, display or status")
    return CostLine(line["component"], quantity, line["quantity_unit"], rate, line["rate_unit"], amount,
                    line["source"], line["assumptions"], state)


def cost_estimate(row, record, synthetic):
    cost = row["monthly_cost"]
    if cost is None:
        require(synthetic, "monthly cost", "missing provider cost breakdown")
        return None
    check_fields(cost, "monthly cost", {"complete", "currency", "total", "partial_subtotal", "destination",
                                       "exclusions", "conditions", "lines"})
    scope = record["billing_scope"]
    require(cost["currency"] == "USD" and cost["destination"] == scope["destination"]
            and cost["exclusions"] == scope["exclusions"], "monthly cost", "scope differs from evaluation")
    check_text(cost["conditions"], "cost conditions")
    lines = tuple(validate_cost_line(line, row["provider"], synthetic)
                  for line in array(cost["lines"], "cost components", nonempty=True))
    amounts = [line.amount for line in lines if line.amount is not None]
    complete = len(amounts) == len(lines)
    subtotal = usd(sum(amounts)) if amounts else None
    total = decimal(cost["total"], "monthly total", optional=True)
    partial = decimal(cost["partial_subtotal"], "partial sum", optional=True)
    require(cost["complete"] is complete and total == (subtotal if complete else None)
            and partial == (None if complete else subtotal), "monthly cost", "incorrect total or subtotal")
    return CostEstimate(lines, partial, total, record["snapshots"]["pricing"]["version"],
                        record["snapshots"]["catalog"]["version"], cost["destination"],
                        tuple(cost["exclusions"]), cost["conditions"])


def rubric_observations(row, synthetic):
    entries = array(row["criteria"], "criteria")
    require(len(entries) == len(CRITERIA), "criteria", "expected five criteria")
    evidence = {}
    for entry, (key, label) in zip(entries, CRITERIA):
        check_fields(entry, key, {"key", "label", "status", "rating", "rating_display", "contribution", "display",
                                  "weight_percent", "notes", "checks"})
        require((entry["key"], entry["label"]) == (key, label), key, "criterion order or label changed")
        checks = array(entry["checks"], key)
        expected = RUBRICS.get(key, {})
        require(len(checks) == len(expected), key, "incorrect rubric checks")
        evidence[key] = {}
        for check, (name, description) in zip(checks, expected.items()):
            check_fields(check, name, {"description", "state", "observations"})
            require(check["description"] == description, name, "unsupported rubric description")
            observations = array(check["observations"], name)
            for observation in observations:
                check_fields(observation, name, {"met", "scope", "source"})
                require(type(observation["met"]) is bool, name, "expected a boolean observation")
                check_fields(observation["scope"], name, {"sku", "region", "workload"})
                for value in observation["scope"].values():
                    check_text(value, name)
                source(observation["source"], row["provider"], name, synthetic)
            evidence[key][name] = observations
    return evidence


def validate_record(record):
    # Local import keeps canonical encoding shared with the writer.
    from dss.export import canonical_json

    synthetic = record["evidence_kind"] == "synthetic_functional"
    validate_metadata(record, synthetic)
    workload, weights, budget = validate_inputs(record["inputs"])
    certification = record["inputs"]["required_certification"]
    rows = {}
    alternatives = []
    for row in array(record["alternatives"], "alternatives", nonempty=True):
        check_fields(row, "alternative", {"id", "name", "sku", "region", "provider", "rank", "status", "eligible",
                                          "failures", "unknown_constraints", "budget_status", "capacity_checks",
                                          "certification_evidence", "provisional_reasons", "criteria", "score_exact",
                                          "score_display", "monthly_cost"})
        for key in ("id", "name", "provider", "sku", "region"):
            check_text(row[key], key)
        identifier = row["id"]
        require(re.fullmatch(r"[a-z0-9][a-z0-9_-]*", identifier) and identifier not in rows,
                "alternative", "invalid or duplicate identifier")
        require(synthetic or row["provider"] in SOURCE_DOMAINS, "provider", "unsupported provider")
        rows[identifier] = row
        validate_certificate(row, synthetic)
        estimate = cost_estimate(row, record, synthetic)
        alternative = {"id": identifier, "name": row["name"], "sku": row["sku"], "region": row["region"],
                       "normalized_capacity": capacity(row, workload, synthetic),
                       "certification": row["certification_evidence"], "pricing_scope": record["billing_scope"],
                       "cost_estimate": estimate, "criterion_evidence": rubric_observations(row, synthetic)}
        eligibility = evaluate_eligibility(alternative, budget, certification, workload, estimate,
                                           allow_illustrative=False)
        require(eligibility["eligible"] is row["eligible"] and all(
            eligibility[key] == row[key] for key in ("failures", "unknown_constraints", "budget_status")
        ), identifier, "contradictory eligibility or constraints")
        for actual, expected in zip(row["capacity_checks"], eligibility["capacity_checks"]):
            require(actual["status"] == expected["status"] and
                    decimal(actual["available"], "capacity", optional=True) ==
                    (None if expected["available"] is None else Decimal(str(expected["available"]))),
                    identifier, "capacity is inconsistent with effective quantities")
        alternatives.append({**alternative, **eligibility})

    costs = cost_ratings(alternatives)
    for alternative in alternatives:
        identifier = alternative["id"]
        row = rows[identifier]
        scored = score_evidence(alternative, weights, workload, costs)
        require(canonical_json(row["criteria"]) == canonical_json(scored["contributions"]),
                identifier, "inconsistent criterion evidence, contributions or rounding")
        status = "provisional"
        reasons = []
        if alternative["eligible"] is False:
            status = "excluded"
        elif alternative["eligible"] is True and scored["total"] is not None:
            status = "confirmed"
        else:
            reasons = list(alternative["unknown_constraints"])
            if any(check["status"] != "met" or check["evidence"] != "verified"
                   for check in alternative["capacity_checks"]):
                reasons.append("Capacity evidence is incomplete.")
            if scored["total"] is None:
                reasons.append("One or more positively weighted criteria lack sufficient evidence.")
        require(row["status"] == status and row["provisional_reasons"] == reasons,
                identifier, "contradictory alternative status or reasons")
        total = scored["total"] if status == "confirmed" else None
        display = scored["total_display"] if status == "confirmed" else None
        require(canonical_json(row["score_exact"]) == canonical_json(total) and row["score_display"] == display,
                identifier, "inconsistent exact or displayed score")
        alternative.update(status=status, total=total, contributions=scored["contributions"])
    ranked = rank_evidence(alternatives)
    require(list(rows) == [item["id"] for item in ranked] and all(
        type(rows[item["id"]]["rank"]) is type(item["rank"]) and rows[item["id"]]["rank"] == item["rank"]
        for item in ranked
    ), "ranking", "incorrect order or competition rank")
    result = decision_snapshot(ranked, weights)
    top = [item["id"] for item in result["top"]]
    require(record["outcome"] == result["outcome"] and record["recommendation_ids"] == top
            and record["winner_id"] == (top[0] if len(top) == 1 else None),
            "recommendations", "inconsistent outcome, recommendation set or winner")
    sensitivity = analyze_weights({"weight_fractions": weights, "results": ranked})
    require(canonical_json(record["sensitivity"]) == canonical_json(sensitivity),
            "sensitivity", "inconsistent ranges, endpoints, ranks or switch points")
