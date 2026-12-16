"""Local graph retrieval over typed relationships and source passages."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict, deque
from typing import TypedDict


class Node(TypedDict):
    id: str
    kind: str
    title: str


class Passage(TypedDict):
    id: str
    node: str
    source: str
    line: int
    heading: str
    text: str


class Link(TypedDict):
    source: str
    target: str
    relation: str
    passage: str


class Evidence(Passage):
    citation: str
    via: list[Link]


class Graph(TypedDict):
    nodes: list[Node]
    links: list[Link]
    passages: list[Passage]


_STOP = frozenset(
    "a an and are as at be by can do does for from how in is it of on or that the to what when "
    "where which who with about this there un une le la les des de du dans est et ou par pour "
    "que quel quelle quels quelles qui quoi comment pourquoi avec sur aux sont en ce cette ces".split()
)


def terms(text: str) -> list[str]:
    flat = unicodedata.normalize("NFKD", text.casefold())
    return [
        word
        for word in re.findall(
            r"[^\W_]+", "".join(char for char in flat if not unicodedata.combining(char))
        )
        if len(word) > 1 and word not in _STOP
    ]


def _rank(passages: list[Passage], query: set[str], context: set[str]) -> list[Passage]:
    """BM25 over source text plus a short, contextual heading."""
    rows = [Counter(terms(f"{item['heading']} {item['text']}")) for item in passages]
    vocabulary = query | context
    frequencies = Counter(word for row in rows for word in vocabulary & row.keys())
    average = sum(sum(row.values()) for row in rows) / len(rows) or 1
    scores = []
    for passage, row in zip(passages, rows, strict=True):
        length = sum(row.values())
        score = 0.0
        for word in sorted(vocabulary & row.keys()):
            frequency = frequencies[word]
            weight = math.log1p((len(rows) - frequency + 0.5) / (frequency + 0.5))
            if word not in query:
                weight *= 0.5
            score += weight * 2.2 * row[word] / (row[word] + 1.2 * (0.25 + 0.75 * length / average))
        if score:
            scores.append((-score, passage["id"], passage))
    return [passage for _, _, passage in sorted(scores)]


def _paths(links: list[Link], seeds: list[str], hops: int) -> dict[str, list[Link]]:
    adjacency: dict[str, list[tuple[str, Link]]] = defaultdict(list)
    for link in links:
        # Membership draws the map. Traversing the company hub would retrieve unrelated files.
        if link["relation"] == "contains":
            continue
        adjacency[link["source"]].append((link["target"], link))
        adjacency[link["target"]].append((link["source"], link))
    seen: dict[str, list[Link]] = {seed: [] for seed in seeds}
    frontier = deque(seeds)
    while frontier and len(seen) < 40:
        node = frontier.popleft()
        path = seen[node]
        if len(path) >= hops:
            continue
        for neighbor, link in adjacency[node]:
            if neighbor in seen:
                continue
            seen[neighbor] = [*path, link]
            frontier.append(neighbor)
            if len(seen) >= 40:
                break
    return seen


def retrieve(
    graph: Graph,
    question: str,
    hops: int = 2,
    *,
    previous_question: str = "",
    direct_passages: int = 0,
) -> list[Evidence]:
    """Retrieve anchors, then cited relationship paths and related text within a fixed budget."""
    query = set(terms(question))
    context = set(terms(previous_question))
    passages = graph["passages"]
    if not (query or context) or not passages:
        return []
    ranked = _rank(passages, query, context)
    # One anchor per entity so a long document cannot monopolize expansion.
    by_node: dict[str, Passage] = {}
    for item in ranked:
        by_node.setdefault(item["node"], item)
    anchors = list(by_node.values())[:3]
    anchor_ids = {item["id"] for item in anchors}
    direct = [item for item in ranked if item["id"] not in anchor_ids][:direct_passages]
    paths = _paths(graph["links"], [item["node"] for item in anchors], hops)
    by_id = {item["id"]: item for item in passages}
    for item in passages:
        by_node.setdefault(item["node"], item)
    related = []
    for node, path in paths.items():
        if path and node in by_node:
            related.append((by_node[node], path))
            for link in path:
                if link["passage"] in by_id:
                    related.append((by_id[link["passage"]], path))
    hits: list[Evidence] = []
    used = set()
    for item, path in [
        *((item, []) for item in anchors),
        *((item, []) for item in direct),
        *related,
        *((item, []) for item in ranked),
    ]:
        if item["id"] in used:
            continue
        used.add(item["id"])
        hits.append({**item, "citation": f"S{len(hits) + 1}", "via": path})
        if len(hits) == 8:
            break
    return hits
