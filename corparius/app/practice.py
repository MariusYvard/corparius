"""A deterministic exercise with its own local checkpoint and no tool dispatch."""

from __future__ import annotations

from typing import TypedDict

# The colon cannot occur in a company slug.
KEY = "@practice:bike-workshop:v1"
TRANSITIONS = {
    ("welcome", "create"): "ready",
    ("ready", "run"): "review",
    ("review", "approve"): "approved",
    ("review", "reject"): "rejected",
    ("approved", "restart"): "ready",
    ("rejected", "restart"): "ready",
}


class Checkpoint(TypedDict):
    version: int
    stage: str


def view(store) -> Checkpoint:
    row = store.load_state(KEY)
    return {"version": row.get("version", 0), "stage": row.get("stage", "welcome")}


def advance(store, action: str, version: int) -> Checkpoint | None:
    current = store.load_state(KEY)
    if current.get("version", 0) != version:
        return None
    stage = TRANSITIONS.get((current.get("stage", "welcome"), action))
    if stage is None:
        return None
    updated: Checkpoint = {"version": version + 1, "stage": stage}
    return updated if store.replace_state(KEY, current, dict(updated)) else None
