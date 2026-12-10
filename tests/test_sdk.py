import importlib.util
from pathlib import Path

import pytest

from corparius.app import workflow_catalogue, workflows
from corparius.plugins import PluginAPI
from corparius.sdk import SDK_VERSION, Module, WorkflowClient, WorkflowClientError
from corparius.sdk import test_module as assert_module
from corparius.store import Store

from . import test_company_api

server = test_company_api.server


def test_installed_application_contract_and_workflow(tmp_path, monkeypatch):
    file = Path("packaging/workflow-example/corparius_workflow_example/__init__.py")
    spec = importlib.util.spec_from_file_location("sdk_example", file)
    package = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package)
    monkeypatch.setattr(workflow_catalogue, "_CATALOGUE", dict(workflow_catalogue._CATALOGUE))
    assert package.invoice.manifest()["sdk_version"] == SDK_VERSION
    assert package.invoice.manifest()["input_schema"]["properties"] == {
        "total_cents": {"type": "integer"},
    }
    assert_module(
        package.invoice,
        {"total_cents": 40000},
        {"invoice_summary": {"total_cents": 40000, "currency": "EUR"}},
    )
    package.register(PluginAPI())
    with pytest.raises(ValueError, match="already registered"):
        package.register(PluginAPI())
    plan = workflow_catalogue.definition("invoice-review-example", 1)
    with Store(str(tmp_path)) as store:
        run = workflows.start(store, "alpha", plan, {"total_cents": 40000})
        reviewed = workflows.advance(store, "alpha", run["id"], 1, plan)
        assert reviewed["state"] == "review"
        digest = reviewed["steps"][0]["output_sha256"]
        result = workflows.decide(store, "alpha", run["id"], 2, "approve", digest)
        assert result["state"] == "completed"


def test_sdk_validates_payload_types_on_both_boundaries():
    module = Module(
        "sample", 1, (("count", "integer"),), (("out", "boolean"),), lambda _values: {"out": 1}
    )
    with pytest.raises(ValueError, match="count"):
        module.invoke({"count": True})
    with pytest.raises(ValueError, match="out"):
        module.invoke({"count": 1})


def test_sdk_client_drives_public_api_and_exposes_conflicts(server):
    client = WorkflowClient(f"http://127.0.0.1:{server.server_port}")
    catalogue = client.catalogue("acme")
    assert any(plan["name"] == "complaint" for plan in catalogue["definitions"])
    inputs = {"source": {"reference": "A-104"}}
    run = client.start("acme", "complaint", 1, inputs, idempotency_key="demo")
    assert client.start("acme", "complaint", 1, inputs, idempotency_key="demo") == run
    review = client.advance(run)
    with pytest.raises(WorkflowClientError) as exc:
        client.advance(run)
    assert exc.value.status == 409 and exc.value.code == "conflict"
    approved = client.decide(review, "approve")
    finished = client.advance(approved)
    assert finished["state"] == "completed"
    assert client.read("acme", run["id"]) == finished


def test_sdk_requires_https_outside_loopback():
    with pytest.raises(ValueError, match="HTTPS"):
        WorkflowClient("http://example.test", "synthetic-token")


def test_source_versions_and_model_evidence_are_retrievable(server):
    client = WorkflowClient(f"http://127.0.0.1:{server.server_port}")
    original = client.save_source("acme", "parcel", {"reference": "A-104", "version": 1})
    run = client.start(
        "acme", "complaint", 1, {}, idempotency_key="source-demo", source_id=original["id"]
    )
    latest = client.save_source("acme", "parcel", {"reference": "A-105", "version": 2})
    assert latest["id"] != original["id"]
    review = client.advance(run)
    assert review["inputs"]["source"] == original["content"]
    assert client.read_source("acme", original["id"]) == original
    assert review["steps"][0]["model"]["provider"] == "fixture"
    assert review["steps"][0]["model"]["attempts"] == 1
