from types import SimpleNamespace

import pytest

from corparius.app import deliverables, processes
from corparius.app.errors import Refused
from corparius.store import Store


def test_process_resumes_and_finishes_once_with_its_pinned_version(tmp_path, monkeypatch):
    root = tmp_path / "source"
    root.mkdir()
    path = root / "notes.md"
    path.write_text("Version one", encoding="utf-8")
    monkeypatch.setattr(deliverables.documents, "folder", lambda company: root)
    settings = SimpleNamespace(llm_mock=True)
    data = str(tmp_path / "database")
    with Store(data) as store:
        original = deliverables.produce(store, settings, "workshop", path.name, lang="en")
        first = processes.start(store, "workshop", original["id"])
        assert processes.start(store, "workshop", original["id"]) == first
        assert processes.advance(store, "workshop", first["id"], 1, "finalize") is None

    path.write_text("Version two", encoding="utf-8")
    with Store(data) as store:
        newer = deliverables.produce(store, settings, "workshop", path.name, lang="en")
        assert processes.recent(store, "workshop") == [first]
        with pytest.raises(Refused, match="unavailable"):
            processes.advance(store, "other", first["id"], 1, "approve")
        approved = processes.advance(store, "workshop", first["id"], 1, "approve")
        assert approved and approved["stage"] == "approved"
        assert processes.advance(store, "workshop", first["id"], 1, "reject") is None

    with Store(data) as store:
        completed = processes.advance(store, "workshop", first["id"], 2, "finalize")
        assert completed
        assert completed["stage"] == "completed"
        assert completed["handoff"]["brief"]["summary"] == "Version one"
        assert completed["handoff"]["source"]["id"] == original["id"] != newer["id"]
        assert processes.advance(store, "workshop", first["id"], 2, "finalize") is None
        next_review = processes.start(store, "workshop", newer["id"])
        rejected = processes.advance(store, "workshop", next_review["id"], 1, "reject")
        assert rejected and rejected["stage"] == "rejected"
        assert "handoff" not in rejected
        assert processes.advance(store, "workshop", next_review["id"], 2, "finalize") is None
