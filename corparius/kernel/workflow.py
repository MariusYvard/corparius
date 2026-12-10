"""Versioned contracts for resumable, local business workflows."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

_IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]{0,62}")


def fingerprint(value: object) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class StepOutput:
    """Optional measurement from a model-backed step."""

    output: dict
    provider: str
    model: str
    tokens: int
    attempts: int = 1


@dataclass(frozen=True)
class Step:
    """A repeatable transformation. It must perform no external side effects."""

    name: str
    run: Callable[[dict], dict | StepOutput]
    requires: tuple[str, ...]
    produces: tuple[str, ...]
    approval: bool = False
    contract_ref: str = ""
    simulated_delivery: bool = False
    effect_output: str = ""
    agent: str = ""

    def contract(self) -> dict:
        contract = {
            "name": self.name,
            "requires": list(self.requires),
            "produces": list(self.produces),
            "approval": self.approval,
        }
        if self.contract_ref:
            contract["contract_ref"] = self.contract_ref
        if self.simulated_delivery:
            contract["simulated_delivery"] = True
        if self.effect_output:
            contract["effect_output"] = self.effect_output
        if self.agent:
            contract["agent"] = self.agent
        return contract


@dataclass(frozen=True)
class Workflow:
    name: str
    version: int
    inputs: tuple[str, ...]
    steps: tuple[Step, ...]

    def __post_init__(self) -> None:
        if (
            not _IDENTIFIER.fullmatch(self.name)
            or type(self.version) is not int
            or self.version < 1
        ):
            raise ValueError("Invalid workflow name or version")
        if not self.steps or len({step.name for step in self.steps}) != len(self.steps):
            raise ValueError("A workflow requires uniquely named steps")
        available = set(self.inputs)
        if len(available) != len(self.inputs) or not all(
            _IDENTIFIER.fullmatch(x) for x in available
        ):
            raise ValueError("Invalid workflow inputs")
        reviewed: set[str] = set()
        for step in self.steps:
            if not _IDENTIFIER.fullmatch(step.name) or not callable(step.run):
                raise ValueError("Invalid workflow step")
            if step.agent and (not _IDENTIFIER.fullmatch(step.agent) or not step.contract_ref):
                raise ValueError("An agent step must identify its versioned contract")
            if not set(step.requires) <= available or len(set(step.requires)) != len(step.requires):
                raise ValueError(f"{step.name} requires unavailable or duplicate input")
            if step.simulated_delivery and (
                step.approval or len(step.requires) != 1 or step.requires[0] not in reviewed
            ):
                raise ValueError(f"{step.name} must consume an approved output")
            outputs = set(step.produces)
            if not outputs or len(outputs) != len(step.produces) or outputs & available:
                raise ValueError(f"{step.name} must declare new, unique outputs")
            if not all(_IDENTIFIER.fullmatch(key) for key in outputs):
                raise ValueError(f"{step.name} declares an invalid output name")
            if step.effect_output and (not step.approval or step.effect_output not in outputs):
                raise ValueError(f"{step.name} must review its declared effect output")
            available.update(outputs)
            if step.approval:
                reviewed.update((step.effect_output,) if step.effect_output else outputs)

    def contract(self) -> dict:
        return {
            "name": self.name,
            "version": self.version,
            "inputs": list(self.inputs),
            "steps": [step.contract() for step in self.steps],
        }


def require_fields(payload: object, fields: tuple[str, ...]) -> dict:
    if not isinstance(payload, Mapping) or payload.keys() != set(fields):
        raise ValueError("Expected fields: " + ", ".join(fields))
    # Copy nested containers and reject non-JSON values at the boundary.
    return json.loads(json.dumps(dict(payload), ensure_ascii=False, allow_nan=False))


def simulated_intent(payload: object) -> dict:
    intent = require_fields(payload, ("operation", "destination", "arguments"))
    if intent["operation"] != "send-message" or not isinstance(intent["arguments"], dict):
        raise ValueError("Invalid simulated operation")
    destination = intent["destination"]
    if not isinstance(destination, str) or not re.fullmatch(
        r"[a-zA-Z0-9._-]{1,80}@example\.invalid", destination
    ):
        raise ValueError("The simulation requires an example.invalid destination")
    return intent


@dataclass(frozen=True)
class WorkflowEvent:
    source: str
    event_id: str
    payload: dict

    def envelope(self) -> dict:
        for value in (self.source, self.event_id):
            if not isinstance(value, str) or not value.strip() or len(value) > 160:
                raise ValueError("Invalid event source or identifier")
        if not isinstance(self.payload, dict):
            raise ValueError("An event payload must be a JSON object")
        return require_fields(
            {"source": self.source, "event_id": self.event_id, "payload": self.payload},
            ("source", "event_id", "payload"),
        )

    def reference(self) -> dict:
        event = self.envelope()
        return {
            "schema_version": 1,
            "source": event["source"],
            "event_id": event["event_id"],
            "payload_sha256": fingerprint(event["payload"]),
        }
