"""Synthetic workflows executed by the same versioned runtime."""

from __future__ import annotations

import json

from .. import structured
from ..kernel.workflow import Step, StepOutput, Workflow
from . import portfolio, showcase
from .errors import Refused


def _complaint(inputs: dict) -> StepOutput:
    source = inputs["source"]
    if not isinstance(source, dict) or not isinstance(source.get("reference"), str):
        raise ValueError("A complaint needs a source reference")
    language = source.get("language", "en")
    if not isinstance(language, str) or language not in showcase.CASES:
        raise ValueError("Invalid complaint language")
    fixture = showcase.CASES[language]
    answer = structured.ask(
        showcase.FixtureModel(fixture["response"]),
        [
            {"role": "system", "content": "Draft an acknowledgement from the supplied case."},
            {"role": "user", "content": json.dumps({"case": source}, ensure_ascii=False)},
        ],
        showcase.SCHEMA,
        retries=0,
    )
    if not answer.ok:
        raise ValueError("Invalid demonstration model response")
    provider, _, model = answer.source.partition(":")
    output = {"draft": {"reference": source["reference"], "reply": answer.data["reply"]}}
    return StepOutput(
        output, provider, model, sum(usage.total for usage in answer.usages), answer.attempts
    )


def _quote(inputs: dict) -> dict:
    source = inputs["source"]
    if not isinstance(source, dict) or type(source.get("total_cents")) is not int:
        raise ValueError("A quote needs a total in cents")
    if source["total_cents"] < 0:
        raise ValueError("A quote total must be positive or zero")
    return {"draft": {"total_cents": source["total_cents"], "currency": "EUR"}}


def _handoff(inputs: dict) -> dict:
    return {"handoff": {"reviewed": inputs["draft"]}}


_HANDOFF = Step("handoff", _handoff, ("draft",), ("handoff",))
_CATALOGUE = {
    (workflow.name, workflow.version): workflow
    for workflow in (
        Workflow(
            "complaint",
            1,
            ("source",),
            (
                Step("draft-reply", _complaint, ("source",), ("draft",), approval=True),
                Step("deliver", _handoff, ("draft",), ("handoff",), simulated_delivery=True),
            ),
        ),
        Workflow(
            "quote-review",
            1,
            ("source",),
            (Step("review-quote", _quote, ("source",), ("draft",), approval=True), _HANDOFF),
        ),
        portfolio.WORKFLOW,
    )
}


def definitions() -> list[dict]:
    return [workflow.contract() for workflow in _CATALOGUE.values()]


def register(workflow: Workflow) -> None:
    if not isinstance(workflow, Workflow):
        raise TypeError("Expected a Workflow from corparius.sdk")
    key = (workflow.name, workflow.version)
    if key in _CATALOGUE:
        raise ValueError("This workflow version is already registered")
    _CATALOGUE[key] = workflow


def definition(name: str, version: int) -> Workflow:
    try:
        return _CATALOGUE[name, version]
    except KeyError as exc:
        raise Refused("Unknown workflow or workflow version") from exc
