"""HTTP client for the versioned Corparius workflow API."""

from __future__ import annotations

import json
from typing import Any, Literal, TypedDict, cast
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .kernel.workflow import WorkflowEvent


class _OptionalRunFields(TypedDict, total=False):
    source_ref: dict[str, str]
    event_ref: dict[str, Any]


class WorkflowRun(_OptionalRunFields):
    id: str
    company: str
    version: int
    state: Literal["ready", "review", "completed", "rejected"]
    plan: dict[str, Any]
    plan_sha256: str
    inputs: dict[str, Any]
    inputs_sha256: str
    steps: list[dict[str, Any]]


class WorkflowClientError(RuntimeError):
    def __init__(self, status: int, code: str, message: str, detail: dict | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.detail = detail or {}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class WorkflowClient:
    """A synchronous client. The caller decides when to retry or approve."""

    def __init__(self, base_url: str, token: str = "", *, timeout: float = 15):
        url = urlsplit(base_url)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
            or (url.scheme == "http" and url.hostname not in ("127.0.0.1", "::1", "localhost"))
        ):
            raise ValueError("Use HTTPS or a loopback HTTP address")
        if timeout <= 0:
            raise ValueError("Timeout must be positive")
        self._url = base_url.rstrip("/") + "/api/v1/workflows"
        self._token = token
        self._timeout = timeout
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def _request(
        self,
        company: str,
        *,
        run_id: str = "",
        source_id: str = "",
        body: dict | None = None,
        key: str = "",
    ) -> dict:
        headers = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        if key:
            headers["Idempotency-Key"] = key
        endpoint = self._url
        if body is None:
            query = {"company": company}
            if run_id:
                query["id"] = run_id
            if source_id:
                query["source_id"] = source_id
            endpoint += "?" + urlencode(query)
            request = Request(endpoint, headers=headers)
        else:
            headers["Content-Type"] = "application/json"
            data = json.dumps({**body, "company": company}, allow_nan=False).encode("utf-8")
            request = Request(endpoint, data=data, headers=headers, method="POST")
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                payload = json.load(response)
        except HTTPError as exc:
            with exc:
                try:
                    error = json.load(exc).get("error", {})
                except (ValueError, AttributeError):
                    error = {}
            if not isinstance(error, dict):
                error = {}
            raise WorkflowClientError(
                exc.code,
                error.get("code", "http_error"),
                error.get("message", f"HTTP {exc.code}"),
                error.get("detail"),
            ) from exc
        except (URLError, TimeoutError) as exc:
            raise WorkflowClientError(
                0, "transport", "The Corparius request did not complete"
            ) from exc
        except ValueError as exc:
            raise WorkflowClientError(
                0, "invalid_response", "Corparius returned invalid JSON"
            ) from exc
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise WorkflowClientError(0, "invalid_response", "Unexpected Corparius response")
        return payload

    def catalogue(self, company: str) -> dict:
        return self._request(company)

    def read(self, company: str, run_id: str) -> WorkflowRun:
        return cast(WorkflowRun, self._request(company, run_id=run_id)["run"])

    def save_source(self, company: str, name: str, content: dict) -> dict:
        body = {"action": "record-source", "name": name, "content": content}
        return self._request(company, body=body)["source"]

    def read_source(self, company: str, source_id: str) -> dict:
        return self._request(company, source_id=source_id)["source"]

    def start(
        self,
        company: str,
        name: str,
        version: int,
        inputs: dict,
        *,
        idempotency_key: str,
        source_id: str = "",
    ) -> WorkflowRun:
        if not idempotency_key:
            raise ValueError("Provide a stable idempotency key before starting a workflow")
        body = {
            "action": "start",
            "name": name,
            "version": version,
            "inputs": inputs,
            "source_id": source_id,
        }
        return cast(WorkflowRun, self._request(company, body=body, key=idempotency_key)["run"])

    def receive_event(
        self, company: str, name: str, version: int, event: WorkflowEvent
    ) -> WorkflowRun:
        body = {
            "action": "receive-event",
            "name": name,
            "version": version,
            "event": event.envelope(),
        }
        return cast(WorkflowRun, self._request(company, body=body)["run"])

    def advance(self, run: WorkflowRun) -> WorkflowRun:
        body = {"action": "advance", "id": run["id"], "version": run["version"]}
        return cast(WorkflowRun, self._request(run["company"], body=body)["run"])

    def decide(self, run: WorkflowRun, decision: Literal["approve", "reject"]) -> WorkflowRun:
        if run["state"] != "review":
            raise ValueError("The workflow must be awaiting review")
        body = {
            "action": decision,
            "id": run["id"],
            "version": run["version"],
            "output_sha256": run["steps"][-1]["output_sha256"],
            "intent_sha256": run["steps"][-1].get("approval_request", {}).get("sha256", ""),
        }
        return cast(WorkflowRun, self._request(run["company"], body=body)["run"])
