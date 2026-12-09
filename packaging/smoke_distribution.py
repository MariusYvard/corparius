"""Verify the refonte routes on an isolated, installed instance in simulation mode."""

from __future__ import annotations

import argparse
import base64
import json
import uuid
from urllib.request import ProxyHandler, Request, build_opener


def smoke(port: int, previous_run: str = "") -> dict:
    base = f"http://127.0.0.1:{port}"
    client = build_opener(ProxyHandler({}))

    def load(path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json", "Origin": base} if data is not None else {}
        with client.open(Request(base + path, data=data, headers=headers), timeout=15) as response:
            return response.read()

    def api(path, body=None):
        return json.loads(load("/api/v1/" + path, body))

    assert b"/app/console.js" in load("/")
    for asset in ("console.js", "console-Deliverables.js", "console-Evaluation.js"):
        assert load("/app/" + asset), asset
    assert "example" in api("companies")["companies"]
    assert api("summary?company=example")["llm_mock"] is True
    if previous_run:
        receipts = api("jobs?company=example")["jobs"]
        assert any(row["id"] == previous_run and row["receipt"]["ticks_run"] for row in receipts)

    practice = api("practice")
    assert practice["stage"] == "welcome", "use a dedicated smoke installation"
    for action, expected in (("create", "ready"), ("run", "review"), ("reject", "rejected")):
        practice = api("practice", {"action": action, "version": practice["version"]})
        assert practice["stage"] == expected

    created = api(
        "companies",
        {
            "name": f"Distribution Smoke {uuid.uuid4().hex[:8]}",
            "product": "Bicycle maintenance",
            "one_liner": "Fictional workshop used to check an installed package",
        },
    )
    company = created["slug"]
    path = "workshop.md"
    text = "Workshop starts at 10:00.\nRegister by Friday."
    encoded = base64.b64encode(text.encode()).decode()
    upload = api("documents", {"company": company, "name": path, "data": encoded})
    assert upload["stored"] is True
    brief = api("deliverables", {"company": company, "path": path})["deliverable"]
    assert brief["state"] == "done" and brief["source"]["text"] == text
    assert brief["result"]["provider"] == "fixture"
    flow = api("processes", {"company": company, "action": "start", "id": brief["id"]})["process"]
    for action in ("approve", "finalize"):
        flow = api(
            "processes",
            {
                "company": company,
                "action": action,
                "id": flow["id"],
                "version": flow["version"],
            },
        )["process"]
    assert flow["handoff"]["source"]["sha256"] == brief["source"]["sha256"]
    report = api("evaluation", {"mode": "fixture"})["report"]
    assert report["status"] == "passed" and report["provider"] is None
    return {
        "company": company,
        "practice": practice["stage"],
        "brief": brief["id"],
        "process": flow["id"],
        "evaluation": report["id"],
        "previous_run": previous_run or None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8600)
    parser.add_argument("--previous-run", default="")
    args = parser.parse_args()
    print(json.dumps(smoke(args.port, args.previous_run), indent=2))
