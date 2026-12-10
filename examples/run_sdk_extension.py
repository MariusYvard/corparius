"""Run the installed invoice extension through the public SDK and HTTP API."""

import json
import os
import tempfile
from pathlib import Path
from threading import Thread

from corparius_workflow_example import invoice

from corparius import __version__, plugins
from corparius.api.server import build_server, drain_and_close
from corparius.company import seed_examples
from corparius.config import cfg
from corparius.config.settings import Settings
from corparius.sdk import WorkflowClient
from corparius.sdk import test_module as verify_module


def run_demo(home: Path) -> dict:
    env_file = home / ".env"
    os.environ.update(
        CORP_HOME=str(home),
        CORP_DATA_PATH=str(home / "data"),
        CORP_LLM_MOCK="true",
        CORP_CLOUD_ENABLED="false",
        CORP_UPDATE_CHECK="false",
        CORP_SECRET_KEY="",
        CORP_SECRET_KEY_FILE="",
        CORP_UI_TOKEN="",
        CORP_UI_ALLOWED_HOSTS="",
        CORP_PLUGINS_ENABLED="true",
        CORP_PLUGINS="invoice-review-example",
        CORP_PLUGINS_ALLOW_UNVERIFIED="true",
    )
    cfg.set_dotenv_path(env_file)
    seed_examples()
    plugins.load()
    inputs = {"total_cents": 40000}
    expected = {"invoice_summary": {"total_cents": 40000, "currency": "EUR"}}
    verify_module(invoice, inputs, expected)

    server = build_server(Settings(), host="127.0.0.1", port=0, env_file=env_file)
    worker = Thread(target=server.serve_forever)
    worker.start()
    try:
        client = WorkflowClient(f"http://127.0.0.1:{server.server_port}")
        catalogue = client.catalogue("example")
        assert any(item["name"] == invoice.name for item in catalogue["definitions"])
        run = client.start(
            "example", invoice.name, invoice.version, inputs, idempotency_key="demo-invoice-400"
        )
        assert (
            client.start(
                "example", invoice.name, invoice.version, inputs, idempotency_key="demo-invoice-400"
            )["id"]
            == run["id"]
        )
        review = client.advance(run)
        assert review["state"] == "review" and review["steps"][-1]["output"] == expected
        done = client.decide(review, "approve")
        assert done["state"] == "completed"
        assert client.read("example", done["id"]) == done
        return {
            "corparius": __version__,
            "module": invoice.name,
            "input_schema": invoice.manifest()["input_schema"],
            "output": done["steps"][-1]["output"],
            "decision": done["steps"][-1]["decision"]["action"],
            "state": done["state"],
        }
    finally:
        server.shutdown()
        worker.join()
        server.server_close()
        drain_and_close(server.RequestHandlerClass.state)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="corparius-sdk-") as directory:
        try:
            result = run_demo(Path(directory))
        finally:
            cfg.invalidate()
    print(json.dumps(result, indent=2))
