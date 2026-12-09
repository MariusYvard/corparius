import hashlib
import json
from types import SimpleNamespace

import pytest

from corparius.app import deliverables
from corparius.app.errors import Refused
from corparius.kernel.records import LLMResult, Usage
from corparius.store import Store


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path / "documents"
    monkeypatch.setattr(deliverables.documents, "folder", lambda company: root / company)
    company = root / "bikes"
    (company / "first").mkdir(parents=True)
    (company / "second").mkdir()
    (company / "first" / "note.md").write_text("First workshop", encoding="utf-8")
    (company / "second" / "note.md").write_text("Second workshop", encoding="utf-8")
    return company


def test_source_versions_and_same_names_survive_replacement(tmp_path, library):
    settings = SimpleNamespace(llm_mock=True)
    with Store(str(tmp_path / "database")) as store:
        first = deliverables.produce(store, settings, "bikes", "first/note.md", lang="en", key="1")
        (library / "first" / "note.md").write_text("Updated workshop", encoding="utf-8")
        retry = deliverables.produce(store, settings, "bikes", "first/note.md", lang="en", key="1")
        assert retry == first
        revised = deliverables.produce(store, settings, "bikes", "first/note.md", lang="en")
        other = deliverables.produce(store, settings, "bikes", "second/note.md", lang="en")
        assert other["source"]["path"] != first["source"]["path"]
        assert revised["source"]["sha256"] != first["source"]["sha256"]
        assert first["source"]["sha256"] == hashlib.sha256(b"First workshop").hexdigest()
        assert first["result"]["brief"]["summary"] == "First workshop"
        assert [x["id"] for x in deliverables.recent(store, "bikes")] == [
            other["id"],
            revised["id"],
            first["id"],
        ]
        assert deliverables.recent(store, "another") == []
        with pytest.raises(Refused, match="readable"):
            deliverables.produce(store, settings, "another", "../bikes/first/note.md", lang="en")


def test_model_receives_snapshotted_source_and_invalid_shape_is_visible(
    tmp_path, library, monkeypatch
):
    settings = SimpleNamespace(llm_mock=False, local_model="test:small")

    def generate(_self, messages, *, model, max_tokens):
        assert model == "local:test:small"
        assert max_tokens == 650
        assert [part["role"] for part in messages] == ["system", "user"]
        assert json.loads(messages[1]["content"])["document"]["text"] == "First workshop"
        return LLMResult('{"summary": false, "points": []}', Usage(14, 6), "test:small", "ollama")

    monkeypatch.setattr(deliverables.HybridRouter, "__init__", lambda self, settings: None)
    monkeypatch.setattr(deliverables.HybridRouter, "generate", generate)
    with Store(str(tmp_path / "database")) as store:
        result = deliverables.produce(store, settings, "bikes", "first/note.md", lang="fr")
        assert result["state"] == "failed"
        assert result["result"]["error"] == "invalid_output"
        assert result["result"]["tokens"] == 20
        assert result["source"]["text"] == "First workshop"
