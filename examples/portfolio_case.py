"""Reproduce the portfolio case with a real process exit and two SQLite databases."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from corparius.app import portfolio, workflows
from corparius.sdk import WorkflowEvent
from corparius.store import Store

COMPANY = "demo"
CRASH_EXIT = 73
WORKER = """
import os
import sys

from corparius.app import portfolio, workflows
from corparius.store import Store

directory, company, run_id, version, status = sys.argv[1:]
with Store(directory) as store:
    workflows.advance(
        store, company, run_id, int(version), portfolio.WORKFLOW,
        after_acceptance=lambda: os._exit(int(status)),
    )
"""


def run_demo(directory: Path) -> dict:
    plan = portfolio.WORKFLOW
    event = WorkflowEvent("showcase-form", "1", portfolio.fixture())
    with Store(str(directory)) as store:
        run = workflows.start(store, COMPANY, plan, {"source": event.payload}, event=event)
        replay = workflows.start(store, COMPANY, plan, {"source": event.payload}, event=event)
        assert replay["id"] == run["id"]
        triaged = workflows.advance(store, COMPANY, run["id"], run["version"], plan)
        review = workflows.advance(store, COMPANY, run["id"], triaged["version"], plan)
        assert review["state"] == "review"
        draft = review["steps"][-1]
        approved = workflows.decide(
            store,
            COMPANY,
            run["id"],
            review["version"],
            "approve",
            draft["output_sha256"],
            actor="demo-reviewer",
            intent_sha256=draft["approval_request"]["sha256"],
        )
        assert approved and approved["state"] == "ready"

    stopped = subprocess.run(
        [
            sys.executable,
            "-c",
            WORKER,
            str(directory),
            COMPANY,
            run["id"],
            str(approved["version"]),
            str(CRASH_EXIT),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if stopped.returncode != CRASH_EXIT:
        raise RuntimeError(f"Worker did not reach the crash point: {stopped.stderr}")

    with Store(str(directory / "simulated-recipient")) as recipient:
        before = recipient.list_jobs(kind=workflows.DELIVERY, company=COMPANY)
    with Store(str(directory)) as store:
        checkpoint = workflows.read(store, COMPANY, run["id"])
        assert checkpoint == approved and len(before) == 1
        final = workflows.advance(store, COMPANY, run["id"], checkpoint["version"], plan)
        assert final and final["state"] == "completed"
        assert not store.list_jobs(kind=workflows.DELIVERY)
    with Store(str(directory / "simulated-recipient")) as recipient:
        after = recipient.list_jobs(kind=workflows.DELIVERY, company=COMPANY)
    delivery = final["steps"][-1]["delivery"]
    assert before == after and delivery == {**before[0]["result"], "recovered": True}
    return {
        "run_id": final["id"],
        "workflow_version": final["plan"]["version"],
        "plan_sha256": final["plan_sha256"],
        "event": final["event_ref"],
        "duplicate_run_id": replay["id"],
        "handoffs": final["steps"][1]["handoffs"],
        "decision": final["steps"][1]["decision"],
        "worker_exit": stopped.returncode,
        "state_after_crash": checkpoint["state"],
        "state_after_resume": final["state"],
        "recipient_records": len(after),
        "receipt": delivery,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, help="new directory in which to retain evidence")
    args = parser.parse_args()
    if args.directory:
        directory = args.directory.resolve()
        directory.mkdir(parents=True, exist_ok=False)
        result = run_demo(directory)
    else:
        with TemporaryDirectory(prefix="corparius-portfolio-") as directory_name:
            result = run_demo(Path(directory_name))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
