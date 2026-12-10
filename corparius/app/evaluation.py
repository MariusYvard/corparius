"""Reproducible brief checks over synthetic inputs and a local-model probe."""

from __future__ import annotations

from ..providers.llm import UNREACHABLE
from . import deliverables, workflow_evaluation
from .errors import Refused

KIND = "brief_evaluation"
SUITE = "brief-contract-v1"
CASES = (
    ("structured", '{"summary":"Saturday workshop","points":["Starts at 10:00"]}', True),
    ("wrong_type", '{"summary":12,"points":["Starts at 10:00"]}', False),
    ("empty_points", '{"summary":"Saturday workshop","points":[]}', False),
    ("no_json", "Saturday workshop, starts at 10:00", False),
)
SYNTHETIC_SOURCE = {
    "path": "synthetic-workshop.txt",
    "text": "The bicycle workshop is on Saturday at 10:00. Register by Friday. Bring your bike.",
}


def recent(store) -> list[dict]:
    return [
        {"id": job["id"], "started_at": job["started_at"], **job["result"]}
        for job in store.list_jobs(kind=KIND, limit=20)
    ]


def run(store, settings, mode: str) -> dict:
    if mode == "workflow-fixture":
        report = workflow_evaluation.run()
        saved = store.start_job(KIND, initial_result=report)
        return {"id": saved["id"], **report}
    evidence: dict = {"provider": None, "model": None, "tokens": None}
    checks = []
    status = "passed"
    if mode == "fixture":
        for name, response, expected in CASES:
            actual = deliverables.parse(response) is not None
            checks.append({"id": name, "passed": actual == expected})
    elif mode == "local":
        if settings.llm_mock:
            raise Refused("disable simulation before checking a local model")
        try:
            answer = deliverables.generate(settings, SYNTHETIC_SOURCE, "en")
        except UNREACHABLE:
            status = "unavailable"
        else:
            if answer.provider == "mock":
                raise Refused("the provider returned a simulated result")
            evidence = {
                "provider": answer.provider,
                "model": answer.model,
                "tokens": answer.usage.total,
            }
            brief = deliverables.parse(answer.text)
            checks.append({"id": "structured", "passed": brief is not None})
            text = " ".join([brief["summary"], *brief["points"]]).lower() if brief else ""
            checks.append({"id": "deadline", "passed": "friday" in text})
            checks.append(
                {"id": "time", "passed": any(s in text for s in ("10:00", "10 am", "10 a.m."))}
            )
    else:
        raise Refused("evaluation mode must be fixture, workflow-fixture or local")
    if not all(check["passed"] for check in checks):
        status = "failed"
    report = {"suite": SUITE, "mode": mode, "status": status, "checks": checks, **evidence}
    saved = store.start_job(KIND, initial_result=report)
    return {"id": saved["id"], **report}
