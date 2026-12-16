# Corparius documentation RAG pilot

Ask about installation, the local console, workflows, the SDK or Knowledge. The
pilot indexes a fixed set of public project guides and reuses the Corparius
retriever, which ranks passages with BM25 and follows links between documents.

## Run from the checkout

Use Python 3.10+ and install Corparius in your virtual environment. Install and
authenticate the [Cloudflare CLI](https://developers.cloudflare.com/cf/get-started/)
with access to Workers AI. Run these commands from the repository root.

```bash
python -m pip install -e .
python -m examples.docs_rag "How many evidence passages can a Knowledge search return?"
python -m examples.docs_rag "How much does the Corparius Enterprise SLA cost per month?"
```

The pilot sends the question and up to eight excerpts from the selected public
guides to Workers AI. It requests `@cf/meta/llama-3.3-70b-instruct-fp8-fast`.
Keep questions free of confidential information. The corpus comes from the
checkout, independent of company workspaces and their stored records.

| Result | Meaning |
| --- | --- |
| `answered` | Each quotation matched an excerpt from the cited passage. `source` is repository-relative and `line` marks the start of the source section. |
| `abstained` | The retriever found no passages, the model found insufficient evidence, or its proposed quotations could not be verified. |
| `unavailable` | The inference call failed. The command exits with status 1. |

The response contains the verified quotations themselves. Verbatim matching
establishes that a quotation exists in the source. Its relevance to a new
question remains a model decision.

## Live-model check on 16 December 2026

| Question | Observed result |
| --- | --- |
| How many evidence passages can a Knowledge search return? | Up to eight, cited from [Knowledge](knowledge.md#architecture). |
| Que renvoie une requête répétée avec la même clé lors du lancement du workflow ? | The same job, cited from [Workflows](workflows.md#exécution-et-récupération). |
| How do I expose the Docker Compose console beyond localhost? | Use a reverse proxy with `CORP_UI_TOKEN`, cited from [Deployment](deploiement.md#clé-en-main-et-durabilité). |
| How much does the Corparius Enterprise SLA cost per month? | Abstained after the model saw the retrieved passages. |
| Which ISO certification has Corparius received for its Knowledge graph? | Abstained after the model saw the retrieved passages. |
| `zzqxvv jjjzzt` | Abstained before inference because retrieval found no matches. |

## Regression tests

```bash
python -m pytest -q tests/test_docs_rag.py tests/test_knowledge.py
```

The tests cover the public corpus, passage attribution, quotes spanning wrapped
lines, fabricated source IDs, changed quotes, insufficient evidence, and
inference failures. They use model doubles for repeatability.
