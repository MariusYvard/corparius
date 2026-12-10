import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from corparius.app import workflow_catalogue, workflows
from corparius.app.errors import Refused
from corparius.kernel.workflow import Step, Workflow
from corparius.store import Store

from . import test_company_api
from .test_webui import _call

server = test_company_api.server


@pytest.mark.parametrize(
    ("name", "source"),
    [("complaint", {"reference": "A-104"}), ("quote-review", {"total_cents": 40000})],
)
def test_workflow_pins_source_and_resumes_after_reopening(tmp_path, name, source):
    plan = workflow_catalogue.definition(name, 1)
    original = dict(source)
    with Store(str(tmp_path)) as store:
        first = workflows.start(store, "alpha", plan, {"source": source}, "submit")
        assert workflows.start(store, "alpha", plan, {"source": source}, "submit") == first
        review = workflows.advance(store, "alpha", first["id"], 1, plan)
    source["version"] = 2
    with Store(str(tmp_path)) as store:
        assert workflows.read(store, "alpha", first["id"])["inputs"] == {"source": original}
        assert workflows.advance(store, "alpha", first["id"], 2, plan) is None
        assert workflows.decide(store, "alpha", first["id"], 2, "approve", "wrong") is None
        digest = review["steps"][0]["output_sha256"]
        approved = workflows.decide(store, "alpha", first["id"], 2, "approve", digest)
        assert approved["state"] == "ready"
        final = workflows.advance(store, "alpha", first["id"], 3, plan)
        assert final["state"] == "completed"
        assert (
            final["steps"][-1]["output"]["handoff"]["reviewed"]
            == review["steps"][0]["output"]["draft"]
        )
        assert final["steps"][0]["decision"]["action"] == "approve"
        assert workflows.advance(store, "alpha", first["id"], 4, plan) is None
        with pytest.raises(Refused, match="unavailable"):
            workflows.read(store, "beta", first["id"])


def test_failed_contract_keeps_checkpoint_and_new_plan_cannot_replace_pinned_plan(tmp_path):
    step = Step("draft", lambda _values: {}, ("source",), ("output",))
    plan = Workflow("fixture", 1, ("source",), (step,))
    next_plan = Workflow("fixture", 2, ("source",), (step,))
    with Store(str(tmp_path)) as store:
        run = workflows.start(store, "alpha", plan, {"source": 1}, "once")
        with pytest.raises(Refused, match="contract"):
            workflows.advance(store, "alpha", run["id"], 1, plan)
        with pytest.raises(Refused, match="pinned"):
            workflows.advance(store, "alpha", run["id"], 1, next_plan)
        with pytest.raises(Refused, match="request key"):
            workflows.start(store, "alpha", plan, {"source": 2}, "once")
        assert workflows.read(store, "alpha", run["id"]) == run


def test_competing_decisions_publish_one_checkpoint(tmp_path):
    plan = workflow_catalogue.definition("complaint", 1)
    with Store(str(tmp_path)) as store:
        run = workflows.start(store, "alpha", plan, {"source": {"reference": "A-104"}})
        review = workflows.advance(store, "alpha", run["id"], 1, plan)
    digest = review["steps"][0]["output_sha256"]

    def decide(action):
        with Store(str(tmp_path)) as store:
            return workflows.decide(store, "alpha", run["id"], 2, action, digest)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(decide, ["approve", "reject"]))
    assert sum(result is not None for result in results) == 1


def test_company_workflow_api(server):
    endpoint = "/api/v1/workflows"
    status, catalogue = _call(server, "GET", f"{endpoint}?company=acme")
    assert status == 200
    assert {plan["name"] for plan in catalogue["definitions"]} >= {
        "complaint",
        "quote-review",
        "portfolio-case",
    }
    status, started = _call(
        server,
        "POST",
        endpoint,
        {
            "company": "acme",
            "action": "start",
            "version": 1,
            "name": "quote-review",
            "inputs": {"source": {"total_cents": 40000}},
        },
        {"Idempotency-Key": "quote-42"},
    )
    assert status == 200
    run_id = started["run"]["id"]
    status, reviewing = _call(
        server,
        "POST",
        endpoint,
        {"company": "acme", "action": "advance", "id": run_id, "version": 1},
    )
    assert status == 200 and reviewing["run"]["state"] == "review"
    status, _response = _call(
        server,
        "POST",
        endpoint,
        {
            "company": "acme",
            "action": "approve",
            "id": run_id,
            "version": 2,
            "output_sha256": "wrong",
        },
    )
    assert status == 409
    status, persisted = _call(server, "GET", f"{endpoint}?company=acme&id={run_id}")
    assert status == 200 and persisted == reviewing


def test_workflow_recovers_recipient_after_the_process_stops(tmp_path):
    plan = workflow_catalogue.definition("complaint", 1)
    with Store(str(tmp_path)) as store:
        source = workflows.save_source(store, "alpha", "parcel", {"reference": "A-104"})
        run = workflows.start(store, "alpha", plan, {}, source_id=source["id"])
        review = workflows.advance(store, "alpha", run["id"], 1, plan)
        workflows.save_source(store, "alpha", "parcel", {"reference": "A-105"})
        digest = review["steps"][0]["output_sha256"]
        approved = workflows.decide(store, "alpha", run["id"], 2, "approve", digest)

    script = """
import os
import sys
from corparius.app import workflow_catalogue, workflows
from corparius.store import Store

with Store(sys.argv[1]) as store:
    workflows.advance(store, "alpha", sys.argv[2], 3, workflow_catalogue.definition("complaint", 1),
                      after_acceptance=lambda: os._exit(73))
"""
    proc = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), run["id"]],
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode == 73, proc.stderr.decode(errors="replace")
    with Store(str(tmp_path)) as store:
        assert workflows.read(store, "alpha", run["id"]) == approved
        before_replay = store.list_jobs(kind=workflows.DELIVERY)
        recovered = workflows.advance(store, "alpha", run["id"], 3, plan)
        assert recovered["state"] == "completed"
        assert recovered["steps"][0] == approved["steps"][0]
        assert recovered["source_ref"]["id"] == source["id"]
        assert recovered["steps"][-1]["delivery"]["recovered"] is True
        assert store.list_jobs(kind=workflows.DELIVERY) == before_replay
        assert len(before_replay) == 1
