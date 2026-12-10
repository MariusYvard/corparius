"""Durable idempotency receipts for the local simulated recipient."""

from __future__ import annotations

import time


def accept(store, kind: str, key: str, payload_sha256: str, company: str = "") -> tuple[dict, bool]:
    row = store.start_job(
        kind,
        company,
        idempotency_key=key,
        initial_result={
            "effect_key": key,
            "accepted_at": time.time(),
            "draft_sha256": payload_sha256,
            "simulated": True,
        },
    )
    accepted = store.job(row["id"])
    if (
        accepted is None
        or accepted["kind"] != kind
        or accepted["company"] != company
        or accepted["result"]["draft_sha256"] != payload_sha256
    ):
        raise RuntimeError("The simulated recipient lost a committed receipt")
    return accepted["result"], row["created"]
