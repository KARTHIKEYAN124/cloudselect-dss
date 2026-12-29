import json
from decimal import Decimal

import pytest

from app import app
from dss.catalog import load_catalog
from dss.costing import convert_quantity, estimate_monthly_cost
from dss.engine import run_decision
from dss.pricing import load_priced_alternatives, load_pricing
from dss.workload import DEFAULT_WORKLOAD_FORM, parse_workload


def estimate(provider, **fields):
    alternative = load_priced_alternatives()[provider]
    return estimate_monthly_cost(parse_workload({**DEFAULT_WORKLOAD_FORM, **fields}), alternative)


def line(estimate, name):
    return next(row for row in estimate.lines if row.component == name)


@pytest.mark.parametrize(("key", "different"), [("region", "us-central1"), ("sku", "e2-standard-2"), ("provider", "Amazon Web Services")])
def test_unmatched_component_profile_is_never_substituted(key, different):
    book = load_pricing()
    book["profiles"][2][key] = different
    row = load_priced_alternatives(book=book)[2]
    result = estimate_monthly_cost(parse_workload(DEFAULT_WORKLOAD_FORM), row)
    assert row["pricing_profile"] is None
    assert result.total is None and result.partial_subtotal is None
    assert all(item.status == "unavailable" for item in result.lines)


@pytest.mark.parametrize(
    ("key", "different"),
    [("operating_system", "Windows"), ("purchase_model", "Spot"), ("capacity_catalog_version", "other")],
)
def test_catalog_comparison_must_match_pricing_scope(key, different):
    book = load_pricing()
    book[key] = different
    assert all(row["pricing_profile"] is None for row in load_priced_alternatives(load_catalog(), book))


def test_pricing_validator_rejects_out_of_order_tiers(tmp_path):
    book = load_pricing()
    book["profiles"][2]["egress"]["tiers"][1]["up_to"] = "500"
    path = tmp_path / "pricing.json"
    path.write_text(json.dumps(book))
    with pytest.raises(ValueError, match="increasing tier"):
        load_pricing(path)


@pytest.mark.parametrize("rate", ["NaN", "Infinity", "-1", 0.1])
def test_pricing_validator_rejects_invalid_rates(tmp_path, rate):
    book = load_pricing()
    book["profiles"][1]["compute"]["rate"] = rate
    path = tmp_path / "pricing.json"
    path.write_text(json.dumps(book))
    with pytest.raises(ValueError):
        load_pricing(path)


def test_gcp_baseline_matches_manual_calculation():
    cost = estimate(2)
    assert cost.complete and cost.partial_subtotal is None
    assert line(cost, "Compute").amount == Decimal("26.90614290")
    assert line(cost, "Data disk").amount == Decimal("9.40")
    assert line(cost, "Boot disk").amount == Decimal("3.20")
    assert cost.total == Decimal("61.86")


def test_changing_runtime_only_changes_compute_for_a_retained_disk():
    original = estimate(2)
    shorter = estimate(2, monthly_runtime="365")
    assert line(shorter, "Compute").amount == line(original, "Compute").amount / 2
    assert line(shorter, "Data disk") == line(original, "Data disk")
    assert line(shorter, "Boot disk") == line(original, "Boot disk")
    assert shorter.total == Decimal("48.40")


def test_storage_size_and_fixed_boot_are_billed_separately():
    gcp = estimate(2, storage_capacity="32", storage_unit="GB")
    azure = estimate(1, storage_capacity="32", storage_unit="GiB")
    assert line(gcp, "Data disk").quantity == 30
    assert line(gcp, "Boot disk").quantity == 32
    assert line(azure, "Data disk").rate == Decimal("2.40")
    assert line(azure, "Boot disk").rate == Decimal("2.40")
    assert line(estimate(1, storage_capacity="32.01", storage_unit="GiB"), "Data disk").rate == Decimal("4.80")


def test_gcp_minimum_data_disk_and_configuration_limit():
    assert line(estimate(2, storage_capacity="1"), "Data disk").quantity == 10
    oversized = estimate(2, storage_capacity="129", storage_unit="GiB")
    assert not oversized.complete
    assert line(oversized, "Data disk").amount is None
    assert line(oversized, "Boot disk").amount == Decimal("3.20")


@pytest.mark.parametrize("provider", [0, 1, 2])
def test_zero_traffic_has_no_charge(provider):
    cost = estimate(provider, outbound_traffic="0")
    egress = line(cost, "Internet egress")
    assert egress.status == "no_usage" and egress.amount == 0


def test_azure_allowance_and_paid_tier_boundary():
    cost = estimate(1, outbound_traffic="10101", traffic_unit="GB")
    egress = [row for row in cost.lines if row.component.startswith("Internet egress")]
    assert [(row.quantity, row.rate) for row in egress] == [
        (Decimal(100), Decimal(0)), (Decimal(10000), Decimal("0.087")), (Decimal(1), Decimal("0.083")),
    ]


def test_gcp_egress_uses_binary_tier_boundaries():
    cost = estimate(2, outbound_traffic="1025", traffic_unit="GiB")
    assert line(cost, "Internet egress · 0–1024 GiB").amount == Decimal("122.88")
    assert line(cost, "Internet egress · 1024–10240 GiB").amount == Decimal("0.11")


def test_unpublished_egress_tier_leaves_subtotal_incomplete():
    cost = estimate(1, outbound_traffic="500001", traffic_unit="GB")
    assert line(cost, "Internet egress beyond published tiers").quantity == Decimal(1)
    assert cost.total is None


def test_storage_and_egress_decimal_conversion():
    assert convert_quantity(1.073741824, "GB", "GiB") == Decimal(1)
    assert convert_quantity(1, "GiB", "GB") == Decimal("1.073741824")


def test_aws_baseline_matches_regional_gp3_rate_and_manual_calculation():
    aws = estimate(0)
    assert aws.complete and aws.total == Decimal("52.14")
    assert line(aws, "Data disk").amount == Decimal("8.272")
    assert line(aws, "Boot disk").amount == Decimal("2.816")
    assert "TXACT7E3PV6ZX2NM" in line(aws, "Boot disk").source["scope"]


def test_unknown_disk_rates_and_unknown_operations_are_not_zero():
    book = load_pricing()
    book["profiles"][0]["disk"]["capacity_rate"]["rate"] = None
    alternative = load_priced_alternatives(book=book)[0]
    aws = estimate_monthly_cost(parse_workload(DEFAULT_WORKLOAD_FORM), alternative)
    assert aws.total is None and aws.partial_subtotal == Decimal("41.05")
    assert line(aws, "Data disk").rate is None and line(aws, "Boot disk").amount is None
    azure = estimate(1)
    assert azure.total is None and azure.partial_subtotal == Decimal("55.74")
    assert line(azure, "Standard SSD boot and data operations").amount is None


def test_supplied_disk_operations_are_included_in_azure_monthly_cost():
    azure = estimate(1, monthly_disk_operations="25000")
    operations = line(azure, "Standard SSD boot and data operations")
    assert operations.quantity == Decimal("2.5")
    assert operations.rate == Decimal("0.002")
    assert operations.amount == Decimal("0.0050")
    assert azure.complete and azure.total == Decimal("55.75")


@pytest.mark.parametrize(("cap", "eligible"), [("61.85", False), ("61.86", True), ("61.87", True)])
def test_complete_scoped_budget_and_equality(cap, eligible):
    alternative = load_priced_alternatives()[2]
    result = run_decision({**DEFAULT_WORKLOAD_FORM, "max_budget": cap}, [alternative])["results"][0]
    assert result["eligible"] is eligible
    assert not result["unknown_constraints"]


@pytest.mark.parametrize(("cap", "eligible"), [("55.73", False), ("55.74", None), ("100", None)])
def test_partial_subtotal_can_exceed_budget_but_cannot_confirm_it(cap, eligible):
    alternative = load_priced_alternatives()[1]
    result = run_decision({**DEFAULT_WORKLOAD_FORM, "max_budget": cap}, [alternative])["results"][0]
    assert result["eligible"] is eligible
    if eligible is False:
        assert "Known monthly charges alone" in result["failures"][0]
    else:
        assert "Budget fit is unknown" in result["unknown_constraints"][0]


def test_complete_cost_does_not_verify_certification():
    result = run_decision({**DEFAULT_WORKLOAD_FORM, "max_budget": "100", "required_certification": "PCI DSS"})
    gcp = next(row for row in result["results"] if row["id"] == "gcp_e2_medium")
    assert gcp["cost_estimate"].complete and gcp["eligible"] is None
    assert gcp["unknown_constraints"] == ["Evidence of deployment compliance with PCI DSS is unavailable."]


def test_flask_cost_breakdown_displays_complete_and_partial_values():
    with app.test_client() as client:
        response = client.post("/results", data={**DEFAULT_WORKLOAD_FORM, "max_budget": "80"})
    assert response.status_code == 200
    assert b"Monthly cost breakdown" in response.data
    assert b"USD 61.86 estimated" in response.data
    assert b"USD 55.74 partial subtotal" in response.data
    assert b"Monthly total unavailable" in response.data
    assert b"USD/GiB-month" in response.data
    assert b"prices.azure.com" in response.data
    assert b"2026-12-11" in response.data
    assert b"Excluded from this scope" in response.data
