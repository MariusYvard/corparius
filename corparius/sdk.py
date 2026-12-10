"""Public SDK for trusted Python workflow extensions."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from .kernel.workflow import Step, StepOutput, Workflow, WorkflowEvent, fingerprint, require_fields
from .sdk_client import WorkflowClient, WorkflowClientError, WorkflowRun
from .sdk_conformance import check_event_connector, reconcile_events

__all__ = [
    "SDK_VERSION",
    "Module",
    "Step",
    "StepOutput",
    "Workflow",
    "WorkflowClient",
    "WorkflowClientError",
    "WorkflowEvent",
    "WorkflowRun",
    "check_event_connector",
    "fingerprint",
    "reconcile_events",
    "test_module",
]

SDK_VERSION = 1

_TYPES: dict[str, type] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "object": dict,
    "array": list,
}


def _validate(payload: object, schema: Mapping[str, str]) -> dict:
    checked = require_fields(payload, tuple(schema))
    for name, kind in schema.items():
        value = checked[name]
        if type(value) is _TYPES[kind] or (kind == "number" and type(value) is int):
            continue
        raise ValueError(f"{name} must be a JSON {kind}")
    return checked


def _json_schema(fields: tuple[tuple[str, str], ...]) -> dict:
    return {
        "type": "object",
        "properties": {name: {"type": kind} for name, kind in fields},
        "required": [name for name, _ in fields],
        "additionalProperties": False,
    }


@dataclass(frozen=True)
class Module:
    """A trusted, repeatable business function with a versioned input/output contract."""

    name: str
    version: int
    inputs: tuple[tuple[str, str], ...]
    outputs: tuple[tuple[str, str], ...]
    run: Callable[[dict], dict]

    def __post_init__(self) -> None:
        for fields in (self.inputs, self.outputs):
            if len(dict(fields)) != len(fields) or any(kind not in _TYPES for _, kind in fields):
                raise ValueError("Invalid module fields")
        self.workflow()

    def invoke(self, inputs: dict) -> dict:
        return _validate(self.run(_validate(inputs, dict(self.inputs))), dict(self.outputs))

    def manifest(self) -> dict:
        return {
            "sdk_version": SDK_VERSION,
            "name": self.name,
            "version": self.version,
            "capabilities": ["transform"],
            "input_schema": _json_schema(self.inputs),
            "output_schema": _json_schema(self.outputs),
        }

    def step(self, *, approval: bool = False, agent: str = "", effect_output: str = "") -> Step:
        return Step(
            self.name,
            self.invoke,
            tuple(name for name, _ in self.inputs),
            tuple(name for name, _ in self.outputs),
            approval,
            contract_ref=fingerprint(self.manifest()),
            agent=agent,
            effect_output=effect_output,
        )

    def workflow(self, *, approval: bool = False) -> Workflow:
        return Workflow(
            self.name,
            self.version,
            tuple(name for name, _ in self.inputs),
            (self.step(approval=approval),),
        )


def test_module(module: Module, inputs: dict, expected: dict) -> None:
    """Verify the public contract and a known output without starting Corparius."""
    first = module.invoke(inputs)
    second = module.invoke(inputs)
    if first != expected or first != second:
        raise AssertionError(f"{module.name} returned a different result from the expected fixture")
