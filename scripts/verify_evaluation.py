"""Recompute an export with the installed or approved Phase 8 software and data."""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from dss.data import ROOT
from dss.engine import run_decision
from dss.export import canonical_json, evaluation_record, read_evaluation, snapshot_files, software_revision
from dss.export_validation import input_form
from dss.pricing import load_priced_alternatives
from scripts.academic_evaluation import synthetic_demo

PHASE_8 = "615841e320b68bd17fed083ac34600e3e10b9075"
# This runner is invoked only from the fixed, reviewed archive. Export content
# supplies input data through stdin, never a path, revision, or executable code.
ARCHIVE_RUNNER = """
import json
import os
import sys
import hashlib
sys.path.insert(0, os.getcwd())
from dss.export import canonical_json, evaluation_record, software_revision
from dss.engine import run_decision
from dss.catalog import CATALOG_FILE
from dss.pricing import PRICING_FILE
from scripts.academic_evaluation import synthetic_demo
record = json.load(sys.stdin)
if software_revision() != record["software_sha256"]:
    sys.exit(3)
if record["evidence_kind"] == "synthetic_functional":
    records = [evaluation_record(decision, synthetic=True) for decision in synthetic_demo()]
    for candidate in records:
        if json.loads(canonical_json(candidate))["inputs"] == record["inputs"]:
            sys.stdout.buffer.write(canonical_json(candidate))
            sys.exit(0)
    sys.exit(3)
for key, path in (("catalog", CATALOG_FILE), ("pricing", PRICING_FILE)):
    if hashlib.sha256(path.read_bytes()).hexdigest() != record["snapshots"][key]["file_sha256"]:
        sys.exit(3)
inputs = record["inputs"]
form = dict(inputs["workload"], max_budget=inputs["max_budget_usd"] or "",
            required_certification=inputs["required_certification"] or "")
form.update({f"weight_{key}": value for key, value in inputs["original_weights_percent"].items()})
sys.stdout.buffer.write(canonical_json(evaluation_record(run_decision(form))))
"""


def installed_candidate(record):
    if record["software_sha256"] != software_revision():
        return None
    if record["evidence_kind"] == "synthetic_functional":
        for decision in synthetic_demo():
            expected = evaluation_record(decision, synthetic=True)
            if canonical_json(expected["inputs"]) == canonical_json(record["inputs"]):
                return canonical_json(expected)
        return None
    catalog, book, fingerprints = snapshot_files()
    if any(record["snapshots"][key]["file_sha256"] != digest for key, digest in fingerprints.items()):
        return None
    decision = run_decision(input_form(record["inputs"]), load_priced_alternatives(catalog, book))
    return canonical_json(evaluation_record(decision, fingerprints=fingerprints))


def archived_candidate(content):
    with tempfile.TemporaryDirectory() as directory:
        archive = subprocess.run(["git", "archive", PHASE_8], cwd=ROOT, capture_output=True, timeout=20)
        if archive.returncode:
            return None
        subprocess.run(["tar", "-xf", "-"], cwd=directory, input=archive.stdout, check=True, timeout=20)
        result = subprocess.run([sys.executable, "-I", "-c", ARCHIVE_RUNNER], cwd=directory, input=content,
                                capture_output=True, timeout=20)
    return result.stdout if result.returncode == 0 else None


def verify(content: bytes, *, historical=True) -> str:
    """Return verified, mismatch, invalid or unavailable. No provider claims are authenticated."""
    try:
        record = read_evaluation(content)
    except (ValueError, RecursionError):
        return "invalid"
    if record.get("pricing_mode") == "live_non_replayable":
        return "unavailable"
    try:
        recomputed = installed_candidate(record)
        if recomputed is None and historical:
            recomputed = archived_candidate(content)
    except (OSError, ValueError, subprocess.SubprocessError):
        return "unavailable"
    if recomputed is None:
        return "unavailable"
    return "verified" if recomputed == content else "mismatch"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    args = parser.parse_args()
    outcome = verify(args.export.read_bytes())
    print({
        "verified": "Verified by independent recomputation from the matching local revision and data.",
        "invalid": "Rejected by v1 schema or canonical/input digest validation.",
        "mismatch": "Rejected because recomputed results differ.",
        "unavailable": "Cannot independently verify. The matching software, snapshots or fixture are unavailable.",
    }[outcome])
    return {"verified": 0, "invalid": 1, "mismatch": 1, "unavailable": 3}[outcome]


if __name__ == "__main__":
    sys.exit(main())
