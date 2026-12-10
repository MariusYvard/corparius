"""A synthetic case passed from intake to customer care with a versioned contract."""

from __future__ import annotations

from ..sdk import Module, Step, Workflow


def _triage(inputs: dict) -> dict:
    source = inputs["source"]
    reference = source.get("reference")
    destination = source.get("destination")
    if not isinstance(reference, str) or not reference.strip() or len(reference) > 80:
        raise ValueError("A case reference is required")
    if not isinstance(destination, str):
        raise ValueError("A case destination is required")
    return {"case_reference": reference, "destination": destination}


def _draft(inputs: dict) -> dict:
    reference = inputs["case_reference"]
    return {
        "intent": {
            "operation": "send-message",
            "destination": inputs["destination"],
            "arguments": {
                "reference": reference,
                "body": f"We are reviewing your report for parcel {reference}.",
            },
        }
    }


def fixture(reference: str = "A-104") -> dict:
    return {"reference": reference, "destination": "customer@example.invalid"}


TRIAGE = Module(
    "triage-case",
    1,
    (("source", "object"),),
    (("case_reference", "string"), ("destination", "string")),
    _triage,
)
DRAFT = Module(
    "draft-action",
    1,
    TRIAGE.outputs,
    (("intent", "object"),),
    _draft,
)
WORKFLOW = Workflow(
    "portfolio-case",
    1,
    ("source",),
    (
        TRIAGE.step(agent="intake"),
        DRAFT.step(approval=True, agent="customer-care", effect_output="intent"),
        Step(
            "deliver-action",
            lambda inputs: {"delivered": inputs["intent"]["destination"]},
            ("intent",),
            ("delivered",),
            simulated_delivery=True,
        ),
    ),
)
