"""Stop a disposable workflow worker after the simulated recipient commits."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from corparius import __version__
from corparius.app import workflow_catalogue, workflows
from corparius.config import cfg
from corparius.store import Store

COMPANY = "demo"
CRASH_EXIT = 73
_CRASH = """
import os
import sys

from corparius.app import workflow_catalogue, workflows
from corparius.store import Store

directory, company, run_id, version, exit_code = sys.argv[1:]
with Store(directory) as store:
    workflows.advance(
        store, company, run_id, int(version), workflow_catalogue.definition("complaint", 1),
        after_acceptance=lambda: os._exit(int(exit_code)),
    )
"""


def run_demo(directory: str) -> dict:
    plan = workflow_catalogue.definition("complaint", 1)
    with Store(directory) as store:
        first = workflows.save_source(store, COMPANY, "parcel", {"reference": "A-104"})
        run = workflows.start(store, COMPANY, plan, {}, source_id=first["id"])
        review = workflows.advance(store, COMPANY, run["id"], run["version"], plan)
        second = workflows.save_source(store, COMPANY, "parcel", {"reference": "A-105"})
        assert review and review["state"] == "review"
        approved = workflows.decide(
            store,
            COMPANY,
            run["id"],
            review["version"],
            "approve",
            review["steps"][-1]["output_sha256"],
        )
        assert approved and approved["state"] == "ready"

    stopped = subprocess.run(
        [
            sys.executable,
            "-c",
            _CRASH,
            directory,
            COMPANY,
            run["id"],
            str(approved["version"]),
            str(CRASH_EXIT),
        ],
        cwd=directory,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if stopped.returncode != CRASH_EXIT:
        raise RuntimeError(f"Worker did not reach the crash point: {stopped.stderr}")

    with Store(directory) as store:
        checkpoint = workflows.read(store, COMPANY, run["id"])
        accepted = store.list_jobs(kind=workflows.DELIVERY, company=COMPANY)
        assert checkpoint == approved and len(accepted) == 1
        completed = workflows.advance(store, COMPANY, run["id"], checkpoint["version"], plan)
        assert completed and completed["state"] == "completed"
        assert completed["source_ref"]["id"] == first["id"] != second["id"]
        assert completed["steps"][0] == approved["steps"][0]
        receipt = completed["steps"][-1]["delivery"]
        assert receipt == {**accepted[0]["result"], "recovered": True}
        assert store.list_jobs(kind=workflows.DELIVERY, company=COMPANY) == accepted

    return {
        "corparius": __version__,
        "run_id": run["id"],
        "worker_exit": stopped.returncode,
        "state_after_crash": checkpoint["state"],
        "state_after_resume": completed["state"],
        "source_used": first["content"]["reference"],
        "newer_source": second["content"]["reference"],
        "simulated_acceptances": len(accepted),
        "recovered": receipt["recovered"],
        "receipt": receipt,
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="corparius-recovery-") as directory:
        os.environ.update(CORP_HOME=directory, CORP_DATA_PATH=directory)
        cfg.set_dotenv_path(Path(directory) / ".env")
        try:
            result = run_demo(directory)
        finally:
            cfg.invalidate()
    print(json.dumps(result, indent=2))
