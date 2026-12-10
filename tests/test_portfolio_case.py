import json
import subprocess
import sys
from pathlib import Path

import pytest

from corparius.app import portfolio
from corparius.cli import build_parser, operate
from corparius.sdk import WorkflowClient, WorkflowClientError, WorkflowEvent, fingerprint

from . import test_company_api

server = test_company_api.server


def test_portfolio_sdk_and_cli_share_a_workflow_receipt(server, monkeypatch, capsys):
    monkeypatch.setenv("CORP_UI_TOKEN", "test-installation-token")
    state = server.RequestHandlerClass.state
    store = state.store()
    operator = store.pair_workflow_client("Intake", "acme", "operator")
    reviewer = store.pair_workflow_client("Reviewer", "acme", "reviewer")
    url = f"http://127.0.0.1:{server.server_port}"
    client = WorkflowClient(url, operator["token"])
    validator = WorkflowClient(url, reviewer["token"])
    event = WorkflowEvent("case-form", "case-one", portfolio.fixture())
    run = client.receive_event("acme", "portfolio-case", 1, event)
    triage = client.advance(run)
    review = client.advance(triage)
    handoff = review["steps"][1]["handoffs"][0]
    assert handoff["from_agent"] == "intake"
    assert handoff["artifact_sha256"] == fingerprint(triage["steps"][0]["output"]["case_reference"])
    with pytest.raises(WorkflowClientError) as forbidden:
        client.decide(review, "approve")
    assert forbidden.value.status == 403
    approved = validator.decide(review, "approve")
    assert approved["steps"][1]["decision"]["actor"] == reviewer["id"]
    final = client.advance(approved)
    assert final["state"] == "completed"
    assert client.receive_event("acme", "portfolio-case", 1, event) == final
    args = build_parser().parse_args(["workflow-show", "--company", "acme", run["id"]])
    assert operate.cmd_workflow_show(args) == 0
    assert json.loads(capsys.readouterr().out) == final


def test_invalid_handoff_input_keeps_the_checkpoint(server):
    client = WorkflowClient(f"http://127.0.0.1:{server.server_port}")
    event = WorkflowEvent("case-form", "invalid", {"reference": 42, "destination": "example"})
    run = client.receive_event("acme", "portfolio-case", 1, event)
    with pytest.raises(WorkflowClientError, match="triage-case did not satisfy its contract"):
        client.advance(run)
    assert client.read("acme", run["id"]) == run


def test_portfolio_example_stops_after_the_recipient_commit(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "examples.portfolio_case",
            "--directory",
            str(tmp_path / "evidence"),
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert report["worker_exit"] == 73
    assert report["state_after_resume"] == "completed"
    assert report["duplicate_run_id"] == report["run_id"]
    assert report["recipient_records"] == 1
    assert report["receipt"]["recovered"] is True
