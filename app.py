from __future__ import annotations

import json
import os
import time
from functools import lru_cache

from flask import Flask, Response, redirect, render_template, request, url_for

from dss.catalog import load_catalog, load_evidence_alternatives
from dss.data import CERTIFICATION_OPTIONS, CRITERIA, DEFAULT_WEIGHTS
from dss.engine import run_decision
from dss.export import canonical_json, digest, evaluation_record, matches_digest, snapshot_files
from dss.scenarios import ALL_SCENARIOS, SCENARIOS, WORKLOAD_SCENARIOS, run_all_scenarios
from dss.cost_sensitivity import allowance_study, candidate_set_study
from dss.live_pricing import LivePricingError, refresh_live_pricing
from dss.pricing import load_priced_alternatives, load_pricing
from dss.scoring import WEIGHT_TOTAL, WEIGHT_TOTAL_TOLERANCE
from dss.workload import DEFAULT_WORKLOAD_FORM, ESTIMATION_MONTH_HOURS, UNIT_BYTES, WORKLOAD_FIELDS


app = Flask(__name__)
app.secret_key = os.environ.get("CLOUDSELECT_SECRET_KEY") or None
app.config["LIVE_PRICING"] = os.environ.get("CLOUDSELECT_LIVE_PRICING", "1") != "0"


@lru_cache(maxsize=4)
def _cached_live_pricing(catalog_snapshot: bytes, pricing_snapshot: bytes, _refresh_window: int) -> bytes:
    current_window = int(time.time() // 3600)
    if _refresh_window != current_window:
        return _cached_live_pricing(catalog_snapshot, pricing_snapshot, current_window)
    catalog = load_catalog(content=catalog_snapshot)
    book = load_pricing(content=pricing_snapshot)
    return canonical_json(refresh_live_pricing(catalog, book))


def evaluation_pricing():
    catalog, book, fingerprints = snapshot_files()
    if app.config["LIVE_PRICING"]:
        live_book = _cached_live_pricing(
            canonical_json(catalog), canonical_json(book), int(time.time() // 3600),
        )
        book = json.loads(live_book)
        fingerprints = {**fingerprints, "pricing": digest(live_book)}
    return catalog, book, fingerprints


def form_from_request() -> dict:
    is_post = request.method == "POST"
    fields = request.form if is_post else request.args
    form = {
        "max_budget": fields.get("max_budget", "" if is_post else "40"),
        "required_certification": fields.get("required_certification", ""),
        "workload_notes": fields.get("workload_notes", "") if is_post else "",
        "scenario": fields.get("scenario", "custom"),
    }
    has_workload = is_post or any(key in fields for key in DEFAULT_WORKLOAD_FORM)
    for key, default in DEFAULT_WORKLOAD_FORM.items():
        form[key] = fields.get(key, "") if has_workload else default
    for key, _ in CRITERIA:
        form[f"weight_{key}"] = fields.get(f"weight_{key}", str(DEFAULT_WEIGHTS[key]))
    return form


@app.context_processor
def inject_globals():
    return {
        "criteria": CRITERIA,
        "workload_fields": WORKLOAD_FIELDS,
        "workload_units": UNIT_BYTES.keys(),
        "estimation_month_hours": ESTIMATION_MONTH_HOURS,
        "default_weights": DEFAULT_WEIGHTS,
        "certification_options": CERTIFICATION_OPTIONS,
        "weight_total": WEIGHT_TOTAL,
        "weight_total_tolerance": WEIGHT_TOTAL_TOLERANCE,
        "active_page": request.endpoint,
    }


def render_requirements(form: dict, error: str | None = None, status: int = 200):
    return (
        render_template("index.html", form=form, scenarios=ALL_SCENARIOS, error=error),
        status,
    )


@app.route("/", methods=["GET", "POST"])
def home():
    return render_requirements(form_from_request())


@app.route("/compare")
def compare():
    catalog = load_catalog()
    return render_template("compare.html", catalog=catalog, alternatives=load_evidence_alternatives(catalog))


@app.route("/results", methods=["GET", "POST"])
def results():
    form = form_from_request()
    try:
        catalog, book, fingerprints = evaluation_pricing()
        alternatives = load_priced_alternatives(catalog, book)
        decision = run_decision(form, alternatives)
    except LivePricingError as error:
        return render_requirements(form, error=str(error), status=503)
    except ValueError as error:
        # Re-render the form with the user's input intact instead of losing it.
        return render_requirements(form, error=str(error), status=400)
    return render_results(form, alternatives, decision, fingerprints, live_pricing=app.config["LIVE_PRICING"])


@app.post("/evaluation/export")
def export_evaluation():
    form = form_from_request()
    form.pop("workload_notes")
    form.pop("scenario")
    try:
        catalog, book, fingerprints = evaluation_pricing()
        decision = run_decision(form, load_priced_alternatives(catalog, book))
        content = canonical_json(evaluation_record(
            decision, fingerprints=fingerprints, live_pricing=app.config["LIVE_PRICING"],
        ))
    except LivePricingError as error:
        return Response(str(error), status=503, mimetype="text/plain",
                        headers={"Cache-Control": "no-store"})
    except ValueError:
        return Response("Invalid evaluation inputs. Check the workload and weights.", status=400,
                        mimetype="text/plain", headers={"Cache-Control": "no-store"})
    expected = request.form.get("evaluation_digest")
    if expected is not None and not matches_digest(expected, content):
        return render_template("export_conflict.html", form=form), 409, {"Cache-Control": "no-store"}
    return Response(content, mimetype="application/json", headers={
        "Content-Disposition": 'attachment; filename="cloudselect-evaluation-v1.json"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


@app.route("/scenario/<key>")
def scenario(key: str):
    spec = ALL_SCENARIOS.get(key.upper())
    if not spec:
        return redirect(url_for("evaluation"))
    try:
        catalog, book, fingerprints = evaluation_pricing()
        alternatives = load_priced_alternatives(catalog, book)
        form = spec["form"]
        return render_results(
            form, alternatives, run_decision(form, alternatives), fingerprints, spec,
            live_pricing=app.config["LIVE_PRICING"],
        )
    except LivePricingError as error:
        return render_requirements(spec["form"], error=str(error), status=503)


def render_results(form, alternatives, decision, fingerprints, scenario_meta=None, *, live_pricing=False):
    record = evaluation_record(decision, fingerprints=fingerprints, live_pricing=live_pricing)
    return render_template(
        "results.html", form=form, decision=decision, scenario_meta=scenario_meta, live_pricing=live_pricing,
        sensitivity=record["sensitivity"], evaluation_digest=digest(canonical_json(record)),
        candidate_sets=candidate_set_study(decision),
        allowances=allowance_study(form, alternatives, decision),
    )


@app.route("/evaluation")
def evaluation():
    try:
        catalog, book, _ = evaluation_pricing()
        alternatives = load_priced_alternatives(catalog, book)
        scenarios = run_all_scenarios(WORKLOAD_SCENARIOS, alternatives)
        historical = run_all_scenarios(SCENARIOS, alternatives)
    except LivePricingError as error:
        return render_requirements(form_from_request(), error=str(error), status=503)
    return render_template("evaluation.html", scenarios=scenarios, historical=historical)


@app.errorhandler(404)
def not_found(_error):
    return render_template("404.html"), 404


if __name__ == "__main__":
    app.run(
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "0") == "1",
    )
