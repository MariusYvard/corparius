"""Deterministic business acceptance against a pinned synthetic dataset."""

from __future__ import annotations

import json
from importlib.resources import files
from tempfile import TemporaryDirectory

from ..kernel.workflow import fingerprint
from ..store import Store
from . import workflow_catalogue, workflows


def run() -> dict:
    corpus = json.loads(
        files("corparius").joinpath("workflow-evaluation-v1.json").read_text(encoding="utf-8")
    )
    checks = []
    with TemporaryDirectory(prefix="corparius-eval-") as directory, Store(directory) as store:
        for case in corpus["cases"]:
            checks.append({"id": case["id"], "passed": _execute(store, case)})
    passed = sum(check["passed"] for check in checks)
    return {
        "suite": corpus["version"],
        "corpus_sha256": fingerprint(corpus),
        "mode": "workflow-fixture",
        "status": "passed" if passed >= corpus["minimum_passed"] else "failed",
        "minimum_passed": corpus["minimum_passed"],
        "checks": checks,
        "provider": "fixture",
        "model": None,
        "tokens": None,
    }


def _execute(store: Store, case: dict) -> bool:
    workflow = workflow_catalogue.definition(case["workflow"], case["version"])
    source = workflows.save_source(store, "fixture", case["id"], case["source"])
    item = workflows.start(store, "fixture", workflow, {}, source_id=source["id"])
    review = workflows.advance(store, "fixture", item["id"], item["version"], workflow)
    if review is None or review["state"] != "review":
        return False
    output = review["steps"][-1]
    result = workflows.decide(
        store, "fixture", item["id"], review["version"], case["decision"], output["output_sha256"]
    )
    if result is None:
        return False
    if result["state"] == "ready":
        result = workflows.advance(store, "fixture", item["id"], result["version"], workflow)
    if result is None or result["state"] != case["expected_state"]:
        return False
    if "expected_draft" in case and output["output"]["draft"] != case["expected_draft"]:
        return False
    return result["inputs"]["source"] == case["source"]
