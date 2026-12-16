"""The docs pilot only shows verbatim, verifiable source excerpts."""

import json
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from corparius.app.knowledge import documentation_graph
from examples import docs_rag
from examples.docs_rag import ask, load_graph


def test_public_corpus_contains_project_guides_and_resolves_markdown_links():
    graph = load_graph()
    assert {item["source"] for item in graph["passages"]} >= {
        "docs/install.md",
        "docs/knowledge.md",
        "docs/workflows.md",
    }
    assert any(edge["relation"] == "references" for edge in graph["links"])


def test_graph_neighbors_leave_room_for_a_direct_support_passage():
    def model(messages):
        passages = json.loads(messages[-1]["content"])["passages"]
        excerpt = "The response includes up to eight evidence passages and their paths."
        source = next(passage for passage in passages if excerpt in passage["text"])
        return json.dumps({"quotes": [{"id": source["id"], "quote": excerpt}]})

    result = ask(load_graph(), "How many evidence passages can a Knowledge search return?", model)
    assert result["status"] == "answered"
    assert result["citations"][0]["source"] == "docs/knowledge.md"


@pytest.fixture
def graph():
    return documentation_graph(
        [
            (
                "docs/start.md",
                "# Launch\n\nThe console listens on\nport 8600. [Setup](nested/setup.md#local).",
            ),
            ("docs/nested/setup.md", "# Local\n\nStart the console in Docker Compose."),
        ]
    )


def test_quotes_have_a_real_source_and_preserve_line_wrap(graph):
    def model(messages):
        data = json.loads(messages[-1]["content"])
        assert data["question"] == "What port does the console listen on?"
        hit = next(passage for passage in data["passages"] if "port 8600" in passage["text"])
        return json.dumps({"quotes": [{"id": hit["id"], "quote": "listens on port 8600."}]})

    assert ask(graph, "What port does the console listen on?", model) == {
        "status": "answered",
        "citations": [
            {
                "source": "docs/start.md",
                "line": 1,
                "heading": "Launch",
                "quote": "listens on\nport 8600.",
            }
        ],
    }


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ('{"quotes":[]}', "insufficient_evidence"),
        ('{"quotes":[{"id":"S1","quote":"port 9999"}]}', "unverified_quote"),
        ('{"quotes":[{"id":"S99","quote":"port 8600"}]}', "unverified_quote"),
        ('{"quotes":[{"id":[],"quote":"port 8600"}]}', "unverified_quote"),
        (
            '{"quotes":[{"id":"S1","quote":"port 8600"},{"id":"S1","quote":"port 8600"}]}',
            "unverified_quote",
        ),
        ("The port is 8600.", "unverified_quote"),
    ],
)
def test_unsupported_or_malformed_citations_are_not_displayed(graph, reply, reason):
    assert ask(graph, "What port does the console listen on?", lambda _: reply) == {
        "status": "abstained",
        "reason": reason,
        "citations": [],
    }


def test_short_circuits_missing_evidence_and_distinguishes_provider_failure(graph):
    def offline(_):
        raise RuntimeError("provider unavailable")

    assert ask(graph, "zzqxvv jjjzzt", lambda _: pytest.fail("model should not be called")) == {
        "status": "abstained",
        "reason": "no_matches",
        "citations": [],
    }
    assert ask(graph, "Which console port?", offline) == {
        "status": "unavailable",
        "reason": "model_error",
        "citations": [],
    }


@pytest.mark.parametrize("response", [{"quotes": []}, '{"quotes":[]}'])
def test_workers_ai_accepts_object_and_text_responses(monkeypatch, response):
    monkeypatch.setattr(docs_rag.shutil, "which", lambda _: "cf")
    messages = [{"role": "user", "content": "Does Corparius include an enterprise SLA?"}]

    def run(command, **_):
        request = Path(command[5][1:]).read_text(encoding="utf-8")
        assert json.loads(request)["messages"] == messages
        return CompletedProcess(command, 0, stdout=json.dumps({"response": response}))

    monkeypatch.setattr(docs_rag.subprocess, "run", run)
    assert json.loads(docs_rag.workers_ai(messages)) == {"quotes": []}
