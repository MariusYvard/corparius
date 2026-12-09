"""Review an immutable brief before producing a local handoff."""

from __future__ import annotations

import time

from ..store import jobs
from . import deliverables
from .errors import Refused

KIND = "brief_review"
TRANSITIONS = {
    ("review", "approve"): "approved",
    ("review", "reject"): "rejected",
    ("approved", "finalize"): "completed",
}


def public(job: dict) -> dict:
    return {
        "id": job["id"],
        "input": job["params"]["source"],
        "brief": job["params"]["brief"],
        **job["result"],
    }


def recent(store, company: str) -> list[dict]:
    return [public(job) for job in store.list_jobs(company=company, kind=KIND, limit=20)]


def _read(store, company: str, job_id: str, kind: str) -> dict:
    job = store.job(job_id)
    if job is None or job["company"] != company or job["kind"] != kind:
        raise Refused("the requested record is unavailable for this company")
    return job


def start(store, company: str, brief_id: str) -> dict:
    selected = _read(store, company, brief_id, deliverables.KIND)
    if selected["state"] != jobs.DONE:
        raise Refused("select a completed brief")
    source = selected["params"]["source"]
    row = store.start_job(
        KIND,
        company,
        idempotency_key=f"{KIND}:{brief_id}",
        params={
            "source": {"id": brief_id, "path": source["path"], "sha256": source["sha256"]},
            "brief": selected["result"]["brief"],
        },
        initial_result={"stage": "review", "version": 1},
    )
    return public(_read(store, company, row["id"], KIND))


def advance(store, company: str, process_id: str, version: int, action: str) -> dict | None:
    job = _read(store, company, process_id, KIND)
    current = job["result"]
    stage = TRANSITIONS.get((current["stage"], action))
    if stage is None or current["version"] != version:
        return None

    # Resolve the selected artifact again, even if a newer brief exists for the same path.
    pinned = job["params"]["source"]
    source_job = _read(store, company, pinned["id"], deliverables.KIND)
    source = source_job["params"]["source"]
    if source["sha256"] != pinned["sha256"] or source_job["state"] != jobs.DONE:
        raise Refused("the pinned brief is no longer available")

    updated = {**current, "stage": stage, "version": version + 1}
    if action == "finalize":
        updated["handoff"] = {
            "schema_version": 1,
            "process_id": process_id,
            "source": pinned,
            "reviewed_at": current["reviewed_at"],
            "brief": source_job["result"]["brief"],
        }
    else:
        updated["reviewed_at"] = time.time()
    if not store.replace_job_result(process_id, current, updated):
        return None
    return public({**job, "result": updated})
