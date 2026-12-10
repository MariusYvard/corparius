from concurrent.futures import ThreadPoolExecutor

import pytest

from corparius.app import workflow_catalogue, workflows
from corparius.sdk import WorkflowClient, WorkflowClientError, WorkflowEvent, check_event_connector
from corparius.store import Store

from . import test_company_api

server = test_company_api.server


@pytest.mark.parametrize(
    "event",
    [
        WorkflowEvent("", "1", {}),
        WorkflowEvent("form", "x" * 161, {}),
        WorkflowEvent("form", "1", []),
    ],
)
def test_invalid_event_envelopes_fail_before_submission(event):
    with pytest.raises(ValueError, match="event"):
        event.envelope()


def test_conformance_and_access_through_sdk(server, monkeypatch):
    monkeypatch.setenv("CORP_UI_TOKEN", "test-installation-token")
    store = server.RequestHandlerClass.state.store()
    operator = store.pair_workflow_client("Connector", "acme", "operator")
    reviewer = store.pair_workflow_client("Reviewer", "acme", "reviewer")
    url = f"http://127.0.0.1:{server.server_port}"
    client = WorkflowClient(url, operator["token"])
    submit = lambda event: client.receive_event("acme", "complaint", 1, event)
    runs = check_event_connector(submit)
    assert len(client.catalogue("acme")["runs"]) == 3
    assert client.read("acme", runs["2"])["state"] == "ready"

    event = WorkflowEvent("form", "1", {"reference": "case"})
    with pytest.raises(WorkflowClientError) as error:
        WorkflowClient(url, reviewer["token"]).receive_event("acme", "complaint", 1, event)
    assert error.value.status == 403
    with pytest.raises(WorkflowClientError) as error:
        client.receive_event("other", "complaint", 1, event)
    assert error.value.status == 403


def test_concurrent_replay_is_persistent_and_company_scoped(tmp_path):
    event = WorkflowEvent("form", "a-42", {"reference": "case"})
    plan = workflow_catalogue.definition("complaint", 1)

    def submit(company="first"):
        with Store(str(tmp_path)) as store:
            return workflows.start(store, company, plan, {"source": event.payload}, event=event)

    # Initialize the schema before opening independent connections concurrently.
    initial = submit()
    with ThreadPoolExecutor(max_workers=4) as pool:
        concurrent = list(pool.map(submit, ["race"] * 8))
    assert len({run["id"] for run in concurrent}) == 1
    assert submit()["id"] == initial["id"]
    assert submit("second")["id"] != initial["id"]
    with Store(str(tmp_path)) as store:
        assert len(workflows.recent(store, "race")) == 1
        assert workflows.read(store, "first", initial["id"])["event_ref"] == event.reference()
