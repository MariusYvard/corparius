from types import SimpleNamespace

import pytest

from corparius.cli import access
from corparius.sdk import WorkflowClient, WorkflowClientError

from . import test_company_api
from .test_webui import _call

server = test_company_api.server


def test_project_credentials_are_scoped_revocable_and_auditable(server, monkeypatch):
    monkeypatch.setenv("CORP_UI_TOKEN", "test-installation-token")
    store = server.RequestHandlerClass.state.store()
    operator = store.pair_workflow_client("Case operator", "acme", "operator")
    reviewer = store.pair_workflow_client("Case reviewer", "acme", "reviewer")
    elsewhere = store.pair_workflow_client("Other company", "other", "viewer")
    url = f"http://127.0.0.1:{server.server_port}"
    author = WorkflowClient(url, operator["token"])
    validator = WorkflowClient(url, reviewer["token"])
    foreign = WorkflowClient(url, elsewhere["token"])
    run = author.start(
        "acme", "quote-review", 1, {"source": {"total_cents": 40000}}, idempotency_key="scoped"
    )
    review = author.advance(run)

    with pytest.raises(WorkflowClientError) as error:
        foreign.read("acme", run["id"])
    assert error.value.status == 403
    with pytest.raises(WorkflowClientError) as error:
        author.decide(review, "approve")
    assert error.value.status == 403
    with pytest.raises(WorkflowClientError) as error:
        validator.advance(review)
    assert error.value.status == 403

    approved = validator.decide(review, "approve")
    assert approved["steps"][0]["decision"]["actor"] == reviewer["id"]
    assert author.advance(approved)["state"] == "completed"
    status, _ = _call(
        server,
        "GET",
        "/api/v1/summary?company=acme",
        headers={"Authorization": "Bearer " + operator["token"]},
    )
    assert status == 403

    assert store.revoke_workflow_client(operator["id"])
    with pytest.raises(WorkflowClientError) as error:
        author.catalogue("acme")
    assert error.value.status == 401
    monkeypatch.delenv("CORP_UI_TOKEN")
    with pytest.raises(WorkflowClientError) as error:
        WorkflowClient(url).catalogue("acme")
    assert error.value.status == 401


def test_workflow_pairing_requires_an_installation_token_and_can_be_revoked(
    server, monkeypatch, capsys
):
    pair = SimpleNamespace(name="Reviewer", company="acme", workflow_role="reviewer", act=True)
    assert access.cmd_pair(pair) == 2
    pair.act = False
    monkeypatch.delenv("CORP_UI_TOKEN", raising=False)
    assert access.cmd_pair(pair) == 2
    monkeypatch.setenv("CORP_UI_TOKEN", "test-installation-token")
    assert access.cmd_pair(pair) == 0
    capsys.readouterr()
    store = server.RequestHandlerClass.state.store()
    (client,) = store.list_workflow_clients()
    assert client["company"] == "acme" and client["role"] == "reviewer"
    assert access.cmd_clients(SimpleNamespace()) == 0
    assert "project acme" in capsys.readouterr().out
    assert access.cmd_revoke(SimpleNamespace(id=client["id"])) == 0
    assert access.cmd_clients(SimpleNamespace()) == 0
    assert "revoked" in capsys.readouterr().out
    with pytest.raises(ValueError):
        store.pair_workflow_client("Invalid", "", "operator")
    assert store.workflow_client("unscoped") is None
