# Corparius

**A self-hosted runtime for scheduled agents and versioned workflows.** Run it
from the desktop console, CLI, or HTTP API. Review consequential actions before
they execute, and inspect what happened when a run is retried or interrupted.

[![CI](https://img.shields.io/github/actions/workflow/status/MariusYvard/corparius/ci.yml?branch=main&label=CI)](https://github.com/MariusYvard/corparius/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/corparius)](https://pypi.org/project/corparius/)
[![License](https://img.shields.io/badge/license-MIT-2456D3)](LICENSE)

[Download](#get-corparius) · [Try a workflow](#try-a-workflow) · [Ask the docs](#ask-the-docs) · [How it works](#how-it-works) · [Documentation](#documentation)

![Corparius desktop console showing the message and recipient of a simulated parcel reply before approval](docs/screenshots/portfolio-review.png)

*The parcel demo shows the exact reply and recipient before the operator approves it.*

## Get Corparius

Choose a [desktop download](https://github.com/MariusYvard/corparius/releases/tag/v0.6.3) for Windows x64, macOS Apple Silicon or Intel, or Linux x64. See the [installation guide](docs/install.md) for platform requirements and [checksums](https://github.com/MariusYvard/corparius/releases/download/v0.6.3/SHA256SUMS).

Start the browser console with Python 3.10+.

```bash
python -m pip install corparius
corparius ui
```

Open [the local console](http://127.0.0.1:8600/). The bundled demo uses synthetic
data and a mock model and runs offline. For source, Docker and desktop setup,
see the [console guide](docs/console.md) and [deployment guide](docs/deploiement.md).

## Try a workflow

1. Select the bundled **CVBoost** company and open **Workflows → Portfolio case**.
2. Replay the form event. **Duplicate accepted · same run** confirms that the run ID was reused.
3. Advance the intake and customer-care steps. Review the draft, approve it and advance the simulated send.
4. Open **Inputs and fingerprints** to inspect the event, handoff and delivery receipt.

The [recovery walkthrough](docs/workflows.md#dossier-portfolio) interrupts a run after the simulated recipient commits. It shows how Corparius recovers the same receipt on restart. The [SDK guide](docs/sdk.md) includes a runnable extension.

## Ask the docs

The documentation pilot on `main` uses Corparius’s BM25 and graph retrieval on a
selected set of public project guides. A real model selects excerpts. Each
displayed quotation is checked against its source passage and includes a file,
section and line. The pilot can abstain when the retrieved material falls short.

```bash
python -m examples.docs_rag "How many evidence passages can a Knowledge search return?"
```

Run it from the source checkout with Corparius installed and an authenticated
Cloudflare CLI. The [pilot guide](docs/docs-rag.md) covers setup, example results
and abstention tests. The [Knowledge console](docs/knowledge.md) uses the same
retrieval engine to query company files and operational records.

## How it works

| Capability | What to inspect |
| --- | --- |
| **Scheduled agents** | Role-based schedules, model routing, token budgets and tool policy. [Architecture](docs/architecture.md) · [Model providers](docs/llm-providers.md) |
| **Versioned workflows** | Pinned inputs and plans, human approvals, SQLite checkpoints and idempotent retries. [Workflow design](docs/workflows.md) · [Storage](docs/persistance.md) |
| **Document retrieval** | Cited passages, typed links and a source inspector in the console. [Knowledge graph](docs/knowledge.md) · [Company files](docs/documents.md) |
| **Extensions and interfaces** | CLI, HTTP API, Python SDK, MCP, plugins and reusable skills. [SDK and API](docs/sdk.md) · [MCP](docs/mcp.md) · [Plugins](docs/plugins.md) |

The default approval gates cover `deploy_site`, `send_financial_transaction` and
`publish_production_code`. See [security and credentials](docs/securite.md) and
[operating constraints](docs/conformite-fr.md).

<details>
<summary>Desktop console preview</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/console-dark.png">
  <img src="docs/screenshots/console.png" alt="Corparius operator console showing the company dashboard">
</picture>

</details>

## Documentation

- **Operate Corparius** · [Install](docs/install.md) · [Console](docs/console.md) · [Deploy and back up](docs/deploiement.md) · [Troubleshooting demo](docs/showcase.md)
- **Build with Corparius** · [SDK and HTTP API](docs/sdk.md) · [MCP](docs/mcp.md) · [Code layout](docs/architecture-code.md) · [Architecture decisions](docs/adr/README.md)
- **Contribute** · [Guide](CONTRIBUTING.md) · [Issues](https://github.com/MariusYvard/corparius/issues) · [MIT license](LICENSE)

<details>
<summary>Full documentation and command index</summary>

| Area | Guides |
| --- | --- |
| Workflows and company | [Versioning](docs/versionnement.md) · [Pipeline](docs/pipeline.md) · [Lean routines](docs/lean.md) · [Backlog](docs/backlog.md) · [Memory](docs/memoire.md) |
| Extensions | [Skills](docs/skills.md) · [Company apps](docs/apps.md) · [Integrations](docs/integrations.md) |
| Publishing and customer operations | [Site](docs/site.md) · [Leads](docs/leads.md) |
| Project direction | [Refactoring notes](docs/refonte.md) · [Roadmap](docs/roadmap-90j.md) |

### CLI commands

| Task | Commands |
| --- | --- |
| Run a company | `new` `delete` `init` `run` `runs` `workflow-show` `status` `board` `flow` `tasks` `task` `docs` |
| Review work | `ceo` `approvals` `approve` `reject` `rules` `inbox` `memory` |
| Publish | `site` `deploy` `repo` `apps` |
| Check models | `bench` `preflight` `evaluate` `claude` |
| Extend | `plugin` `skills` |
| Maintain | `doctor` `ui` `set` `mail` `backup` `restore` `update` `secrets` |
| Manage devices | `pair` `clients` `revoke` |

Run `corparius <command> --help` for options.

### Engineering examples

[Recover a delivery receipt](examples/portfolio_case.py) ·
[Run an SDK extension](examples/run_sdk_extension.py) ·
[Trace a citation through the graph](tests/test_knowledge.py) ·
[Check the layer boundaries](tests/test_layers.py)
### Model targets

The registry includes 14 OpenAI-compatible providers with a free tier or trial
quota. Check the [provider guide](docs/llm-providers.md) for availability and data
handling.

`groq:` `cerebras:` `openrouter:` `mistral:` `gemini:` `nvidia:` `github:` `cohere:`
`huggingface:` `ovh:` `zhipu:` `siliconflow:` `cloudflare:` `alibaba:`

Other targets include local Ollama, `openai:` and `custom:`.

</details>
