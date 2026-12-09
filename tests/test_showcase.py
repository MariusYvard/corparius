import copy
import json
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection

import pytest

from corparius.api.server import build_server, drain_and_close
from corparius.app import showcase
from corparius.app.errors import Refused
from corparius.config.settings import Settings
from corparius.store import Store


def _approved(store):
    run = showcase.start(store, "fr")
    approved = showcase.review(store, run["id"], run["version"], "approve", run["draft_sha256"])
    assert approved is not None
    return approved


def test_draft_is_pinned_and_requires_matching_approval(tmp_path, monkeypatch):
    with Store(str(tmp_path)) as store:
        run = showcase.start(store, "fr", "retry-start")
        monkeypatch.setitem(showcase.CASES, "fr", {"source": "Later revision", "response": "New"})
        assert showcase.start(store, "fr", "retry-start") == run
        assert showcase.trace_valid(run)
        assert showcase.deliver(store, run["id"], run["version"]) is None
        assert showcase.review(store, run["id"], run["version"], "approve", "changed") is None
        rejected = showcase.review(store, run["id"], run["version"], "reject", run["draft_sha256"])
        assert rejected["stage"] == "rejected" and showcase.trace_valid(rejected)
        assert (
            showcase.review(store, run["id"], run["version"], "approve", run["draft_sha256"])
            is None
        )
        assert showcase.deliver(store, run["id"], rejected["version"]) is None
        assert store.list_jobs(kind=showcase.DELIVERY) == []
        with pytest.raises(Refused, match="not found"):
            showcase.read(store, "missing")


def test_nominal_delivery_and_receipt_integrity(tmp_path):
    with Store(str(tmp_path)) as store:
        run = _approved(store)
        delivered = showcase.deliver(store, run["id"], run["version"])
        assert delivered["stage"] == "delivered"
        assert delivered["trace"][-1]["kind"] == "delivery_confirmed"
        assert showcase.deliver(store, run["id"], run["version"]) == delivered
        assert showcase.trace_valid(json.loads(json.dumps(delivered)))

        edits = {
            "draft": "Changed reply",
            "version": delivered["version"] + 1,
            "trace": delivered["trace"][:-1],
            "trace_head": "different",
            "delivery": {},
            "recipient_receipt": {"simulated": False},
        }
        for field, altered in edits.items():
            assert not showcase.trace_valid({**delivered, field: altered}), field
        event = copy.deepcopy(delivered)
        event["trace"][2]["data"]["draft_sha256"] = "different"
        assert not showcase.trace_valid(event)


def test_corrupt_delivery_intent_is_refused_before_acceptance(tmp_path):
    with Store(str(tmp_path)) as store:
        run = _approved(store)
        current = store.job(run["id"])["result"]
        changed = {**current, "intent": {**current["intent"], "key": "other-effect"}}
        assert store.replace_job_result(run["id"], current, changed)
        with pytest.raises(Refused, match="intent"):
            showcase.deliver(store, run["id"], run["version"])
        assert store.list_jobs(kind=showcase.DELIVERY) == []


def test_a_process_crash_after_acceptance_recovers_without_resending(tmp_path):
    with Store(str(tmp_path)) as store:
        run = _approved(store)
    script = """
import os
import sys
from corparius.app.showcase import deliver
from corparius.store import Store

with Store(sys.argv[1]) as store:
    deliver(store, sys.argv[2], int(sys.argv[3]), after_acceptance=lambda: os._exit(73))
"""
    proc = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), run["id"], str(run["version"])],
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == 73, proc.stderr.decode(errors="replace")
    with Store(str(tmp_path)) as store:
        interrupted = showcase.read(store, run["id"])
        assert interrupted["stage"] == "pending"
        assert interrupted["trace_head"] == run["trace_head"]
        assert showcase.trace_valid(interrupted)
        recovered = showcase.deliver(store, run["id"], run["version"])
        assert recovered["trace"][-1]["kind"] == "delivery_recovered"
        assert recovered["delivery"] == interrupted["recipient_receipt"]
        assert showcase.trace_valid(recovered)
        assert len(store.list_jobs(kind=showcase.DELIVERY)) == 1


def test_concurrent_retries_share_the_recipient_receipt(tmp_path):
    with Store(str(tmp_path)) as store:
        run = _approved(store)
    barrier = threading.Barrier(2)

    def deliver():
        with Store(str(tmp_path)) as store:
            return showcase.deliver(store, run["id"], run["version"], after_acceptance=barrier.wait)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(deliver) for _ in range(2)]
        first, second = [future.result(timeout=12) for future in futures]
    assert first == second and showcase.trace_valid(first)
    with Store(str(tmp_path)) as store:
        assert len(store.list_jobs(kind=showcase.DELIVERY)) == 1


def test_api_can_lose_confirmation_and_recover_with_the_same_receipt(tmp_path, monkeypatch):
    monkeypatch.setenv("CORP_DATA_PATH", str(tmp_path / "data"))
    server = build_server(Settings(), host="127.0.0.1", port=0, env_file=tmp_path / ".env")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def request(method="GET", body=None, query="", key=""):
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            conn.request(
                method,
                "/api/v1/showcase" + query,
                json.dumps(body) if body else None,
                {"Content-Type": "application/json", "Idempotency-Key": key},
            )
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    try:
        assert request() == (200, {"ok": True, "run": None})
        assert request(query="?id=missing")[0] == 404
        assert request("POST", {"action": "deliver"})[0] == 400
        assert request("POST", {"action": "start", "lang": "invalid"})[0] == 400
        status, opened = request("POST", {"action": "start", "lang": "fr"}, key="demo-start")
        assert status == 200 and opened["trace_valid"]
        assert request("POST", {"action": "start", "lang": "fr"}, key="demo-start")[1] == opened
        run = opened["run"]
        body = {"id": run["id"], "version": run["version"]}
        assert request("POST", {**body, "action": "unknown"})[0] == 400
        assert request("POST", {**body, "action": "approve"})[0] == 409
        _, approved = request(
            "POST", {**body, "action": "approve", "draft_sha256": run["draft_sha256"]}
        )
        body["version"] = approved["run"]["version"]
        status, lost = request("POST", {**body, "action": "interrupt"})
        assert status == 202 and lost["run"]["stage"] == "pending"
        assert request(query="?id=" + run["id"])[1] == lost
        status, resumed = request("POST", {**body, "action": "deliver"})
        assert status == 200 and resumed["run"]["stage"] == "delivered"
        assert resumed["run"]["delivery"] == lost["run"]["recipient_receipt"]
        assert resumed["trace_valid"]
    finally:
        server.shutdown()
        drain_and_close(server.RequestHandlerClass.state)
        server.server_close()
        thread.join(timeout=5)
