from types import SimpleNamespace

import pytest

from corparius import backup
from corparius.app import deliverables, evaluation, practice, processes
from corparius.app.errors import Refused
from corparius.kernel.records import LLMResult, Usage
from corparius.store import Store


def test_modes_keep_simulation_and_local_provider_evidence_separate(tmp_path, monkeypatch):
    settings = SimpleNamespace(llm_mock=True)
    with Store(str(tmp_path)) as store:
        fixture = evaluation.run(store, settings, "fixture")
        assert fixture["suite"] == "brief-contract-v1"
        assert fixture["status"] == "passed"
        assert len(fixture["checks"]) == 4
        assert fixture["provider"] is None
        with pytest.raises(Refused, match="disable simulation"):
            evaluation.run(store, settings, "local")

        def fake_generate(_settings, source, lang):
            assert source == evaluation.SYNTHETIC_SOURCE
            assert lang == "en"
            return LLMResult(
                '{"summary":"Saturday, 10:00","points":["Register by Friday"]}',
                Usage(28, 12),
                "test-local",
                "ollama",
            )

        monkeypatch.setattr(deliverables, "generate", fake_generate)
        settings.llm_mock = False
        local = evaluation.run(store, settings, "local")
        assert local["status"] == "passed"
        assert local["provider"] == "ollama"
        assert local["tokens"] == 40
        assert [x["mode"] for x in evaluation.recent(store)] == ["local", "fixture"]


def test_backup_restores_operator_checkpoint_and_versioned_evidence(tmp_path, monkeypatch):
    home = tmp_path / "before #1"
    monkeypatch.setenv("CORP_HOME", str(home))
    docs = deliverables.documents.folder("bikes")
    docs.mkdir(parents=True)
    (docs.parent / "company.yaml").write_text(
        "name: Bikes\noffer:\n  product: Repairs\n", encoding="utf-8"
    )
    (docs / "note.md").write_text("Approved cycle", encoding="utf-8")
    with Store(str(home / "data")) as store:
        brief = deliverables.produce(
            store, SimpleNamespace(llm_mock=True), "bikes", "note.md", lang="en"
        )
        waiting = processes.start(store, "bikes", brief["id"])
        approved = processes.advance(store, "bikes", waiting["id"], 1, "approve")
        demo = practice.advance(store, "create", 0)
        report = evaluation.run(store, None, "fixture")
        archive = backup.make_backup(str(home / "data"))

    incoming = tmp_path / "after"
    monkeypatch.setenv("CORP_HOME", str(incoming))
    backup.restore(archive, str(incoming / "data"), keep_current=False)
    with Store(str(incoming / "data")) as restored:
        assert deliverables.recent(restored, "bikes") == [brief]
        assert processes.recent(restored, "bikes") == [approved]
        assert practice.view(restored) == demo
        assert evaluation.recent(restored)[0]["id"] == report["id"]
        final = processes.advance(restored, "bikes", waiting["id"], 2, "finalize")
        assert final and final["handoff"]["brief"]["summary"] == "Approved cycle"
