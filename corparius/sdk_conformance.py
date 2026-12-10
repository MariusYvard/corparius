"""Replay a connector snapshot and check the event contract on synthetic cases."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from uuid import uuid4

from .kernel.workflow import WorkflowEvent
from .sdk_client import WorkflowClientError, WorkflowRun

SubmitEvent = Callable[[WorkflowEvent], WorkflowRun]


def reconcile_events(
    submit: SubmitEvent, snapshot: Iterable[WorkflowEvent]
) -> dict[tuple[str, str], WorkflowRun]:
    """Submit an authoritative snapshot, in any order.

    On failure, restart from the same snapshot. Already committed deliveries
    retain their run ID. Ordering rules for a business entity belong to its connector.
    """
    runs = {}
    for event in snapshot:
        runs[event.source, event.event_id] = submit(event)
    return runs


def check_event_connector(submit: SubmitEvent) -> dict[str, str]:
    """Run synthetic conformance checks against a disposable test company.

    The receiving workflow must accept a single source input. This creates
    three persistent runs and leaves their checkpoints ready for inspection.
    """
    source = f"conformance-{uuid4().hex}"
    first, missing, last = (
        WorkflowEvent(source, str(index), {"reference": f"case-{index}"}) for index in range(1, 4)
    )
    newest = submit(last)
    oldest = submit(first)
    if submit(last)["id"] != newest["id"]:
        raise AssertionError("A duplicate event created another run")
    runs = reconcile_events(submit, (first, missing, last))
    result = {event_id: run["id"] for (_, event_id), run in runs.items()}
    if result["1"] != oldest["id"] or result["3"] != newest["id"]:
        raise AssertionError("Reconciliation replaced a committed run")
    if len(set(result.values())) != 3:
        raise AssertionError("Distinct events must have separate runs")
    for event in (first, missing, last):
        run = runs[event.source, event.event_id]
        if run.get("event_ref") != event.reference():
            raise AssertionError("The workflow did not preserve the source envelope")
    try:
        submit(WorkflowEvent(source, first.event_id, {"reference": "changed"}))
    except WorkflowClientError as exc:
        if exc.status != 409:
            raise
    else:
        raise AssertionError("An event ID was reused with a different payload")
    return result
