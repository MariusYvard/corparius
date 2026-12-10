from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier

import pytest

from corparius.app import workflows
from corparius.app.errors import Refused
from corparius.sdk import Step, Workflow, fingerprint
from corparius.store import Store


def draft(inputs):
    return {
        "intent": {
            "operation": "send-message",
            "destination": inputs["source"]["destination"],
            "arguments": {"body": "Received"},
        }
    }


PLAN = Workflow(
    "scoped-action",
    1,
    ("source",),
    (
        Step("draft", draft, ("source",), ("intent",), approval=True, effect_output="intent"),
        Step("deliver", lambda _: {"done": True}, ("intent",), ("done",), simulated_delivery=True),
    ),
)


def ready_for_decision(store, destination):
    run = workflows.start(store, "alpha", PLAN, {"source": {"destination": destination}})
    return workflows.advance(store, "alpha", run["id"], 1, PLAN)


def decide(store, review, action, intent_sha256):
    return workflows.decide(
        store,
        "alpha",
        review["id"],
        review["version"],
        action,
        review["steps"][0]["output_sha256"],
        actor="reviewer-1",
        intent_sha256=intent_sha256,
    )


def test_approval_is_scoped_to_action_and_survives_restart(tmp_path):
    with Store(str(tmp_path)) as store:
        review = ready_for_decision(store, "first@example.invalid")
        other = ready_for_decision(store, "second@example.invalid")
        proof = review["steps"][0]["approval_request"]["sha256"]
        assert decide(store, other, "approve", proof) is None
        assert decide(store, review, "approve", "") is None
    with Store(str(tmp_path)) as store:
        approved = decide(store, review, "approve", proof)
        assert approved["steps"][0]["decision"]["actor"] == "reviewer-1"
        assert decide(store, review, "approve", proof) is None
        final = workflows.advance(store, "alpha", review["id"], approved["version"], PLAN)
        assert not final["steps"][-1]["delivery"]["recovered"]
        assert not store.list_jobs(kind=workflows.DELIVERY)
    with Store(str(tmp_path / "simulated-recipient")) as recipient:
        assert len(recipient.list_jobs(kind=workflows.DELIVERY, company="alpha")) == 1


def test_refusal_and_changed_destination_never_reach_recipient(tmp_path):
    with Store(str(tmp_path)) as store:
        review = ready_for_decision(store, "first@example.invalid")
        proof = review["steps"][0]["approval_request"]["sha256"]
        rejected = decide(store, review, "reject", proof)
        assert rejected["state"] == "rejected"
        assert workflows.advance(store, "alpha", review["id"], rejected["version"], PLAN) is None

        review = ready_for_decision(store, "first@example.invalid")
        approved = decide(
            store, review, "approve", review["steps"][0]["approval_request"]["sha256"]
        )
        checkpoint = store.job(review["id"])["result"]
        changed = deepcopy(checkpoint)
        receipt = changed["steps"][0]
        receipt["output"]["intent"]["destination"] = "elsewhere@example.invalid"
        receipt["output_sha256"] = fingerprint(receipt["output"])
        assert store.replace_job_result(review["id"], checkpoint, changed)
        with pytest.raises(Refused, match="approved action"):
            workflows.advance(store, "alpha", review["id"], approved["version"], PLAN)
    assert not (tmp_path / "simulated-recipient").exists()


def test_live_destination_is_refused_before_review(tmp_path):
    with Store(str(tmp_path)) as store:
        with pytest.raises(Refused, match="did not satisfy its contract"):
            ready_for_decision(store, "someone@example.org")
        (run,) = workflows.recent(store, "alpha")
        assert run["state"] == "ready" and run["steps"] == []


def test_agent_and_effect_declarations_are_validated():
    step = Step("draft", draft, ("source",), ("intent",), agent="intake")
    with pytest.raises(ValueError, match="versioned contract"):
        Workflow("scoped-action", 1, ("source",), (step,))
    step = Step("draft", draft, ("source",), ("intent",), effect_output="intent")
    with pytest.raises(ValueError, match="must review"):
        Workflow("scoped-action", 1, ("source",), (step,))


def test_concurrent_delivery_commits_one_effect_and_one_checkpoint(tmp_path):
    with Store(str(tmp_path)) as store:
        review = ready_for_decision(store, "first@example.invalid")
        proof = review["steps"][0]["approval_request"]["sha256"]
        approved = decide(store, review, "approve", proof)

    both_accepted = Barrier(2, timeout=15)

    def deliver():
        with Store(str(tmp_path)) as store:
            return workflows.advance(
                store,
                "alpha",
                approved["id"],
                approved["version"],
                PLAN,
                after_acceptance=both_accepted.wait,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        published = [future.result() for future in (pool.submit(deliver), pool.submit(deliver))]
    assert sum(result is not None for result in published) == 1
    with Store(str(tmp_path / "simulated-recipient")) as recipient:
        assert len(recipient.list_jobs(kind=workflows.DELIVERY, company="alpha")) == 1
