"""Persist pinned workflow inputs, checkpoints and approval decisions."""

from __future__ import annotations

import time

from ..kernel.workflow import (
    StepOutput,
    Workflow,
    WorkflowEvent,
    fingerprint,
    require_fields,
    simulated_intent,
)
from . import simulated_recipient
from .errors import EventConflict, Refused

KIND = "business_workflow"
SOURCE = "workflow_source"
DELIVERY = "workflow_simulated_delivery"


def save_source(store, company: str, name: str, content: dict) -> dict:
    if not name.strip() or len(name) > 160 or not isinstance(content, dict):
        raise Refused("A source must have a name and a JSON object")
    try:
        digest = fingerprint(content)
    except (TypeError, ValueError) as exc:
        raise Refused("Invalid source content") from exc
    key = f"{SOURCE}:{fingerprint([company, name, digest])}"
    row = store.start_job(
        SOURCE,
        company,
        idempotency_key=key,
        initial_result={"name": name, "sha256": digest, "content": content},
    )
    return read_source(store, company, row["id"])


def read_source(store, company: str, source_id: str) -> dict:
    job = store.job(source_id)
    if job is None or job["company"] != company or job["kind"] != SOURCE:
        raise Refused("The workflow source is unavailable for this company")
    result = job["result"]
    if fingerprint(result["content"]) != result["sha256"]:
        raise Refused("The workflow source failed verification")
    return {"id": source_id, **result}


def _job(store, company: str, run_id: str) -> dict:
    job = store.job(run_id)
    if job is None or job["company"] != company or job["kind"] != KIND:
        raise Refused("The workflow run is unavailable for this company")
    return job


def _public(job: dict) -> dict:
    return {"id": job["id"], "company": job["company"], **job["params"], **job["result"]}


def read(store, company: str, run_id: str) -> dict:
    return _public(_job(store, company, run_id))


def recent(store, company: str) -> list[dict]:
    return [_public(job) for job in store.list_jobs(company=company, kind=KIND, limit=20)]


def start(
    store,
    company: str,
    workflow: Workflow,
    inputs: dict,
    request_id: str = "",
    *,
    source_id: str = "",
    event: WorkflowEvent | None = None,
) -> dict:
    source = None
    if source_id:
        if not isinstance(inputs, dict) or "source" in inputs or "source" not in workflow.inputs:
            raise Refused("A pinned source must supply the workflow source field")
        source = read_source(store, company, source_id)
        inputs = {**inputs, "source": source["content"]}
    try:
        inputs = require_fields(inputs, workflow.inputs)
    except (TypeError, ValueError) as exc:
        raise Refused("Invalid workflow inputs") from exc
    plan = workflow.contract()
    params = {
        "plan": plan,
        "plan_sha256": fingerprint(plan),
        "inputs": inputs,
        "inputs_sha256": fingerprint(inputs),
    }
    if source:
        params["source_ref"] = {field: source[field] for field in ("id", "name", "sha256")}
    key = f"{KIND}:{fingerprint([company, request_id])}" if request_id else ""
    if event is not None:
        if source_id or request_id or workflow.inputs != ("source",):
            raise Refused("Event-driven workflows require one inline source")
        try:
            reference = event.reference()
        except (TypeError, ValueError) as exc:
            raise Refused("Invalid event envelope") from exc
        if fingerprint(inputs["source"]) != reference["payload_sha256"]:
            raise Refused("Event payload and workflow source differ")
        params["event_ref"] = reference
        key = f"workflow_event:{fingerprint([company, event.source, event.event_id])}"
    row = store.start_job(
        KIND,
        company,
        idempotency_key=key,
        params=params,
        initial_result={"version": 1, "state": "ready", "steps": []},
    )
    job = _job(store, company, row["id"])
    if job["params"] != params:
        if event is not None:
            raise EventConflict("This event is already associated with a different payload or plan")
        raise Refused("This request key is already associated with a different workflow or inputs")
    return _public(job)


def advance(
    store,
    company: str,
    run_id: str,
    version: int,
    workflow: Workflow,
    *,
    after_acceptance=None,
) -> dict | None:
    job = _job(store, company, run_id)
    current = job["result"]
    if current["version"] != version or current["state"] != "ready":
        return None
    params = job["params"]
    if params["plan_sha256"] != fingerprint(workflow.contract()):
        raise Refused("The pinned workflow definition is unavailable")
    if params["inputs_sha256"] != fingerprint(params["inputs"]):
        raise Refused("The pinned workflow inputs failed verification")

    values = dict(params["inputs"])
    for previous in current["steps"]:
        if previous["output_sha256"] != fingerprint(previous["output"]):
            raise Refused("A stored workflow output failed verification")
        values.update(previous["output"])

    index = len(current["steps"])
    step = workflow.steps[index]
    try:
        inputs = require_fields({key: values[key] for key in step.requires}, step.requires)
        started = time.monotonic()
        result = step.run(inputs)
        output = require_fields(
            result.output if isinstance(result, StepOutput) else result, step.produces
        )
        intent = simulated_intent(output[step.effect_output]) if step.effect_output else None
    except (KeyError, TypeError, ValueError) as exc:
        raise Refused(f"The step {step.name} did not satisfy its contract") from exc
    receipt = {
        "name": step.name,
        "input_sha256": fingerprint(inputs),
        "output_sha256": fingerprint(output),
        "output": output,
        "duration_ms": round((time.monotonic() - started) * 1000, 3),
    }
    if intent is not None:
        receipt["approval_request"] = _approval_request(
            job, step.name, version + 1, step.effect_output, receipt["output_sha256"], intent
        )
    if step.agent:
        receipt["agent"] = step.agent
        receipt["contract_ref"] = step.contract_ref
        receipt["handoffs"] = [
            {
                "field": field,
                "from_step": previous["name"],
                "from_agent": previous["agent"],
                "artifact_sha256": fingerprint(inputs[field]),
            }
            for previous in current["steps"]
            if previous.get("agent") and previous["agent"] != step.agent
            for field in step.requires
            if field in previous["output"]
        ]
    if isinstance(result, StepOutput):
        receipt["model"] = {
            "provider": result.provider,
            "name": result.model,
            "tokens": result.tokens,
            "attempts": result.attempts,
        }
    if step.simulated_delivery:
        required = step.requires[0]
        producer = next(
            (i for i, previous in enumerate(current["steps"]) if required in previous["output"]),
            None,
        )
        if producer is None:
            raise Refused("Delivery requires the approved draft")
        approval = current["steps"][producer]
        if approval.get("decision", {}).get("action") != "approve":
            raise Refused("Delivery requires the approved draft")
        key = f"{DELIVERY}:{fingerprint([company, run_id, step.name])}"
        accept = simulated_recipient.accept
        original_step = workflow.steps[producer]
        if original_step.effect_output:
            request = approval.get("approval_request", {})
            expected = _approval_request(
                job,
                original_step.name,
                producer + 2,
                required,
                approval["output_sha256"],
                simulated_intent(inputs[required]),
            )
            if (
                original_step.effect_output != required
                or request != expected
                or approval["decision"].get("intent_sha256") != expected["sha256"]
            ):
                raise Refused("Delivery does not match the approved action")
            accept = simulated_recipient.accept_independent
        accepted, created = accept(
            store,
            DELIVERY,
            key,
            fingerprint(inputs[required]),
            company,
        )
        if after_acceptance:
            after_acceptance()
        receipt["delivery"] = {**accepted, "recovered": not created}
    if step.approval:
        state = "review"
    else:
        state = "completed" if index + 1 == len(workflow.steps) else "ready"
    updated = {"version": version + 1, "state": state, "steps": [*current["steps"], receipt]}
    return _commit(store, job, updated)


def decide(
    store,
    company: str,
    run_id: str,
    version: int,
    decision: str,
    output_sha256: str,
    *,
    actor: str = "local-operator",
    intent_sha256: str = "",
) -> dict | None:
    job = _job(store, company, run_id)
    current = job["result"]
    if current["version"] != version or current["state"] != "review":
        return None
    if decision not in ("approve", "reject"):
        raise Refused("A workflow decision must approve or reject the output")
    receipt = current["steps"][-1]
    if receipt["output_sha256"] != output_sha256 or fingerprint(receipt["output"]) != output_sha256:
        return None
    if decision == "reject":
        state = "rejected"
    else:
        state = (
            "completed" if len(current["steps"]) == len(job["params"]["plan"]["steps"]) else "ready"
        )
    record = {"action": decision, "time": time.time(), "actor": actor}
    step = job["params"]["plan"]["steps"][len(current["steps"]) - 1]
    if field := step.get("effect_output"):
        expected = _approval_request(
            job,
            step["name"],
            version,
            field,
            output_sha256,
            simulated_intent(receipt["output"][field]),
        )
        if receipt.get("approval_request") != expected or intent_sha256 != expected["sha256"]:
            return None
        record["intent_sha256"] = intent_sha256
    approved = {**receipt, "decision": record}
    updated = {
        "version": version + 1,
        "state": state,
        "steps": [*current["steps"][:-1], approved],
    }
    return _commit(store, job, updated)


def _approval_request(job, name, version, field, output_sha256, intent) -> dict:
    scope = {
        "company": job["company"],
        "run_id": job["id"],
        "plan_sha256": job["params"]["plan_sha256"],
        "checkpoint_version": version,
        "step": name,
        "field": field,
        "output_sha256": output_sha256,
        "intent": intent,
    }
    return {**scope, "sha256": fingerprint(scope)}


def _commit(store, job: dict, updated: dict) -> dict | None:
    if not store.replace_job_result(job["id"], job["result"], updated):
        return None
    return _public({**job, "result": updated})
