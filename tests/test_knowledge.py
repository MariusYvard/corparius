import json
from types import SimpleNamespace

from corparius import documents
from corparius.app import knowledge
from corparius.kernel.knowledge import retrieve
from corparius.store import Store

from .test_company_api import server as server  # noqa: F401
from .test_webui import _call


def _notes(slug, files):
    root = documents.folder(slug)
    root.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    return root


def test_company_graph_api_traverses_two_hops_and_invalidates(server):
    root = _notes(
        "acme",
        {
            "origin.md": "# Incident\n\nEscalation threshold is two reports. Read [[Bridge]].",
            "Bridge.md": "# Relay\n\nSee [[Checklist#Handoff|the checklist]].",
            "Checklist.md": "# Handoff\n\nNotify the duty lead.",
            "noise.md": "# Unrelated\n\nCatering menu.",
            ".hidden.md": "Confidential scratch note",
        },
    )
    _, other = _call(server, "POST", "/api/companies", {"name": "Other", "template": "saas"})
    _notes(other["slug"], {"foreign.md": "Escalation threshold is confidential."})

    status, graph = _call(server, "GET", "/api/v1/knowledge?company=acme")
    assert status == 200 and graph["ok"] and "passages" not in graph
    names = {node["id"] for node in graph["nodes"]}
    assert {"doc:origin.md", "doc:Bridge.md", "doc:Checklist.md"} <= names
    assert not {"doc:foreign.md", "doc:.hidden.md"} & names
    assert {"step", "next", "references"} <= {link["relation"] for link in graph["links"]}

    body = {"company": "acme", "question": "What is the escalation threshold?", "generate": True}
    status, response = _call(server, "POST", "/api/v1/knowledge", body)
    assert status == 200 and response["status"] == "evidence"  # mock mode stays local
    assert response["revision"] == graph["revision"]
    hits = {item["source"]: item for item in response["evidence"]}
    assert {"origin.md", "Bridge.md", "Checklist.md"} <= set(hits)
    assert not {"noise.md", "foreign.md"} & hits.keys()
    checklist = hits["Checklist.md"]
    assert checklist["line"] == 1 and "Notify the duty lead" in checklist["text"]
    assert [(edge["source"], edge["target"]) for edge in checklist["via"]] == [
        ("doc:origin.md", "doc:Bridge.md"),
        ("doc:Bridge.md", "doc:Checklist.md"),
    ]
    follow_up = {**body, "question": "And then?"}
    _, without_context = _call(server, "POST", "/api/v1/knowledge", follow_up)
    _, with_context = _call(
        server, "POST", "/api/v1/knowledge", {**follow_up, "previous_question": body["question"]}
    )
    assert without_context["status"] == "insufficient"
    assert any(item["source"] == "Checklist.md" for item in with_context["evidence"])
    assert (
        _call(server, "POST", "/api/v1/knowledge", {**body, "previous_question": ["not text"]})[0]
        == 400
    )

    (root / "Checklist.md").unlink()
    status, updated = _call(server, "POST", "/api/v1/knowledge", body)
    assert status == 200 and updated["revision"] != response["revision"]
    assert "Checklist.md" not in {item["source"] for item in updated["evidence"]}
    assert _call(server, "POST", "/api/v1/knowledge", {**body, "generate": "yes"})[0] == 400
    assert _call(server, "GET", "/api/v1/knowledge?company=missing")[0] == 404
    assert _call(server, "POST", "/api/v1/knowledge", {**body, "company": "missing"})[0] == 404


def test_snapshot_is_reused_and_model_validates_citation_ids(tmp_path, monkeypatch):
    monkeypatch.setenv("CORP_HOME", str(tmp_path))
    monkeypatch.setenv("CORP_DATA_PATH", str(tmp_path / "data"))
    _notes("acme", {"fact.md": "# Réclamation\n\nLe délai maximal est deux jours."})
    company = {"name": "Acme", "agents": {"ceo": True}}
    with Store(str(tmp_path / "data")) as store:
        task = store.add_task("acme", "Check reply delays", "ceo")
        memory = store.remember("acme", "ceo", "Publish the status every morning.")
        index = knowledge.snapshot(store, "acme", company)
    edges = {(edge["source"], edge["relation"], edge["target"]) for edge in index["graph"]["links"]}
    assert ("agent:ceo", "assigned", f"task:{task}") in edges
    assert ("agent:ceo", "remembered", f"memory:{memory}") in edges
    with Store(str(tmp_path / "data")) as store:
        with monkeypatch.context() as patch:
            patch.setattr(knowledge, "_build", lambda *_: None)
            assert knowledge.snapshot(store, "acme", company) == index

    settings = SimpleNamespace(llm_mock=False)
    monkeypatch.setattr(knowledge, "HybridRouter", lambda settings: object())

    def generate(_router, messages, _schema, **kwargs):
        body = json.loads(messages[1]["content"])
        assert body["question"] == "reclamation"
        assert body["evidence"][0]["source"] == "fact.md"
        assert kwargs["retries"] == 0
        return SimpleNamespace(ok=True, data={"answer": "Deux jours.", "citations": ["S1", "S1"]})

    monkeypatch.setattr(knowledge.structured, "ask", generate)
    answer = knowledge.answer(index, "reclamation", settings, generate=True, lang="fr")
    assert answer["status"] == "answered" and answer["citations"] == ["S1"]
    monkeypatch.setattr(
        knowledge.structured,
        "ask",
        lambda *_, **kw: SimpleNamespace(
            ok=True,
            data={"answer": "Unknown", "citations": ["S99"]},
        ),
    )
    rejected = knowledge.answer(index, "reclamation", settings, generate=True, lang="fr")
    assert rejected["status"] == "unavailable" and rejected["evidence"]
    assert (
        knowledge.answer(index, "xylophonique", settings, generate=True, lang="fr")["status"]
        == "insufficient"
    )
    assert retrieve(index["graph"], "de la") == []
