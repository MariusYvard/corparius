"""Reproducible complaint workflow with an idempotent simulated recipient."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable

from .. import structured
from ..kernel.records import LLMResult, Usage
from .errors import Refused

RUN = "showcase_complaint"
DELIVERY = "showcase_delivery"
SCENARIO = "parcel-complaint-v1"
CASES = {
    "fr": {
        "source": "Le colis A-104 a été livré le 8 juin. La cliente signale un article manquant.",
        "response": "Nous avons bien reçu votre signalement concernant le colis A-104, livré le "
        "8 juin. Nous allons vérifier le contenu expédié et vous tiendrons informée.",
    },
    "en": {
        "source": "Parcel A-104 was delivered on 8 June. The customer reports a missing item.",
        "response": "We received your report about parcel A-104, delivered on 8 June. "
        "We will check what was shipped and keep you updated.",
    },
}
SCHEMA = {"reply": {"type": "str", "required": True, "max_len": 450}}


def _digest(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _checkpoint(current: dict, stage: str, *events: tuple[str, dict], **details) -> dict:
    trace = list(current.get("trace", []))
    for kind, data in events:
        event = {
            "sequence": len(trace) + 1,
            "kind": kind,
            "timestamp": time.time(),
            "previous": trace[-1]["sha256"] if trace else None,
            "data": data,
        }
        trace.append({**event, "sha256": _digest(event)})
    return {
        **current,
        **details,
        "version": current.get("version", 0) + 1,
        "stage": stage,
        "trace": trace,
        "trace_head": trace[-1]["sha256"],
    }


class FixtureModel:
    """A fixed model reply exercised through the normal structured LangChain path."""

    def __init__(self, response: str):
        self.response = response

    def generate(self, _messages, _difficulty, *, model=None) -> LLMResult:
        return LLMResult(
            text=json.dumps({"reply": self.response}, ensure_ascii=False),
            usage=Usage(),
            model=SCENARIO,
            provider="fixture",
        )


def _run(store, run_id: str) -> dict:
    job = store.job(run_id)
    if job is None or job["kind"] != RUN:
        raise Refused("demonstration run not found")
    return job


def _delivery_key(job: dict) -> str:
    return f"{DELIVERY}:{job['id']}:{job['params']['draft_sha256']}"


def _public(job: dict, observation: dict | None) -> dict:
    return {
        "schema_version": 1,
        "id": job["id"],
        **job["params"],
        **job["result"],
        "recipient_receipt": observation,
    }


def read(store, run_id: str) -> dict:
    job = _run(store, run_id)
    accepted = store.job_for_key(_delivery_key(job))
    return _public(job, accepted["result"] if accepted else None)


def start(store, lang: str, request_id: str = "") -> dict:
    key = f"{RUN}:{_digest(request_id)}" if request_id else ""
    previous = store.job_for_key(key)
    if previous:
        return read(store, previous["id"])
    case = CASES.get(lang)
    if case is None:
        raise Refused("unsupported demonstration language")
    source = {"id": SCENARIO, "language": lang, "text": case["source"]}
    answer = structured.ask(
        FixtureModel(case["response"]),
        [
            {"role": "system", "content": "Draft an acknowledgement from the supplied case."},
            {"role": "user", "content": json.dumps({"case": source}, ensure_ascii=False)},
        ],
        SCHEMA,
        retries=0,
    )
    if not answer.ok:
        raise RuntimeError("The demonstration reply did not pass its schema")
    draft = answer.data["reply"]
    source_sha, draft_sha = _digest(source), _digest(draft)
    result = _checkpoint(
        {},
        "review",
        ("case_pinned", {"source_sha256": source_sha}),
        ("draft_validated", {"draft_sha256": draft_sha, "provider": answer.source}),
    )
    job = store.start_job(
        RUN,
        idempotency_key=key,
        params={
            "source": source,
            "source_sha256": source_sha,
            "draft": draft,
            "draft_sha256": draft_sha,
        },
        initial_result=result,
    )
    return read(store, job["id"])


def review(store, run_id: str, version: int, decision: str, draft_sha: str) -> dict | None:
    job = _run(store, run_id)
    current = job["result"]
    if current["stage"] != "review" or current["version"] != version:
        return None
    if not trace_valid(_public(job, None)):
        raise Refused("the demonstration journal failed verification")
    expected = job["params"]["draft_sha256"]
    if draft_sha != expected or _digest(job["params"]["draft"]) != expected:
        return None
    if decision == "reject":
        updated = _checkpoint(current, "rejected", ("rejected", {"draft_sha256": expected}))
    elif decision == "approve":
        updated = _checkpoint(
            current,
            "pending",
            ("approved", {"draft_sha256": expected}),
            ("delivery_queued", {"effect_key": _delivery_key(job)}),
            intent={"key": _delivery_key(job), "draft_sha256": expected},
        )
    else:
        return None
    if not store.replace_job_result(run_id, current, updated):
        return None
    return _public({**job, "result": updated}, None)


def deliver(
    store,
    run_id: str,
    version: int,
    *,
    acknowledge: bool = True,
    after_acceptance: Callable[[], None] | None = None,
) -> dict | None:
    job = _run(store, run_id)
    current = job["result"]
    if current["stage"] == "delivered":
        return read(store, run_id)
    if current["stage"] != "pending" or current["version"] != version:
        return None
    intent = current["intent"]
    if not trace_valid(_public(job, None)):
        raise Refused("the delivery intent does not match the reviewed draft")

    # This commit emulates an independent recipient accepting an idempotency key.
    # A worker can lose its response after this commit but before the sender's CAS.
    delivery = store.start_job(
        DELIVERY,
        idempotency_key=intent["key"],
        initial_result={
            "effect_key": intent["key"],
            "accepted_at": time.time(),
            "draft_sha256": intent["draft_sha256"],
            "simulated": True,
        },
    )
    if after_acceptance:
        after_acceptance()
    accepted = store.job(delivery["id"])
    if accepted is None or accepted["kind"] != DELIVERY:
        raise RuntimeError("The simulated recipient lost a committed receipt")
    receipt = accepted["result"]
    if not acknowledge:
        return _public(job, receipt)
    kind = "delivery_confirmed" if delivery["created"] else "delivery_recovered"
    updated = _checkpoint(
        current,
        "delivered",
        (kind, receipt),
        delivery=receipt,
    )
    if not store.replace_job_result(run_id, current, updated):
        return read(store, run_id)
    return _public({**job, "result": updated}, receipt)


def trace_valid(receipt: dict) -> bool:
    """Check a receipt against its head and payload fingerprints, offline."""
    try:
        trace = receipt["trace"]
        kinds = [event["kind"] for event in trace]
        stage = receipt["stage"]
        prefix = ["case_pinned", "draft_validated"]
        approved = prefix + ["approved", "delivery_queued"]
        expected = {
            "review": [prefix],
            "pending": [approved],
            "rejected": [prefix + ["rejected"]],
            "delivered": [
                approved + [kind] for kind in ("delivery_confirmed", "delivery_recovered")
            ],
        }
        versions = {"review": 1, "pending": 2, "rejected": 2, "delivered": 3}
        if (
            receipt["schema_version"] != 1
            or receipt["version"] != versions[stage]
            or kinds not in expected[stage]
        ):
            return False
        previous = None
        for number, item in enumerate(trace, start=1):
            event = {key: value for key, value in item.items() if key != "sha256"}
            if event["sequence"] != number or event["previous"] != previous:
                return False
            if _digest(event) != item["sha256"]:
                return False
            previous = item["sha256"]
        source_sha, draft_sha = _digest(receipt["source"]), _digest(receipt["draft"])
        if not (
            previous == receipt["trace_head"]
            and trace[0]["data"]["source_sha256"] == receipt["source_sha256"] == source_sha
            and trace[1]["data"]["draft_sha256"] == receipt["draft_sha256"] == draft_sha
        ):
            return False
        if stage != "review" and trace[2]["data"]["draft_sha256"] != draft_sha:
            return False
        if stage in ("review", "rejected"):
            return receipt["recipient_receipt"] is None
        key = f"{DELIVERY}:{receipt['id']}:{draft_sha}"
        if trace[3]["data"]["effect_key"] != key:
            return False
        if receipt["intent"] != {"key": key, "draft_sha256": draft_sha}:
            return False
        observed = receipt["recipient_receipt"]
        if stage == "pending" and observed is None:
            return True
        if stage == "pending":
            return (
                observed["effect_key"] == key
                and observed["draft_sha256"] == draft_sha
                and observed["simulated"] is True
            )
        sent = trace[4]["data"]
        return (
            sent == receipt["delivery"] == observed
            and sent["effect_key"] == key
            and sent["draft_sha256"] == draft_sha
            and sent["simulated"] is True
        )
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return False


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description="Verify an exported Corparius showcase receipt.")
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    try:
        data = json.loads(args.receipt.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Could not read the receipt: {exc}\n")
    if not trace_valid(data):
        parser.exit(1, "The receipt failed verification.\n")
    print("Receipt verified.")
