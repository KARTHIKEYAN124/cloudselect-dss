import re

import pytest

import app as app_module
from app import app
from dss.data import DEFAULT_WEIGHTS
from dss.export import read_evaluation
from dss.live_pricing import LivePricingError
from dss.workload import DEFAULT_WORKLOAD_FORM


@pytest.fixture()
def client():
    app.config["TESTING"] = True
    return app.test_client()


def valid_form(**overrides):
    form = {f"weight_{key}": str(value) for key, value in DEFAULT_WEIGHTS.items()}
    form.update(DEFAULT_WORKLOAD_FORM)
    form.update({"max_budget": "40", "required_certification": "", "workload_notes": "test"})
    form.update(overrides)
    return form


@pytest.mark.parametrize("path", ["/", "/compare", "/evaluation", "/scenario/A", "/scenario/b"])
def test_pages_render(client, path):
    assert client.get(path).status_code == 200


def test_results_ranks_with_valid_input(client):
    response = client.post("/results", data=valid_form(max_budget="80"))
    assert response.status_code == 200
    assert b"No defensible recommendation" in response.data


def test_invalid_weights_keep_user_input(client):
    response = client.post("/results", data=valid_form(weight_cost="50", workload_notes="keep me"))
    assert response.status_code == 400
    assert b"Weights must sum to 100%" in response.data
    assert b"keep me" in response.data


def test_non_numeric_weight_gives_clear_error(client):
    response = client.post("/results", data=valid_form(weight_ease="abc"))
    assert response.status_code == 400
    assert b"must be a number" in response.data


def test_no_eligible_alternative_message(client):
    response = client.post("/results", data=valid_form(
        min_vcpu="3",
        weight_cost="100",
        weight_security="0",
        weight_scalability="0",
        weight_performance="0",
        weight_ease="0",
    ))
    assert b"No alternative meets your hard rules" in response.data
    assert b"Best-effort option" in response.data
    assert b"AWS EC2 t3.medium" in response.data
    assert b"3 vCPU required" in response.data


def test_best_effort_reports_known_subtotal_for_oversized_storage(client):
    response = client.post("/results", data=valid_form(
        storage_capacity="200",
        weight_cost="100",
        weight_security="0",
        weight_scalability="0",
        weight_performance="0",
        weight_ease="0",
    ))
    assert response.status_code == 200
    assert b"Best-effort option" in response.data
    assert b"Known cost subtotal" in response.data
    assert b"missing charges may change the ordering" in response.data


def test_unknown_page_is_404(client):
    assert client.get("/nope").status_code == 404


def test_live_pricing_failure_is_surfaced_without_using_snapshot_rates(client, monkeypatch):
    app.config["LIVE_PRICING"] = True

    def fail(_catalog, _book):
        raise LivePricingError("AWS pricing is unavailable: local read-only profile is not configured.")

    monkeypatch.setattr("app.refresh_live_pricing", fail)
    response = client.post("/results", data=valid_form())
    assert response.status_code == 503
    assert b"local read-only profile is not configured" in response.data


def test_live_quote_is_cached_for_page_export_and_marked_non_replayable(client, monkeypatch):
    app.config["LIVE_PRICING"] = True
    app_module._cached_live_pricing.cache_clear()
    calls = []

    def refresh(catalog, book):
        calls.append(True)
        return book

    monkeypatch.setattr("app.refresh_live_pricing", refresh)
    form = valid_form(max_budget="80")
    page = client.post("/results", data=form)
    evaluation_digest = re.search(
        rb'name="evaluation_digest" value="([a-f0-9]{64})"', page.data
    ).group(1).decode()
    exported = client.post(
        "/evaluation/export", data={**form, "evaluation_digest": evaluation_digest},
    )

    assert page.status_code == exported.status_code == 200
    assert len(calls) == 1
    assert read_evaluation(exported.data)["pricing_mode"] == "live_non_replayable"
