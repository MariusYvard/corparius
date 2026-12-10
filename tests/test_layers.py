"""The architecture, as a test rather than as an intention.

corparius grew to 23 050 lines across 53 modules in a **completely flat** package, and
the reason that got away from everyone is that nothing was watching. There is no rule a
reviewer can point at, and no failure when a module reaches somewhere it should not.

So the rule lives here, and it is measured on every run.

**Ranks.** Every module is assigned the rank of the layer it belongs to, and a module may
import its own rank or lower — never higher. The table below *is* the target layout of
`docs/architecture-code.md`, written in a form that fails when reality drifts from it.
Today the package is flat, so the table is aspiration; as modules move into `kernel/`,
`config/`, `store/`, `providers/`, `domain/`, `app/` and `api/`, the keys become paths and
the ranks stop being aspiration.

**Deferred imports count.** This is the clause that makes the rest true. Measured on this
package: the module-scope import graph is a directed acyclic graph, and **all five import
cycles exist only because of ~60 function-local imports**. Those deferred imports are
load-bearing — remove them and the package stops loading. A rule that ignores them would
be a rule that misses every cycle it exists to prevent. So a `from . import x` inside a
function body is checked exactly like one at the top of the file, and deferring goes back
to being what it should be: a start-up cost optimisation, not an escape hatch.

**The ratchet.** Each rule ships with the exact set of violations that exist today, and
asserts `observed == known`. A new violation fails, **and so does a violation that was
fixed without being struck off the list**. Both ends of the wire, which is how every other
registry in this project is kept honest (see test_registries.py). The lists are also the
progress counter for the restructuring: they only ever get shorter.
"""

import ast
from pathlib import Path

import pytest

ROOT = Path("corparius")

# --- the target layout, as ranks ---------------------------------------------
#
# 0 kernel     stdlib only, and no corparius import at all
# 1 config     settings resolution, the field registry, permissions
# 2 store      the only place sqlite3 belongs
# 3 providers  the outside world: models, mail, deploys, repos, leads, hardware
# 4 domain     the business, with no host concern at all
# 5 app        use cases the API and the CLI both call
# 6 interfaces transport: HTTP, CLI, MCP. Nothing imports these.
RANKS: dict[str, int] = {
    # 0 — kernel
    "kernel/__init__": 0,
    "kernel/i18n": 0,
    "kernel/clock": 0,
    "kernel/crypto": 0,
    "kernel/dotenv": 0,
    "kernel/vectors": 0,
    "kernel/text": 0,
    "kernel/tokens": 0,
    "kernel/proc": 0,
    "kernel/paths": 0,
    "kernel/records": 0,
    "kernel/httpkit": 0,
    "kernel/workflow": 0,
    "kernel/knowledge": 0,
    "inbox": 0,
    # Rank 1, not 0, and deliberately: `secretbox` kept the policy — where the passphrase
    # comes from, whether the feature is on — which is knowledge of configuration. Only the
    # cryptography went down to `kernel/crypto`, which takes the passphrase as an argument.
    # Splitting it this way left the seven callers untouched; merely *moving* the file would
    # have made all seven pass a passphrase they had no reason to hold.
    "config/secretbox": 1,
    # 1 — config
    "config/cfg": 1,
    # The declared exception: reading the settings table is one of the four layers, and you
    # cannot ask the database where the database is. `cfg` imports it directly rather than
    # through a registry — a registry that silently failed to register would make every
    # console-saved setting stop being read while the application kept working on defaults.
    "config/store_layer": 1,
    "config/__init__": 1,
    "config/settings": 1,
    # Pure data — which providers exist, what variable holds each key — plus the one function
    # that needs to know that list to read a tier string. It was in `llm.py` at rank 3, and
    # that is why reading a setting loaded an HTTP client.
    "config/provider_table": 1,
    "config/settings_spec": 1,
    "config/permissions": 1,
    # 2 — store. One connection and one lock on the facade, a mixin per table beside it, and
    # the schema on its own. `store/base.py` holds the contract a mixin may assume.
    "store/__init__": 2,
    "store/base": 2,
    "store/schema": 2,
    "store/actions": 2,
    "store/approvals": 2,
    "store/chat": 2,
    "store/decisions": 2,
    "store/directives": 2,
    "store/drafts": 2,
    "store/inbox": 2,
    "store/jobs": 2,
    "store/clients": 2,
    "store/machine": 2,
    "store/memory": 2,
    "store/model_catalogue": 2,
    "store/model_probes": 2,
    "store/outreach": 2,
    # The three reads that name more than one table, and therefore belong to none of them.
    "store/reports": 2,
    "store/rules": 2,
    "store/settings": 2,
    "store/skill_usage": 2,
    "store/state": 2,
    "store/tasks": 2,
    "store/token_usage": 2,
    # 3 — providers. The folder is the point: rank 3 was seventeen hand-maintained
    # entries here, and is now derivable from the path.
    "providers/__init__": 3,
    "providers/chains": 3,
    "providers/claudecli": 3,
    "providers/companyrepo": 3,
    "providers/deliverability": 3,
    "providers/deploy": 3,
    "providers/enrich": 3,
    "providers/hardware": 3,
    "providers/integrations": 3,
    "providers/leadsource": 3,
    "providers/knowledge_voice": 3,
    "providers/llm": 3,
    "providers/mailbox": 3,
    "providers/modelinfo": 3,
    "providers/ollama_setup": 3,
    "providers/preflight": 3,
    "providers/provider_check": 3,
    "providers/routing": 3,
    "providers/signals": 3,
    "providers/screenshot": 3,
    "providers/sitecheck": 3,
    # 4 — domain
    # The roster is data — roles, cadences, playbooks naming tools as strings — and it is
    # free to import. It was the first 150 lines of `agents.py`, and that adjacency is what
    # made {agents, tools/effects, tools/registry} a cycle: the effects read the roster, so
    # they imported the executor, which imports the registry, which imports the effects.
    "roster": 4,
    "agents": 4,
    "tools/__init__": 4,
    # Forty declarations, no callable. Six of the eight consumers of the old flat registry
    # only ever wanted a name, and paid an SMTP client for it.
    "tools/spec": 4,
    "tools/effects": 4,
    "tools/registry": 4,
    "company": 4,
    "documents": 4,
    # Rank 5, with the other services: it reads the store and the settings and answers "what
    # should the operator do next", which is a use case rather than a domain rule.
    "app/guidance": 5,
    # Rank 4 and pure: text in, text out. It reads the `kernel.vectors` cosine and nothing
    # else, which is what lets its ranking be measured in a unit test rather than behind a
    # store fixture.
    "docindex": 4,
    # Rank 4, and the reason it is not in `app/`: the **scheduler** asks it, every tick, whether a
    # role has anything to do yet. `api/adapters.golive_status` computed three of these four and the
    # orchestrator computed none, so the console could say "you cannot take money" while the ads
    # agent adjusted bids. One computation, two callers, and the lower rank is the one that decides.
    "readiness": 4,
    # Rank 4 and pure text in, text out, the same argument `docindex` makes: an editorial rule can
    # be measured in a unit test rather than behind a store fixture. It reads `kernel.paths` and
    # `yaml` to load a company's own charter and nothing else.
    "housestyle": 4,
    # A program the company wrote, and the supervisor that runs it. Rank 4 because it is domain
    # knowledge — what an app is, where it lives, what bounds it — and the one host capability it
    # needs is `kernel/proc.start`, which is rank 0 and owns `subprocess` for exactly this reason.
    "codeapps": 4,
    "providers/apprunner": 3,
    # Rank 4 and pure: bytes in, bytes out, `struct` and nothing else. A PNG is a chunk stream and a
    # JPEG a segment stream, so what is *about* the file can be dropped without decoding what the
    # file is, which is what keeps this in the domain and out of the providers.
    "scrub": 4,
    # Rank 3 with the other providers: it reaches the outside world over HTTP. Read-only, and in
    # its own file rather than in `integrations.py`, which the restructuring plan names untouchable
    # because it holds 213 statements of protocol that no test exercises.
    "providers/qonto": 3,
    "skills": 4,
    "skillimport": 4,
    "structured": 4,
    "hitl": 4,
    "orchestrator": 4,
    # The maintenance half of the learning loop. Rank 4 and host-free: it moves a folder and
    # reads a table through the store it is handed, and calls no model — deliberately, because
    # merging two skills is the one operation here that can lose meaning.
    "curator": 4,
    # Rank 4 since the split: what is left is policy — a token ceiling, a loop guard, a
    # spend-velocity breaker. It sat at rank 0 only because `cosine` and `hash_embed` were
    # in the same file, which is what made `store` (rank 2) import it.
    "safety": 4,
    # Stage 9's first half. 1 339 lines in one module became eight, and the imports run one way:
    # base <- palette, copy <- style, head, sections <- companions <- build.
    "sitegen/__init__": 4,
    "sitegen/base": 4,
    "sitegen/palette": 4,
    "sitegen/critique": 4,
    "sitegen/copy": 4,
    "sitegen/style": 4,
    "sitegen/head": 4,
    "sitegen/sections": 4,
    "sitegen/companions": 4,
    "sitegen/build": 4,
    "apps": 4,
    # 5 — app: the use cases, with no transport attached, so the console and the command line
    # both reach them. `tests/test_app_layer.py` holds the two rules that keep this from being
    # a folder of renamed handlers: no `Ctx` parameter, and no transport error raised.
    "app/__init__": 5,
    "app/settings": 5,
    "app/setup": 5,
    "app/errors": 5,
    "app/tasks": 5,
    "app/publish": 5,
    "app/companies": 5,
    "app/deliverables": 5,
    "app/evaluation": 5,
    "app/chat": 5,
    "app/directives": 5,
    "app/mail": 5,
    "app/skills": 5,
    "app/onboarding": 5,
    "app/practice": 5,
    "app/showcase": 5,
    "app/simulated_recipient": 5,
    "app/workflow_catalogue": 5,
    "app/portfolio": 5,
    "app/knowledge": 5,
    "app/workflow_evaluation": 5,
    "app/workflows": 5,
    "app/processes": 5,
    "app/overview": 5,
    "app/support": 5,
    "app/runs": 5,
    "app/approvals": 5,
    "app/drafts": 5,
    "app/inbox": 5,
    "app/memory": 5,
    "app/meta": 5,
    "doctor": 5,
    "backup": 5,
    "selfupdate": 5,
    "update_check": 5,
    "appexport": 5,
    "plugins": 5,
    "sdk": 5,
    "sdk_client": 5,
    "sdk_conformance": 5,
    # 6 — interfaces
    # Stage 6's second half. `webui.py` was one module of 2 468 lines that was the console, its
    # business logic, its dotenv writer, its HTTP server and its route table at once; these six
    # import in a straight line and never back. `contracts` is separate from `routes` for that
    # reason alone — a `Route` next to `ROUTES` would make `handlers` import the table that
    # imports it, and within one rank the ranks would not have caught it.
    "api/__init__": 6,
    "api/state": 6,
    "api/contracts": 6,
    "api/adapters": 6,
    "api/handlers": 6,
    "api/routes": 6,
    "api/server": 6,
    "appserver": 6,
    # Stage 7. `cli.py` was 1 120 lines with a `main()` of 203 that was the whole argparse tree;
    # each group now registers its own parsers, which is what made `tests/test_cli_registry.py`
    # possible — the tree can be built and asked questions without running a command.
    "cli/__init__": 6,
    "cli/__main__": 6,
    "cli/support": 6,
    "cli/lifecycle": 6,
    "cli/operate": 6,
    "cli/backlog": 6,
    "cli/publish": 6,
    "cli/configure": 6,
    "cli/prove": 6,
    "cli/maintain": 6,
    "cli/console": 6,
    "cli/access": 6,
    "appcli": 6,
    "skillcli": 6,
    "plugincli": 6,
    "secretscli": 6,
    "mcp_server": 6,
    # The composition root may reach anywhere; that is what a composition root is for.
    "__init__": 6,
}

# Every edge that points upward. **Empty**, and that is the point of writing it as a ratchet:
# it started at four and each one was struck out by the step of the plan that named it.
#
#   ("secretbox", "cfg")       stage 1, by splitting crypto from policy
#   ("backup", "webui")        stage 1, by moving the dotenv writer to kernel/dotenv.py
#   ("settings_spec", "llm")   stage 2, by moving the provider table to config/
#   ("doctor", "appserver")    stage 3, by moving `key_env` to `apps`, where the app is
#
# An empty set is not a licence: `_ratchet` still asserts `observed == known`, so the next
# upward import fails here with nothing to hide behind.
KNOWN_RANK_VIOLATIONS: frozenset[tuple[str, str]] = frozenset()

# The strongly connected components that still exist. **One**, of the five the restructuring
# started with, and every one that died says the same thing: the cycle was never the problem,
# it was the symptom of a module carrying two things.
#
#   {cfg, secretbox}                        stage 1 — cryptography split from policy
#   {appserver, backup, doctor, selfupdate, webui}
#                                           stage 1 — a body ceiling and a Host parser are
#                                           not console features (kernel/httpkit)
#   {agents, company, tools}                stage 3 — a data table and the machine that
#                                           consumes it were one file (roster)
#   {claudecli, llm, preflight}             stage 5 — `rank` and `recommended_routing` are
#                                           decisions, living inside what they decide about
#
# Every one of them lived on a *deferred* import, which is why the rules above read function
# bodies, and why this list was possible to write at all.
# **Empty**, like KNOWN_RANK_VIOLATIONS above, and for the same reason it is written as a
# ratchet rather than a comment: each of the five was struck off by the step that named it, and
# `observed == known` still holds — so the next cycle fails here with nothing to hide behind.
#
#   {cfg, secretbox}                stage 1 — cryptography split from policy
#   {appserver, backup, doctor, selfupdate, webui}
#                                   stage 1 — a body ceiling and a Host parser are not console
#                                   features (kernel/httpkit)
#   {agents, company, tools}        stage 3 — a data table and the machine that consumes it
#                                   were one file (roster)
#   {claudecli, llm, preflight}     stage 5 — `rank` and `recommended_routing` are decisions,
#                                   living inside what they decide about
#   {appcli, cli, secretscli}       stage 7 — two lines: `cli._store` was the only place that
#                                   opened a store, so two sub-CLIs reached back into the module
#                                   that imports them
#
# The pattern held every time: **the cycle was never the problem, it was the symptom of a module
# carrying two things.** Not one of the five was fixed by breaking an edge — each died when the
# thing that did not belong moved out.
KNOWN_CYCLES: frozenset[tuple[str, ...]] = frozenset()

# Rank 4 may not touch the host at all. **No exceptions left**; see KNOWN_IMPURE below for how
# the last three went.
BANNED_IN_DOMAIN = ("requests", "subprocess", "sqlite3", "smtplib", "imaplib", "socket")
# **Empty**, like the two lists above, and the last three went the way the earlier ones did — not by
# suppressing the edge but by moving the thing that did not belong.
#
#   ("apps", "requests")            the import named `requests.RequestException` in an `except`
#                                   tuple that **already contained `OSError`** — and every requests
#                                   exception subclasses it. `RequestException.__mro__` is
#                                   (RequestException, OSError, Exception, ...), measured. The import
#                                   bought nothing; `(ProviderError, OSError)` is the same set,
#                                   minimal, and mypy can see its members.
#   ("orchestrator", "requests")    same `except`, no `OSError` beside it — so widening to bare
#                                   `OSError` would have relabelled a file error as "LLM
#                                   unreachable". Rank 3 names the tuple instead:
#                                   `llm.UNREACHABLE = (ProviderError, requests.RequestException)`.
#                                   The layer that owns the transport owns what unreachable means, and
#                                   swapping `requests` out becomes one line rather than every caller.
#   ("orchestrator", "time.sleep")  the day-boundary floor of a `--loop` run, and load-bearing: a day
#                                   with every role paused finishes in milliseconds and the loop would
#                                   spin. Deleting it would trade a rule for a busy loop, so it moved
#                                   to `kernel/clock.pace()` — the same argument `kernel/proc.py`
#                                   makes for `subprocess`, and what lets a `--loop` test patch one
#                                   function instead of taking a real second per simulated day.
KNOWN_IMPURE: frozenset[tuple[str, str]] = frozenset()

# One owner per host capability. The right-hand side is where each is allowed to appear
# *today*; the target is in the comment.
OWNERS: dict[str, tuple[frozenset[str], str]] = {
    # Two of the three, stage 2: `cfg` had a read-only connection, a lock, a cache and a
    # `PRAGMA data_version` poll inside a 200-line precedence resolver. That is now
    # `config/store_layer.py`, the declared rank-1 exception. `backup` is next — it snapshots
    # the store through SQLite's own backup API, which `store/**` should own. → store/** and
    # config/store_layer.py only.
    "sqlite3": (
        frozenset(
            {
                "store/__init__",
                "store/base",
                "store/schema",
                "config/store_layer",
                "backup",
            }
        ),
        "store/** and config/store_layer",
    ),
    # Done, stage 1. Seven call sites across four modules became one wrapper that owns
    # Windows quoting, timeouts, capture and — the part that mattered — the utf-8 decoding
    # that only one of the seven had written down why it needed.
    "subprocess": (frozenset({"kernel/proc"}), "kernel/proc.py"),
    # → api/** only.
    # Done, stage 6. `webui` was the second owner; the transport now lives in `api/server`,
    # and `appserver` is the MCP server, a different door on the same product.
    # `providers/screenshot` is the third, and it **serves** rather than listens for an operator. A
    # site links its assets absolutely — `href="/assets/style.css"` is how anything served from a web
    # root is written — and over `file://` a leading slash resolves to the root of the disk, so the
    # real site rendered with every rule of its stylesheet missing: a wall of unstyled serif. A
    # design agent shown that would report confidently that the design is broken, which is worse
    # than showing it nothing.
    #
    # A loopback server on an OS-chosen port, up for the seconds the captures take, rooted at the
    # folder being photographed. Nothing is published and nothing outlives the call.
    "http.server": (
        frozenset({"api/server", "appserver", "providers/screenshot"}),
        "api/** plus the renderer",
    ),
}


# --- reading the imports ------------------------------------------------------


def _modules() -> list[Path]:
    return sorted(ROOT.rglob("*.py"))


def _key(path: Path) -> str:
    """The rank-table key for a file. A stem today, a path once the package has depth."""
    rel = path.relative_to(ROOT).with_suffix("").as_posix()
    return rel


_KEYS = frozenset(_key(p) for p in _modules())


def _resolve(base: str, dotted: str) -> str:
    """A dotted relative target to a rank-table key, or "" when it names no module of ours.

    The first version of this took `dotted.split(".")[0]`, which was right while the package
    was flat and wrong the moment it was not: `from .kernel import crypto` resolved to
    `kernel`, which is in no table, so `if target in RANKS` dropped the edge without a word.
    A layer test that silently stops seeing edges is worse than no layer test, because it
    reports success. Resolution now ends at a file that exists, or at the package
    `__init__` that a subpackage import really does execute.
    """
    parts = [p for p in (base.split("/") if base else []) + dotted.split(".") if p]
    while parts:
        candidate = "/".join(parts)
        if candidate in _KEYS:
            return candidate
        if f"{candidate}/__init__" in _KEYS:
            return f"{candidate}/__init__"
        parts.pop()  # `from .llm import ProviderError` — the tail is a symbol, not a module
    return ""


def _edges(path: Path) -> set[tuple[str, bool]]:
    """Every corparius import in a module, as (target, deferred).

    Deferred means inside a function body. It is reported rather than skipped: see the
    module docstring — every cycle in this package hides behind a deferred import.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    base = path.parent.relative_to(ROOT).as_posix()
    base = "" if base == "." else base
    inside_function: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            for inner in ast.walk(node):
                inside_function.add(id(inner))
    found: set[tuple[str, bool]] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.level:
            continue
        deferred = id(node) in inside_function
        # `from ..x import y` climbs out of the containing package first.
        start = base
        for _ in range(node.level - 1):
            start = start.rpartition("/")[0]
        if node.module:  # from .kernel.crypto import PREFIX
            target = _resolve(start, node.module)
            if target and target != _key(path):
                found.add((target, deferred))
        else:  # from . import cfg, paths
            for alias in node.names:
                target = _resolve(start, alias.name)
                if target and target != _key(path):
                    found.add((target, deferred))
    return found


def _third_party(path: Path) -> set[str]:
    """Banned host imports present in a module, plus `time.sleep` if it is called."""
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                head = alias.name.split(".")[0]
                if head in BANNED_IN_DOMAIN:
                    found.add(head)
        elif isinstance(node, ast.ImportFrom) and node.module:
            head = node.module.split(".")[0]
            if head in BANNED_IN_DOMAIN:
                found.add(head)
    if "time.sleep(" in text:
        found.add("time.sleep")
    return found


# --- the rules ----------------------------------------------------------------


def test_every_module_has_a_rank():
    """A module with no rank is a module outside the architecture, and it would be
    exempt from every rule below without anything saying so."""
    keys = {_key(p) for p in _modules()}
    unranked = sorted(keys - set(RANKS))
    stale = sorted(set(RANKS) - keys)
    assert not unranked, f"modules with no rank: {unranked}"
    assert not stale, f"ranks naming modules that no longer exist: {stale}"


def test_no_module_imports_a_higher_rank():
    observed = set()
    for path in _modules():
        src = _key(path)
        if src not in RANKS:
            continue
        for target, _deferred in _edges(path):
            if target in RANKS and RANKS[target] > RANKS[src]:
                observed.add((src, target))
    _ratchet(observed, KNOWN_RANK_VIOLATIONS, "upward imports")


def test_the_kernel_imports_nothing_of_ours():
    """Rank 0 is the floor. It may not import corparius at all — not a lower rank,
    nothing — because that is what makes it safe to import from anywhere."""
    observed = set()
    for path in _modules():
        src = _key(path)
        if RANKS.get(src) != 0:
            continue
        for target, _deferred in _edges(path):
            if target in RANKS:
                observed.add((src, target))
    known = frozenset(e for e in KNOWN_RANK_VIOLATIONS if RANKS.get(e[0]) == 0)
    _ratchet(observed, known, "kernel reaching into the package")


def test_the_domain_touches_no_host():
    """Rank 4 is the business. `agents.py` is already host-concern-free and nothing said
    so; this turns that observation into a gate — and catches the reverse, a domain
    module that quietly grows a socket."""
    observed = set()
    for path in _modules():
        src = _key(path)
        if RANKS.get(src) != 4:
            continue
        for name in _third_party(path):
            observed.add((src, name))
    _ratchet(observed, KNOWN_IMPURE, "host concerns in the domain")


@pytest.mark.parametrize("capability", sorted(OWNERS))
def test_each_host_capability_has_one_owner(capability):
    """`sqlite3` in three modules means three places that can lock the database;
    `subprocess` in four means four places that get Windows quoting wrong differently."""
    allowed, target = OWNERS[capability]
    head = capability.split(".")[0]
    observed = set()
    for path in _modules():
        text = path.read_text(encoding="utf-8")
        if f"import {capability}" in text or f"from {capability} import" in text:
            observed.add(_key(path))
        elif head == capability and f"\nimport {head}\n" in text:
            observed.add(_key(path))
    assert observed == set(allowed), (
        f"{capability} lives in {sorted(observed)}, declared {sorted(allowed)}. "
        f"It belongs in {target}: add it to OWNERS if the move is deliberate."
    )


def _cycles() -> set[frozenset[str]]:
    """The strongly connected components of the import graph, larger than one module."""
    graph = {_key(p): {t for t, _ in _edges(p)} for p in _modules()}
    # Tarjan, iterative: the recursive form overflows on a graph this dense.
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    found: set[frozenset[str]] = set()
    counter = 0
    for root in graph:
        if root in index:
            continue
        work = [(root, iter(sorted(graph[root])))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            for child in children:
                if child not in index:
                    index[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(sorted(graph.get(child, ())))))
                    break
                if child in on_stack:
                    low[node] = min(low[node], index[child])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[node])
                if low[node] == index[node]:
                    component = set()
                    while True:
                        member = stack.pop()
                        on_stack.discard(member)
                        component.add(member)
                        if member == node:
                            break
                    if len(component) > 1:
                        found.add(frozenset(component))
    return found


def test_the_import_graph_has_exactly_the_cycles_we_declare():
    """Ranks alone do not forbid a cycle, and that gap was real: once `secretbox` became
    rank 1, an edge back to `cfg` — rank 1 — was legal again, and the cycle stage 1 exists
    to kill could have walked straight back in through the rule meant to keep it out.

    So the components are their own ratchet. Four left of the five measured when the plan
    was written; each remaining one names the stage that dissolves it.
    """
    _ratchet({tuple(sorted(c)) for c in _cycles()}, KNOWN_CYCLES, "import cycles")


def test_the_ratchet_only_ever_tightens():
    """The lists are the progress counter of the restructuring. This records where it
    stands so a reader can see it move, and fails if someone pads a list instead of
    fixing a module."""
    assert len(KNOWN_RANK_VIOLATIONS) <= 2, "upward imports should only ever decrease"
    assert len(KNOWN_IMPURE) == 0, "domain impurities should only ever decrease"
    assert len(KNOWN_CYCLES) == 0, "cycles should only ever decrease"


def test_every_declared_strictness_target_still_exists():
    """The `disallow_untyped_defs` list names modules, and a moved module leaves it pointing at
    nothing — the guarantee switches itself off and both mypy legs go on passing.

    Measured: `corparius.settings_spec` sat in that list from stage 0 until stage 9, and the module
    had been `corparius/config/settings_spec.py` since stage 2. Seven stages of a strictness ratchet
    applying to no file. mypy *does* say so — `unused section(s)` — but it says it as a note among
    three others on a run whose last line is `Success`, which is exactly how a reader misses it.

    This is the same defect as the flat `glob` the plan opens with, in a different file: **a guard
    that stops applying without failing.** That class has now bitten this project twice, so it gets
    a test rather than a resolution to read notes more carefully.
    """
    # `tomllib` is stdlib from 3.11 and this project's floor is **3.10**, which the matrix runs on
    # purpose. `importorskip` rather than a dependency: nothing at runtime parses TOML — only these
    # two tests read `pyproject.toml` — so adding a package to satisfy a test would be the test
    # changing what gets installed.
    tomllib = pytest.importorskip("tomllib", reason="stdlib from 3.11; the floor is 3.10")

    config = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    patterns = [
        pattern
        for override in config["tool"]["mypy"].get("overrides", [])
        for pattern in (
            override["module"] if isinstance(override["module"], list) else [override["module"]]
        )
    ]
    assert patterns, "the strictness ratchet cannot be checked if it was never read"
    for pattern in patterns:
        if not pattern.startswith("corparius"):
            continue  # third-party stubs; their absence is not ours to assert
        stem = pattern.removeprefix("corparius").removesuffix(".*").removesuffix("*")
        target = ROOT / stem.strip(".").replace(".", "/")
        assert target.with_suffix(".py").is_file() or target.is_dir(), (
            f"{pattern} in [[tool.mypy.overrides]] resolves to nothing. Point it at where the "
            "module went, or strike it off — a ratchet on no file is worse than no ratchet, "
            "because the passing run reads the same."
        )


def test_only_the_clock_waits():
    """`time.sleep` in one place, for the reason `subprocess` is in one place.

    Not in `OWNERS` above, and that is deliberate: its detector matches `import X` and
    `from X import`, and this is a *call* on an already-imported module. Bending that detector to
    take a dotted attribute would weaken it for the four capabilities it does check, so this asks the
    narrower question directly.

    The wrapper exists **so that** the ban can. One call was left in the package — the day-boundary
    floor of a `--loop` run, which is load-bearing, since a day with every role paused finishes in
    milliseconds and the loop would spin. Deleting it to satisfy a rule would have traded the rule for
    a busy loop. It moved to `kernel/clock.pace()` instead, which also makes a `--loop` test possible:
    patch one function rather than take a real second per simulated day.

    **And writing this test found a second owner.** `KNOWN_IMPURE` only covered rank 4, so
    `providers/sitecheck` had never been on any list: it waits for CDN propagation before the *single*
    deploy check. Not a loop floor and not a retry — the bytes are not served yet, and rank 3 is the
    layer whose business that is. Bounded by `MAX_WAIT`, set by `wait_seconds()`, logged, and
    overridable through the `wait` parameter so a test never actually waits. `clock.pace` deliberately
    does not absorb it: its own docstring says a backoff or a poll interval belongs to whoever owns the
    retry or the poll.

    **And a third arrived, which is what the sentence below was written to make happen.**
    `providers/screenshot` renders a page with the browser already on the machine, and on Windows the
    launcher hands the request to the instance that is already running and returns in a tenth of a
    second — measured with Edge and with Chrome — while the picture is written about three seconds
    later. So the process exiting is not the signal and the file is: it is polled until it stops
    growing. Same class as `sitecheck` and the same layer: rank 3 waiting for its own outside world,
    not a loop floor and not a retry backoff.

    **And a fourth, which is the one that most needed naming.** `codeapps` starts a program the
    company's own coder wrote and then polls loopback until it answers. Waiting on a process it just
    launched is its own business — a program that has not opened its port in twenty seconds has not
    started, and reporting success because the process object exists would hand the site an address
    that refuses connections.

    A fifth would fail here, which is still the point.
    """
    found = sorted(
        _key(path) for path in _modules() if "time.sleep(" in path.read_text(encoding="utf-8")
    )
    assert found == [
        "kernel/clock",
        "providers/apprunner",
        "providers/screenshot",
        "providers/sitecheck",
    ], (
        f"time.sleep is called in {found}. Waiting belongs to `kernel/clock.pace()`, or to the rank-3 "
        "module whose remote is being waited for — and each such place has to be named here."
    )


def _ratchet(observed: set, known: frozenset, what: str) -> None:
    """`observed == known`, with a message that says which direction is wrong.

    Both ends: an edge that appeared has to be justified, and an edge that was fixed has
    to be struck off — otherwise the list rots into a wish, and the next reader cannot
    tell what is still true.
    """
    new = sorted(observed - set(known))
    gone = sorted(set(known) - observed)
    assert not new, f"new {what}: {new}. Fix it, or add it to the list with the reason."
    assert not gone, (
        f"{what} no longer present but still declared: {gone}. Strike them off — a stale "
        "exception hides the next real one."
    )
