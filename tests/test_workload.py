import pytest

from app import app
from dss.data import load_illustrative_alternatives
from dss.engine import run_decision
from dss.scenarios import SCENARIOS
from dss.workload import DEFAULT_WORKLOAD_FORM, WORKLOAD_FIELDS, Workload, parse_workload


def test_workload_defaults_and_optional_notes():
    workload = parse_workload(DEFAULT_WORKLOAD_FORM)
    assert workload == Workload(2, 4, 100, "GB", 200, "GB", 730)
    assert workload.monthly_disk_operations is None
    assert parse_workload({**DEFAULT_WORKLOAD_FORM, "workload_notes": "  context "}).notes == "context"


@pytest.mark.parametrize(
    "name",
    [field.name for field in WORKLOAD_FIELDS if not field.optional]
    + [field.unit_field for field in WORKLOAD_FIELDS if field.unit_field],
)
def test_all_workload_quantities_and_units_are_required(name):
    fields = {key: value for key, value in DEFAULT_WORKLOAD_FORM.items() if key != name}
    with pytest.raises(ValueError):
        parse_workload(fields)


@pytest.mark.parametrize("field", WORKLOAD_FIELDS, ids=lambda field: field.name)
def test_numeric_boundaries(field):
    for bound in (field.minimum, field.maximum):
        value = parse_workload({**DEFAULT_WORKLOAD_FORM, field.name: bound})
        assert getattr(value, field.name) == bound
    for invalid in (field.minimum - 0.01, field.maximum + 1):
        with pytest.raises(ValueError, match="between"):
            parse_workload({**DEFAULT_WORKLOAD_FORM, field.name: invalid})


@pytest.mark.parametrize("field", WORKLOAD_FIELDS, ids=lambda field: field.name)
@pytest.mark.parametrize("value", ["nan", "inf", "-Infinity", "1e999"])
def test_non_finite_quantities_are_rejected(field, value):
    with pytest.raises(ValueError, match="finite"):
        parse_workload({**DEFAULT_WORKLOAD_FORM, field.name: value})


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("min_vcpu", "1.5", "whole number"),
        ("storage_unit", "TB", "Choose GB or GiB"),
        ("traffic_unit", "MB/s", "Choose GB or GiB"),
        ("outbound_traffic", "-1", "between"),
        ("monthly_runtime", "0", "between"),
    ],
)
def test_invalid_workload(field, value, message):
    with pytest.raises(ValueError, match=message):
        parse_workload({**DEFAULT_WORKLOAD_FORM, field: value})


def test_zero_traffic_and_actual_calendar_month_runtime():
    workload = parse_workload({
        **DEFAULT_WORKLOAD_FORM, "outbound_traffic": 0, "traffic_unit": "GiB", "monthly_runtime": 744,
    })
    assert (workload.outbound_traffic, workload.traffic_unit, workload.monthly_runtime) == (0, "GiB", 744)


def test_disk_operations_are_optional_nonnegative_whole_numbers():
    assert parse_workload(DEFAULT_WORKLOAD_FORM).monthly_disk_operations is None
    assert parse_workload({**DEFAULT_WORKLOAD_FORM, "monthly_disk_operations": "0"}).monthly_disk_operations == 0
    with pytest.raises(ValueError, match="whole number"):
        parse_workload({**DEFAULT_WORKLOAD_FORM, "monthly_disk_operations": "1.5"})


def capacity_fixture():
    # Synthetic test alternative exercises the verified evidence path without asserting any provider specs.
    return {
        **load_illustrative_alternatives()[0],
        "id": "test_only_capacity",
        "name": "Synthetic capacity fixture",
        "capacity_evidence_status": "verified",
        "capacity_source": "Synthetic test data",
        "capacity_vcpu": "2",
        "capacity_ram_gib": "4",
        "capacity_storage_gib": "100",
    }


@pytest.mark.parametrize(
    ("stricter", "unit"),
    [({"min_vcpu": 3}, "vCPU"), ({"min_ram_gib": 4.1}, "GiB RAM"), ({"storage_capacity": 108}, "GiB storage")],
)
def test_comparable_evidence_changes_eligibility(stricter, unit):
    fixture = capacity_fixture()
    base = run_decision(DEFAULT_WORKLOAD_FORM, [fixture])
    assert base["results"][0]["eligible"] is True
    assert {check["status"] for check in base["results"][0]["capacity_checks"]} == {"met"}
    strict = run_decision({**DEFAULT_WORKLOAD_FORM, **stricter}, [fixture])
    assert strict["winner"] is None
    outcome = strict["results"][0]
    assert outcome["eligible"] is False
    assert any(check["status"] == "unmet" and check["unit"] == unit for check in outcome["capacity_checks"])


def test_storage_unit_conversion_at_capacity_boundary():
    form = {**DEFAULT_WORKLOAD_FORM, "storage_capacity": "107.3741824"}
    assert run_decision(form, [capacity_fixture()])["results"][0]["eligible"] is True
    form["storage_unit"] = "GiB"
    assert run_decision(form, [capacity_fixture()])["winner"] is None


@pytest.mark.parametrize("missing", ["capacity_ram_gib", "capacity_source", "capacity_evidence_status"])
def test_missing_evidence_is_provisional(missing):
    fixture = capacity_fixture()
    fixture.pop(missing)
    outcome = run_decision(DEFAULT_WORKLOAD_FORM, [fixture])["results"][0]
    assert outcome["eligible"] is None
    assert any(check["status"] == "unknown" for check in outcome["capacity_checks"])


def test_confirmed_fit_ranks_ahead_of_provisional_options():
    fixture = capacity_fixture()
    fixture["cost_score"] = 1
    provisional = load_illustrative_alternatives()[-1]
    result = run_decision(DEFAULT_WORKLOAD_FORM, [provisional, fixture], mode="illustrative")
    assert [row["eligible"] for row in result["results"]] == [True, None]
    assert result["winner"]["total"] < result["results"][1]["total"]


def test_illustrative_evidence_cannot_confirm_eligibility():
    fixture = {**capacity_fixture(), "capacity_evidence_status": "illustrative"}
    outcome = run_decision(DEFAULT_WORKLOAD_FORM, [fixture])["results"][0]
    assert outcome["eligible"] is None
    assert {check["evidence"] for check in outcome["capacity_checks"]} == {"illustrative"}


@pytest.mark.parametrize("key", SCENARIOS)
def test_presets_explicitly_supply_the_baseline_workload(key):
    form = SCENARIOS[key]["form"]
    assert all(form[name] == value for name, value in DEFAULT_WORKLOAD_FORM.items())
    result = run_decision(form, load_illustrative_alternatives(), mode="illustrative")
    assert result["inputs"]["workload"].monthly_runtime == 730
    assert result["winner"]["eligible"] is None
    assert {check["status"] for check in result["winner"]["capacity_checks"]} == {"unknown"}


def test_missing_fields_fail_server_validation():
    with app.test_client() as client:
        for response in (
            client.post("/results", data={}),
            client.get("/results", query_string={"min_vcpu": 2}),
        ):
            assert response.status_code == 400
            assert b"is empty. Enter a number." in response.data
        assert client.get("/results").status_code == 200


def test_results_show_workload_and_edit_repopulates_custom_values():
    fields = {
        **DEFAULT_WORKLOAD_FORM,
        "min_vcpu": "2",
        "min_ram_gib": "4",
        "storage_capacity": "50",
        "storage_unit": "GiB",
        "outbound_traffic": "0",
        "monthly_runtime": "744",
        "workload_notes": "synthetic note",
    }
    with app.test_client() as client:
        result = client.post("/results", data=fields)
        assert result.status_code == 200
        assert b"<dt>Minimum vCPU</dt><dd>2</dd>" in result.data
        assert b"50.0 GiB" in result.data
        assert b"0.0 GB" in result.data
        assert b"744.0 hours" in result.data
        assert b"No defensible recommendation" in result.data
        assert b"Requirement satisfied" in result.data
        assert b"Best match for these weights" not in result.data
        assert b'name="storage_unit" value="GiB"' in result.data

        edited = client.post("/", data=fields)
        assert edited.status_code == 200
        assert b'<option value="GiB" selected>' in edited.data
        assert b'value="744" data-workload-field required' in edited.data
        assert b">synthetic note</textarea>" in edited.data
