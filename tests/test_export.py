import base64
import hashlib
from decimal import Decimal
from fractions import Fraction
from urllib.parse import quote

import pytest

from app import app
from dss.engine import run_decision
from dss.export import canonical_json, evaluation_record, read_evaluation
from dss.pricing import load_priced_alternatives
from dss.scenarios import WORKLOAD_SCENARIOS
from dss.workload import DEFAULT_WORKLOAD_FORM
from scripts.verify_evaluation import verify
from test_mcda import FORM, synthetic


def body(form, alternatives=None):
    return canonical_json(evaluation_record(run_decision(form, alternatives), synthetic=alternatives is not None))


def test_byte_identity_and_order_are_independent_of_mapping_and_candidate_input_order():
    form = WORKLOAD_SCENARIOS["D"]["form"]
    alternatives = load_priced_alternatives()
    assert body(form) == body(dict(reversed(list(form.items()))))
    assert body(form, alternatives) == body(form, list(reversed(alternatives)))
    assert body(form).endswith(b"\n")


def test_export_exact_numbers_and_evidence_round_trip():
    record = read_evaluation(body(WORKLOAD_SCENARIOS["D"]["form"]))
    inputs = record["inputs"]
    assert Fraction(inputs["normalized_weights"]["cost"]) == Fraction(1, 2)
    assert sum(map(Fraction, inputs["normalized_weights"].values())) == 1
    assert Decimal(inputs["original_weights_percent"]["cost"]) == 50
    assert Decimal(inputs["workload"]["storage_capacity"]) == 25
    aws, azure, _ = record["alternatives"]
    assert Decimal(aws["monthly_cost"]["total"]) == Decimal("12.22")
    assert azure["monthly_cost"]["total"] is None
    assert azure["monthly_cost"]["partial_subtotal"] == "12.48"
    assert any(line["amount"] is None for line in azure["monthly_cost"]["lines"])
    assert aws["score_exact"] is None and aws["criteria"][1]["status"] == "unknown"
    assert record["snapshots"]["pricing"]["file_sha256"]
    assert record["inputs_sha256"] == hashlib.sha256(canonical_json(inputs)).hexdigest()


def test_export_preserves_supplied_disk_operation_quantity():
    record = read_evaluation(body({**DEFAULT_WORKLOAD_FORM, "monthly_disk_operations": "25000"}))
    assert record["inputs"]["workload"]["monthly_disk_operations"] == 25000
    azure = next(row for row in record["alternatives"] if row["id"] == "azure_b2s")
    assert azure["monthly_cost"]["complete"]
    assert azure["monthly_cost"]["total"] == "55.75"


def test_unsupplied_disk_operations_do_not_change_the_v1_workload_shape():
    record = read_evaluation(body(DEFAULT_WORKLOAD_FORM))
    assert "monthly_disk_operations" not in record["inputs"]["workload"]


def test_live_pricing_exports_are_explicitly_non_replayable():
    record = evaluation_record(run_decision(DEFAULT_WORKLOAD_FORM), live_pricing=True)
    content = canonical_json(record)
    assert read_evaluation(content)["pricing_mode"] == "live_non_replayable"
    assert verify(content, historical=False) == "unavailable"


def test_export_privacy_and_generic_errors():
    marker = "PHASE8 private ~<& academic strategy"
    form = WORKLOAD_SCENARIOS["D"]["form"]
    with app.test_client() as client:
        clean = client.post("/evaluation/export", data=form)
        private = client.post("/evaluation/export", data={**form, "workload_notes": marker, "scenario": marker})
        bad = client.post("/evaluation/export", data={**form, "min_vcpu": marker, "workload_notes": marker})
        assert client.get("/evaluation/export").status_code == 405
    assert private.status_code == 200 and private.data == clean.data
    assert private.mimetype == "application/json"
    assert private.headers["Content-Disposition"] == 'attachment; filename="cloudselect-evaluation-v1.json"'
    assert private.headers["Cache-Control"] == "no-store"
    assert private.headers["X-Content-Type-Options"] == "nosniff"
    assert bad.status_code == 400
    for secret in (marker.encode(), quote(marker).encode(), base64.b64encode(marker.encode())):
        assert secret not in private.data and secret not in bad.data


def test_synthetic_tie_and_exact_intervals():
    form = {**FORM, "weight_cost": 50, "weight_security": 50, "weight_performance": 0,
            "weight_ease": 0, "weight_scalability": 0}
    left, right = synthetic("a", "0.01", checks_met=0), synthetic("b", "0.02", checks_met=4)
    record = read_evaluation(body(form, [left, right]))
    assert record["outcome"] == "tie" and record["winner_id"] is None
    assert record["recommendation_ids"] == ["a", "b"]
    assert {row["score_exact"] for row in record["alternatives"]} == {"3/1"}
    first = record["sensitivity"][0]
    assert first["switch_points"] == ["1/2"]
    assert [(row["lower"], row["upper"], row["closed_start"], row["closed_end"])
            for row in first["ranges"]] == [
                ("0/1", "1/2", True, False), ("1/2", "1/2", True, True), ("1/2", "1/1", False, True),
            ]
    assert record["evidence_kind"] == "synthetic_functional"


def test_conflicting_observations_and_unresolved_certification_survive_export():
    item = synthetic("a", "0.01")
    checks = item["criterion_evidence"]["security"]
    choices = next(iter(checks.values()))
    choices.append({**choices[0], "met": not choices[0]["met"]})
    record = read_evaluation(body({**FORM, "required_certification": "PCI DSS"}, [item]))
    row = record["alternatives"][0]
    security = row["criteria"][1]
    assert security["status"] == "conflicting" and security["rating"] is None
    assert any(check["state"] == "conflicting" for check in security["checks"])
    assert row["certification_evidence"]["status"] == "unavailable"
    assert row["status"] == "provisional" and row["score_exact"] is None


def test_offline_reader_rejects_bad_schema_noncanonical_bytes_and_digest_changes():
    content = body({**DEFAULT_WORKLOAD_FORM, "max_budget": "40"})
    record = read_evaluation(content)
    with pytest.raises(ValueError, match="canonical"):
        read_evaluation(b" " + content)
    with pytest.raises(ValueError, match="Unsupported"):
        read_evaluation(canonical_json({**record, "schema": "cloudselect.evaluation/2"}))
    record["inputs"]["max_budget_usd"] = "900"
    with pytest.raises(ValueError, match="digest"):
        read_evaluation(canonical_json(record))
