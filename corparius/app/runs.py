"""What is running, from the store rather than from a process's memory. Rank 5.

`app/overview.summary` takes the run as a parameter, and that one line — `state.runs.get(slug)` —
was what stopped a terminal from seeing it. Stage 6 made it a parameter; this makes there be
something durable to pass.

The shape is unchanged (`running`, `loop`, `last_run`, `stopping`), so the console's page and
`corparius status` read what they always read. What changed is where it comes from: a row in
`jobs` that outlives the process. A console restarted mid-run now says `interrupted` instead of
saying nothing, and a terminal can see a run the console started — which is the same capability
in the other direction and the reason this is in `app/` and not in `api/adapters.py`.

**One fact, one home.** The tick count is not here: it is in `state`, where the run itself writes
it, and duplicating it into `jobs.progress` would be two copies of one number waiting to
disagree. `progress` carries a short line for a person — "starting", "stopping" — and the clock
comes from the clock.
"""

from __future__ import annotations

from typing import TypedDict

from ..store import jobs as jobs_store
from .errors import Refused

KIND = "run"


def reserve(store, slug: str, ticks: int, loop: bool, key: str = "") -> dict:
    return store.start_job(
        KIND,
        slug,
        idempotency_key=key,
        progress="starting",
        params={"ticks": ticks, "loop": loop},
        exclusive=True,
    )


def foreground(store, settings, company: dict, ticks: int, loop: bool = False) -> dict:
    from ..orchestrator import Runtime

    slug = company["slug"]
    started = reserve(store, slug, ticks, loop)
    if not started["created"]:
        raise Refused(f"a run is already in progress for {slug}")
    job = started["id"]
    try:
        result = Runtime(settings, store).run(
            company, ticks=ticks, loop=loop, should_stop=lambda: store.cancel_requested(job)
        )
    except BaseException:
        store.finish_job(job, jobs_store.FAILED, {"error": "the run did not finish"})
        raise
    ended = jobs_store.CANCELLED if store.cancel_requested(job) else jobs_store.DONE
    store.finish_job(job, ended, result)
    return result


class Receipt(TypedDict):
    schema_version: int
    run_id: str
    company: str
    state: str
    started_at: float
    ended_at: float | None
    requested_ticks: int | None
    loop: bool | None
    ticks_run: int | None
    tokens_used: int | None
    model_modes: list[str] | None
    end_reason: str | None


def receipt(job: dict) -> Receipt:
    """Portable run metadata with seconds since the Unix epoch for timestamps."""
    params = job.get("params") or {}
    result = job.get("result") or {}
    return {
        "schema_version": 1,
        "run_id": job["id"],
        "company": job["company"],
        "state": job["state"],
        "started_at": job["started_at"],
        "ended_at": job.get("ended_at"),
        "requested_ticks": params.get("ticks"),
        "loop": params.get("loop"),
        "ticks_run": result.get("ticks_run"),
        "tokens_used": result.get("tokens_used"),
        "model_modes": result.get("model_modes"),
        "end_reason": result.get("end_reason"),
    }


def recent_receipts(store, slug: str, limit: int = 20) -> list[Receipt]:
    return [receipt(job) for job in store.list_jobs(company=slug, kind=KIND, limit=limit)]


def view(store, slug: str, stopping: bool = False) -> dict:
    """The four fields `summary` reports about the run, or an empty dict if there was never one.

    `stopping` is passed in rather than read: it is true the moment a cancel is *requested*, and
    the request may be a column (somebody else asked) or an in-process event (this console's own
    click, which lands microseconds earlier). The caller knows which it has.
    """
    running = store.running_job(KIND, slug)
    if running:
        return job_view(running, stopping=stopping)
    recent = store.list_jobs(company=slug, kind=KIND, limit=1)
    return job_view(recent[0]) if recent else {}


def job_view(job: dict, stopping: bool = False) -> dict:
    running = job["state"] == jobs_store.RUNNING
    result = job.get("result") if job["state"] == jobs_store.DONE else _ended(job)
    return {
        "running": running,
        "loop": bool((job.get("params") or {}).get("loop")),
        "result": None if running else result,
        "job": job["id"],
        "stopping": running and (stopping or bool(job.get("cancel_requested"))),
    }


def _ended(job: dict) -> dict:
    """What to report for a run that stopped without completing.

    `interrupted` is the one this whole table exists for: the process that was running it went
    away. Saying so is the plan's own rule — "interrompu, relance-le" is honest and a silent
    resume is a lie about what happened.
    """
    if job["state"] == jobs_store.INTERRUPTED:
        return {
            "state": job["state"],
            "error": "The console stopped while this run was in progress. Nothing was resumed; "
            "start it again when you are ready.",
        }
    # Cancelled and failed both carry whatever the worker managed to record, alongside the state
    # a client switches on. Written as one branch because it is one: the first version had two
    # identical ones, which reads as a distinction that does not exist.
    return {"state": job["state"], **(job.get("result") or {})}
