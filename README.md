# Corparius

<p>
  <a href="https://github.com/MariusYvard/corparius/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/MariusYvard/corparius/ci.yml?branch=main&style=flat-square&label=CI&labelColor=0A1D48" alt="CI"></a>
  <a href="https://pypi.org/project/corparius/"><img src="https://img.shields.io/pypi/v/corparius?style=flat-square&labelColor=0A1D48&color=2456D3&label=pypi" alt="PyPI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2456D3?style=flat-square&labelColor=0A1D48" alt="MIT"></a>
</p>

Corparius is a self-hosted runtime for **scheduled agents and versioned
workflows**, with a desktop console, CLI, HTTP API, Python SDK and optional MCP
server. The portfolio demo follows a parcel complaint from form submission to
an approved reply. Replay the form, interrupt the worker after the simulated
recipient commits, then inspect the receipt recovered from disk.

[Replay the demo](#replay-the-portfolio-demo) ·
[Download v0.6.3](#download-v063) ·
[Inspect the architecture](#engineering-walkthrough) ·
[Quick start](#quick-start) · [Docs](#documentation)

![Desktop approval screen with markers for the pinned run, agent handoff and action awaiting approval](docs/screenshots/portfolio-review-notes.png)

1. **Run identity.** Replay uses the same durable execution.
2. **Handoff.** Intake qualifies the case and customer care drafts the reply.
3. **Approval.** The operator sees the exact destination and message before authorizing the simulated send.

<details>
<summary>Product and repository reference</summary>

[Runtime](#how-it-works) · [Agent roster](#the-roster) · [Console](#the-console) ·
[Model routing](#routing) · [Guards](#the-guards) · [Company knowledge](#teaching-a-company) ·
[Settings](#where-settings-live) · [Repository layout](#structure) ·
[Compliance](#compliance-france--eu) · [Support](#support) ·
[Contributing](#contributing) · [License](#license)

</details>

## Download v0.6.3

| Platform | Download | Launch |
| --- | --- | --- |
| Windows x64 | [`corparius-windows-x64.exe`](https://github.com/MariusYvard/corparius/releases/download/v0.6.3/corparius-windows-x64.exe) | Double-click the executable. |
| macOS Apple Silicon, 15+ | [`corparius-macos-arm64.zip`](https://github.com/MariusYvard/corparius/releases/download/v0.6.3/corparius-macos-arm64.zip) | Unzip and open `corparius.app`. |
| macOS Intel, 15+ | [`corparius-macos-x64.zip`](https://github.com/MariusYvard/corparius/releases/download/v0.6.3/corparius-macos-x64.zip) | Unzip and open `corparius.app`. |
| Linux x64 | [`corparius-linux-x64`](https://github.com/MariusYvard/corparius/releases/download/v0.6.3/corparius-linux-x64) | Run `chmod +x corparius-linux-x64 && ./corparius-linux-x64` in a graphical session. |

The downloads include Python and the built console. The window runs against a
local server and stops it when you close the app. See the system requirements,
first-launch prompts and data locations in the [installation guide](docs/install.md).
[Release notes](https://github.com/MariusYvard/corparius/releases/tag/v0.6.3) ·
[SHA‑256 checksums](https://github.com/MariusYvard/corparius/releases/download/v0.6.3/SHA256SUMS)

## Replay the portfolio demo

1. Launch the desktop app and select the bundled **CVBoost** company (`example`).
2. Open **Workflows → Portfolio case**. In French, select **Processus → Dossier de démonstration**.
3. Click **Replay the form event**. The message **Duplicate accepted · same run** confirms the run ID was reused.
4. Click **Run next step** twice. The intake agent qualifies the case, then the customer-care agent drafts the message. Review the destination `customer@example.invalid` and the message before clicking **Approve**.
5. Click **Run next step** to finish the simulated send. Replay the event again to retrieve the completed run, or open **Inputs and fingerprints** to inspect the event, the handoff and the delivery receipt.

![Completed portfolio run with markers for its run ID, duplicate receipt and simulated delivery](docs/screenshots/portfolio-receipt-notes.png)

1. **Completed run.** The execution keeps the ID shown at approval.
2. **Duplicate acknowledgement.** The form replay returns the same run.
3. **Audit trail.** The sequence records the handoff, the operator decision and the simulated delivery.

### Reproduce a crash and recover the same receipt

In an active Python 3.10+ virtual environment, run the matching example from
the release checkout. It creates a disposable company and SQLite databases.

```bash
git clone --branch v0.6.3 --single-branch https://github.com/MariusYvard/corparius.git
cd corparius
python -m pip install "corparius==0.6.3"
python -m examples.portfolio_case
```

The worker exits with code `73` after the simulated recipient commits in a
separate SQLite database. On restart, Corparius recovers the committed receipt.
Look for `state_after_resume: completed`, `recipient_records: 1` and
`receipt.recovered: true` in the output.
[Workflow and recovery design](docs/workflows.md#dossier-portfolio) ·
[SDK event conformance](docs/sdk.md#événements-et-conformité-des-connecteurs)

## Engineering walkthrough

Follow the runtime in the architecture diagram, exercise checkpoint recovery
on the complaint workflow, or install an SDK extension and run it through the API.
The recipes use synthetic inputs and disposable data directories.

### Architecture at a glance

```mermaid
flowchart TB
    ui["Desktop and web console"] --> api["HTTP API v1"]
    sdk["Python SDK client"] --> api
    api --> workflows["Versioned workflows<br/>pinned plans, sources and approvals"]
    api --> agents["Scheduled agents<br/>roles, budgets and permissions"]
    entry["CLI and MCP"] --> agents
    plugin["Installed Python extension"] --> workflows
    workflows --> store["Store and migrations"]
    workflows --> recipient[("Portfolio recipient<br/>separate SQLite database")]
    agents --> store
    agents --> model["LangChain Core<br/>structured model calls"]
    workflows -->|"Complaint fixture"| model
    agents --> files[("Company files and documents")]
    store --> db[("SQLite<br/>runs, receipts, settings")]
```

The workflow runner validates step inputs and outputs, pins source versions and
publishes checkpoints with compare-and-set. The scheduled-agent runtime applies
its own budgets and tool policy. Both use the same local store. The master key
for encrypted provider credentials is supplied at startup.
[Component diagrams](docs/architecture.md) · [Storage and backups](docs/persistance.md)

| Inspect | Code |
| --- | --- |
| HTTP boundary and project-scoped roles | [Routes](corparius/api/routes.py) · [Authorization](corparius/api/server.py) |
| Plan contract, approval and checkpoint | [Workflow types](corparius/kernel/workflow.py) · [Workflow runner](corparius/app/workflows.py) |
| Transaction boundary and retry | [Job store](corparius/store/jobs.py) · [Simulated recipient](corparius/app/simulated_recipient.py) |
| Citation selection, graph traversal and invalidation | [Knowledge design](docs/knowledge.md) · [Graph API tests](tests/test_knowledge.py) |
| Provider credential storage and trust boundaries | [Credential protection](docs/securite.md) · [Storage topology](docs/persistance.md) |
| Native rendering, keyboard interaction and offline packaging | [Desktop scenario](packaging/smoke_desktop.py) · [CI matrix](.github/workflows/ci.yml) |
| Dependency direction enforced in CI | [Code architecture](docs/architecture-code.md) · [Layer tests](tests/test_layers.py) |

### Follow an answer back to its source

The current `main` console indexes company documents and operational records in
SQLite. It finds lexical matches with BM25 and follows a bounded set of typed
links. A citation in the dialogue selects the source node in the 3D view.
The snapshot is scoped to the selected company and rebuilt when its input
fingerprint changes.

![French desktop console showing an escalation answer, the selected incident node and its relationship to the related instruction](docs/screenshots/knowledge-source-notes.png)

1. **Evidence.** The synthetic incident document states the escalation rule. The answer displays its citation.
2. **Selection.** The citation highlights the `incident` node in the graph.
3. **Provenance.** The inspector exposes the document’s explicit link to `consigne`.

The source build also supports optional local dictation with whisper.cpp and
speech synthesis with Pocket TTS. The links above download v0.6.3; build the
console from `main` to reproduce this screen. [Reproduce the graph and voice
setup](docs/knowledge.md) · [Build the desktop console](docs/console.md#application-de-bureau)

### Recover a workflow after a crash

```mermaid
sequenceDiagram
    participant A as Operator
    participant W as Workflow worker
    participant DB as One SQLite file
    participant R as Recovery worker
    A->>W: Approve the exact draft
    W->>DB: Save approval checkpoint
    W->>DB: Commit simulated acceptance
    Note over W,DB: Worker exits before saving its next checkpoint
    A->>R: Resume from saved checkpoint
    R->>DB: Look up the same delivery key
    DB-->>R: Return the existing acceptance
    R->>DB: Commit the recovered checkpoint
```

From this checkout, in an active Python 3.10+ virtual environment, run the
recipe against the published wheel.

```bash
python -m pip install "corparius==0.6.3"
python examples/recover_workflow.py
```

The recipe pins parcel `A-104`, records a newer source `A-105`, and exits the
worker with code `73` just after the simulated recipient commits. It then
reopens SQLite and checks that the original source and approved draft survive.
The evidence includes `state_after_crash: ready`, `state_after_resume: completed`,
`simulated_acceptances: 1` and `recovered: true`. The two commits share one
SQLite file. A real external recipient would need its own idempotency contract.
[Runnable recipe](examples/recover_workflow.py) · [Crash test](tests/test_business_workflows.py)

The console offers a separate walkthrough for a lost acknowledgement. Open
[the local demo](http://127.0.0.1:8600/?showcase=1), approve the fictional reply,
simulate the lost confirmation, reload and resume. The exported journal can
be inspected offline. [Console demo and receipt](docs/showcase.md)

### Install and run an SDK extension

The example package declares an invoice review with an integer amount in cents
and a typed summary. Its registration hook makes it available under
`/api/v1/workflows`. The recipe tests the module, boots a temporary loopback
server, then uses `WorkflowClient` to submit a €400 invoice, repeat the submit
with the same key, approve the result and read it back.

```bash
python -m pip install "corparius==0.6.3" ./packaging/workflow-example
python examples/run_sdk_extension.py
```

Expect `invoice-review-example`, a `40000`-cent EUR summary and
`state: completed`. The output also includes the module's JSON input schema.
[Extension source](packaging/workflow-example/corparius_workflow_example/__init__.py) ·
[Runnable SDK example](examples/run_sdk_extension.py) · [SDK and HTTP reference](docs/sdk.md)

## Quick start

The default simulation runs offline with SQLite and a mock LLM. If you enable
a cloud model, the request sends the selected task context to that provider.
For the standalone app, see [the v0.6.3 downloads](#download-v063).

From source, double-click `start-windows.bat`, `start-macos.command` or
`start-linux.sh` (Python 3.10+ is the only prerequisite; it makes the venv,
installs, prepares the example company and opens the console). Or a terminal:

```bash
pip install corparius && corparius ui                    # the console on :8600, no clone
git clone https://github.com/MariusYvard/corparius.git && cd corparius
python start.py                                          # venv, deps, example company, browser
docker compose up -d                                     # or Docker, console on :8600 + Ollama
docker run -d -p 127.0.0.1:8600:8600 -v corparius_data:/app/data ghcr.io/mariusyvard/corparius
```

The wheel includes the built console and the Python SDK. The release tests
verify that the console starts from an installed wheel without Node.

The console walks you through your first company; `corparius doctor` diagnoses the
installation and says what to fix.

| Interface | Start it |
| --- | --- |
| Desktop GUI | Open the standalone download, or run `corparius-desktop` after installing the desktop extra. |
| Web console | Run `corparius ui` and open [the local console](http://127.0.0.1:8600/). |
| CLI | Run `corparius --help` to see the commands. |
| MCP | Install the Python extra below and configure your MCP host to run `python -m corparius.mcp_server` over stdio. |

Corparius v0.6.3 uses the MCP Python SDK 1.x.

```bash
python -m pip install "corparius[mcp]==0.6.3" "mcp<2"
```

[MCP tools and host configuration](docs/mcp.md)

For a dedicated desktop window, install the `desktop` extra from a built
checkout or wheel, then launch `corparius-desktop`. On Linux use the
`desktop-linux` extra. [Desktop setup](docs/console.md#application-de-bureau)

<details>
<summary><b>CLI command reference</b> · <code>corparius &lt;command&gt; --help</code></summary>

| | |
| --- | --- |
| Run a company | `new` `delete` `init` `run` `runs` `workflow-show` `status` `board` `flow` `tasks` `task` `docs` |
| Decide | `ceo` `approvals` `approve` `reject` `rules` `inbox` `memory` |
| Ship | `site` `deploy` `repo` `apps` |
| Models | `bench` `preflight` `evaluate` `claude` |
| Extend | `plugin` `skills` |
| Keep it running | `doctor` `ui` `set` `mail` `backup` `restore` `update` `secrets` |
| Let a device in | `pair` `clients` `revoke` |

</details>

## How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/pipeline-dark.svg">
    <img src="docs/readme/pipeline.svg" alt="One tick: company.yaml feeds the Scheduler, which picks the agents due; each Agent turn routes through the HybridRouter (local first, cloud on escalation); Tool calls are guarded by TokenBudget, LoopGuard and CircuitBreaker; money and production code wait at the human gate; everything lands in the SQLite store; and the CLI, operator console, MCP server and any paired client read it back." width="100%">
  </picture>
</p>

A tick advances the clock, runs whatever is due, records every action and token,
and stops the moment a guard trips.

## The roster

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/roster-dark.svg">
    <img src="docs/readme/roster.svg" alt="The ten agents and when each runs across a day, each from its own starting hour: the CEO every six hours from midnight, design and social every eight, support every three, outreach every six, ads and the two daily readers once a day, and the coder on demand. Ads, outreach, support and finance are held until the company has a published site, a mailbox or a way to be paid." width="100%">
  </picture>
</p>

Each role has a narrow toolset, its own cadence, and its own hour to start from. The
day has a shape: the CEO opens it alone and returns every six hours, design lands
right after each of its reviews, and the two daily readers sit in the afternoon where
nothing else is. Nothing shares hour 0, because a company that woke every agent at
once would spend its whole budget in one burst.

**And four of them wait.** Ads, outreach, support and finance are worth nothing until
the company has something: a page to send people to, a mailbox to answer, a way to be
paid. They are not scheduled until it does, and `corparius run` reports which ones it
held and what each is waiting for. Before this, the shipped example config carried
`ads: false  # off until there is budget to spend`, which was an operator maintaining
by hand a fact the runtime could read.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/rule-dark.svg">
    <img src="docs/readme/rule.svg" alt="" width="100%">
  </picture>
</p>

## The console

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/console-dark.png">
    <img src="docs/screenshots/console.png" alt="corparius operator console, Overview: the approval queue first, each request showing what it will do and the values it will run with, then the day's pulse (simulated hour, actions taken, tokens used, tasks delivered), the recent agent activity log and the go-live checklist" width="100%">
  </picture>
</p>

`corparius ui` serves it on `http://127.0.0.1:8600`. Svelte, built in CI, and
**served with no Node installed anywhere**. English and French, dark and light.

It leads with what needs you. The approval queue is first on the page, and each
request shows **what is about to happen**, the drafted sentence and the values it
will run with, rather than the tool's description of itself. Being asked to press
Approve on a verb is not consent.

Nothing here needs a text editor. Seven tabs cover the backlog as a kanban you can
arbitrate, run control, per-agent spend, the sales site, documents, every provider
key, the mail account, Stripe, and a chat with the CEO. And when you do not know
what to do next, the CEO tab derives it from the store: decisions waiting, a
question in the inbox, drafts nobody has read. Every one of them is a button that
**takes you there** rather than a sentence telling you where to go.

The console binds to localhost, and keys posted from it are write-only: stored,
never displayed back. `corparius pair` issues a credential per device (`scrypt`,
constant-time compare, shown once, `read` or `act`). A versioned JSON API lives at
`/api/v1` with one error envelope and an `ETag` on every GET. There is deliberately
**no TLS**. The honest answer for a stdlib server is loopback plus a tunnel, and
the doctor fails if a device credential exists while the listener is off loopback.
[docs/console.md](docs/console.md).

## Routing

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/routing-dark.svg">
    <img src="docs/readme/routing.svg" alt="The three difficulty tiers each map to a provider target, and a failed call walks the fallback chain in order until it reaches the local model, which needs no network." width="100%">
  </picture>
</p>

Flip a prefix to move a tier between providers; keep any tier fully on-prem.

```bash
CORP_TRIVIAL_MODEL=local:gemma4:e4b
CORP_NORMAL_MODEL=groq:llama-3.3-70b-versatile
CORP_HARD_MODEL=openrouter:deepseek/deepseek-r1-0528:free
CORP_LLM_FALLBACK=cerebras:gpt-oss-120b,mistral:mistral-small-latest
```

<details>
<summary><b>Every target, and what each one needs</b></summary>

| Target | Serves | Needs |
| --- | --- | --- |
| `local:` | Ollama on your machine | nothing but the model |
| `cloud:` | Anthropic API | `ANTHROPIC_API_KEY` (paid credits) |
| `claudecode:` | Claude Code CLI, subscription auth | the CLI logged in, no API credits |
| `groq:` `cerebras:` `openrouter:` `mistral:` `gemini:` `nvidia:` `github:` `cohere:` `huggingface:` `ovh:` `zhipu:` `siliconflow:` `cloudflare:` `alibaba:` | 14 OpenAI-compatible providers on a free tier or a free trial quota | one API key each, free |
| `openai:` | OpenAI, OpenAI-compatible | `OPENAI_API_KEY` (billed from the first call) |
| `custom:` | any OpenAI-compatible gateway (OmniRoute, LiteLLM, vLLM, LM Studio) | `CORP_CUSTOM_LLM_URL` |

Limits, signup links and privacy notes per provider:
[docs/llm-providers.md](docs/llm-providers.md).

</details>

**Measured, not declared.** A catalogue lists models that exist, not models your
account may call, and a card advertising structured output is not proof the model
can produce JSON. `corparius preflight` settles it with one real 8-token call and
stores the verdict. On a real key: **10 of 18 sampled NVIDIA entries answer 404**,
and **two of four models in a working fallback chain cannot produce JSON**. The
recommended routing refuses a model measured dead, and verdicts age so a provider
blocked six months ago gets another chance.

## The guards

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/guards-dark.svg">
    <img src="docs/readme/guards.svg" alt="Three automatic guards in front of every agent turn (a token budget, a loop guard and a circuit breaker), and then the human gate, where money and production code wait for the operator." width="100%">
  </picture>
</p>

Any tool named in `CORP_HITL_TOOLS` (`send_financial_transaction`,
`publish_production_code` and `deploy_site` by default) pauses the run and files an
approval. Decide from the console, the CLI or the MCP server; a rejection is handed
back to the agent as a normal, recoverable tool error.
[docs/securite.md](docs/securite.md) has the thresholds.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/rule-dark.svg">
    <img src="docs/readme/rule.svg" alt="" width="100%">
  </picture>
</p>

## Teaching a company

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/teaching-dark.svg">
    <img src="docs/readme/teaching.svg" alt="Four ways to teach a company: plugins add code, skills add prose, documents are the files it already has, and apps are what it runs for its own visitors." width="100%">
  </picture>
</p>

**Plugins** add providers, tools or templates without touching the core. They are
off by default and curated: verified means listed in the reviewed
`plugins/registry.json`, and unverified third-party code loads only behind an
explicit opt-in. `corparius plugin install <name>` downloads at a pinned ref and
verifies the SHA-256. [docs/plugins.md](docs/plugins.md)

**Skills** are what your company knows in prose: the objection your market raises,
the price you never discount below. A `SKILL.md` folder with frontmatter, and
`allowed-tools` decides everything: the body enters a prompt only when the tool
about to run is one it names, so a turn pays for the skills that apply to it and
nothing else. [docs/skills.md](docs/skills.md)

**Documents** are the files it already has. A PDF, `.docx`, `.pptx`, `.xlsx`, CSV,
Markdown and plain text are read **with the standard library**. No new dependency,
and nothing invented: a scanned PDF says "no text layer this build can read" rather
than returning noise. A picture is *sent*, not described, and only to a model
`preflight` has measured can read one. Every readable file is reduced to its
headings, and that map rides on every prompt; the budget decides which sections get
quoted, ranked against what the agent is about to do.
[docs/documents.md](docs/documents.md)

**Apps** put the providers you already configured behind something other than the
roster: a FAQ on the sales site, a form that understands what a visitor wrote.
A YAML file with its own token ceiling, rate limit and origin list, and its spend
shows up in the console under `app:<name>`. No second API key.
[docs/apps.md](docs/apps.md)

## Where settings live

Every setting resolves through four layers, first hit wins:

| Layer | Source | Set it from |
| --- | --- | --- |
| 1 | the real process environment | your shell, systemd, docker `environment:` |
| 2 | the settings saved from the console | the console |
| 3 | `.env` | a text editor |
| 4 | the default in the code | *(nothing to set)* |

The console can set everything in layer 2, and it says which layer answers for each
field: a value pinned by the process environment is shown read-only rather than
accepting an edit that would do nothing. Bootstrap keys (`CORP_DATA_PATH`,
`CORP_LOG_LEVEL`, `CORP_UI_HOST`, `CORP_UI_PORT`, `CORP_UI_TOKEN`) must be readable
before the database opens, so they live in `.env` and apply on restart.

LLM API keys saved in the console are encrypted in SQLite. Supply the master
key through the service environment or a mounted secret file outside the data
directory. Follow the [security guide](docs/securite.md#secrets-au-repos) to
migrate credentials from earlier versions.

## Structure

Seven directories, seven ranks, and a rule held by a test rather than by good
intentions: **a module of rank *n* imports only ranks ≤ *n***, deferred imports
included. `tests/test_layers.py` reads the import graph with the AST and fails on a
new upward edge, and equally on a violation that was fixed and not struck off the
list.

```text
kernel/ 0   stdlib only        providers/ 3   the outside world
config/ 1   settings resolver  domain      4   agents, tools, documents, sitegen
store/  2   the only sqlite3   app/       5   use cases, no transport
                               api/ cli/  6   HTTP, CLI, MCP. Nothing imports these
```

Reading a setting no longer loads `requests` or `subprocess`, and the domain cannot
touch the network, sqlite or a subprocess: a gate rather than an observation.
[docs/architecture-code.md](docs/architecture-code.md) has the table and the
measurements; [docs/adr/](docs/adr/) has one decision per file.

## Compliance (France / EU)

Self-hosting the operations does not exempt the business from the law.
[docs/conformite-fr.md](docs/conformite-fr.md) covers the parts that bite:
e-invoicing through an approved PDP (Factur-X, the 2027 B2B mandate), the legal
notice a commercial site must carry, ten-year archival, the choice of legal form,
and where the EU AI Act classifies an agent as high-risk. Read it before you point
this at real customers.

Two things corparius does rather than claims. The notice fields are typed once in
the console and the page renders **only what was filled**, because a heading over
a blank says the company looked and found nothing. And connecting a bank (Qonto,
alongside a Stripe link) proves the credentials and nothing else: no invoice is
created, nothing is transmitted, and corparius does not assert that any bank is an
approved platform. That fact lives in a public register, not in this code.

## Documentation

| Doc | Covers |
| --- | --- |
| `docs/architecture.md` | architecture diagrams, agent execution, data, recovery, security and deployment |
| [Data persistence](docs/persistance.md) | storage layout, SQLite transactions, backup and recovery |
| [Versioned workflows](docs/workflows.md) and [Python SDK](docs/sdk.md) | reusable business workflows, project access, extension development and HTTP client |
| [Company knowledge graph](docs/knowledge.md) | interactive 3D map and local GraphRAG with source passages and relationship paths |
| `docs/architecture-code.md` | seven directories, seven ranks, and the test that enforces the rule |
| `docs/adr/` | architecture decisions, one per file, each carrying its measurement |
| `docs/console.md` | the operator console (API, security model) |
| `docs/llm-providers.md` | every free LLM provider: limits, keys, privacy notes |
| `docs/securite.md` | the safety firewall and the Agent SRE mapping |
| `docs/conformite-fr.md` | e-invoicing (PDP, Factur-X), the legal notice, legal forms, EU AI Act |
| `docs/backlog.md` `docs/lean.md` | the CEO-governed backlog; pull flow, WIP limits, kaizen |
| `docs/integrations.md` | the real-or-mock backend pattern (Stripe, SMTP) |
| `docs/site.md` `docs/deploiement.md` | sales-site generator and multi-provider publishing |
| `docs/leads.md` `docs/pipeline.md` | lead research, enrichment, deliverability, signals |
| `docs/mcp.md` | driving corparius from any MCP host |
| `docs/plugins.md` `docs/skills.md` | writing plugins; teaching a company its trade in prose |
| `docs/documents.md` `docs/apps.md` | the company's own files; its own apps on its own providers |
| `docs/memoire.md` | yesterday vs what stays true: durable memory |
| `docs/install.md` `docs/versionnement.md` | download/run per OS; how a version is decided |
| `docs/roadmap-90j.md` | the 90-day build cycle |
| [`docs/refonte.md`](docs/refonte.md) | product direction, delivery milestones and run receipt contract |
| `docs/reverse-engineering/` | teardowns of NanoCorp, Polsia, Uclic, OpenWorker and others |

## Support

corparius is free, MIT-licensed and self-hosted; there is no paid tier and no
telemetry. If it earns its keep in your homelab, you can support the work through
[GitHub Sponsors](https://github.com/sponsors/MariusYvard).

## Contributing

Issues and pull requests are welcome. Keep changes surgical, match the existing
conventions (dataclass config, provider registries with a local fallback, mock mode
must keep working offline) and make sure `python -m pytest` stays green. New
providers belong in the `OPENAI_COMPAT_PROVIDERS` registry with a documentation row
in `docs/llm-providers.md`.

## License

MIT. See [LICENSE](LICENSE).

Reference implementation for research and self-hosting. Autonomous outreach,
billing and publishing carry legal and reputational risk; you are the operator and
the agent acts on your behalf. Keep the HITL gate on anything that spends money or
ships code.
