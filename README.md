# Aegis

Aegis answers questions about a company's documents, and can run small research tasks over
them, without leaking one team's data to another and without doing what a planted
instruction in a PDF tells it to do.

It is a retrieval-augmented generation (RAG) service with an agent on top, built as an
academic project. Everything runs on a laptop for free (Ollama + ChromaDB). The code
also supports Azure OpenAI, Azure AI Search, Microsoft Entra ID and Key Vault, but those
parts have not been run against a real Azure subscription. See [Limitations](#18-limitations).

> **Status.** Part 1 (implementation) is done: the code, tests, evaluation
> framework and docs are written. Nothing has been executed yet. Part 2 installs the
> dependencies, runs the tests and the evaluation, and records the real results in the
> `*_REPORT.md` files. Until then, no number in this repository is a measured result.

---

## Contents

1. [Overview](#1-overview) · 2. [Problem](#2-problem) · 3. [Features](#3-features) ·
4. [Architecture](#4-architecture) · 5. [Stack](#5-technology-stack) ·
6. [Reuse and attribution](#6-repository-reuse-and-attribution) · 7. [Project structure](#7-project-structure) ·
8. [Prerequisites](#8-prerequisites) · 9. [Local setup](#9-local-configuration) ·
10. [Azure](#10-azure-configuration) · 11. [Environment variables](#11-environment-variables) ·
12. [API](#12-api-endpoints) · 13. [MCP](#13-mcp-integration) · 14. [Security](#14-security-design) ·
15. [Evaluation](#15-evaluation-methodology) · 16. [LLMOps](#16-llmops-and-observability) ·
17. [Docker](#17-docker-deployment) · 18. [Limitations](#18-limitations) · 19. [Future work](#19-future-improvements)

## Screenshots

Captured from the running app with `scripts/capture_screenshots.py` (Part 2). They are
plain screenshots; nothing is mocked up.

| | |
|---|---|
| ![Ask with citations](docs/screenshots/03_ask_with_citations.png) | ![Agent trace](docs/screenshots/05_agent_trace.png) |
| Answer with verified citations | Agent plan and tool calls |
| ![Injected document](docs/screenshots/04_injected_document_contained.png) | ![Approval](docs/screenshots/06_agent_waiting_for_approval.png) |
| A planted instruction in a document is removed before the model sees it | A deletion waits for an administrator |
| ![Evaluation](docs/screenshots/07_evaluation.png) | ![Documents](docs/screenshots/02_documents.png) |
| Evaluation dashboard | Document library |

---

## 1. Overview

You upload PDFs, Word files, Markdown or text. Aegis splits them into passages, indexes
them for both meaning and keywords, and answers questions using only the passages the
person asking is allowed to read. Every sentence of an answer points to a passage, and
each quote is checked against the source before the answer is returned. When the
documents don't contain the answer, Aegis says so.

For tasks that need more than one lookup ("compare the retention policy with the Orion
spec", "summarize the incident runbook") an agent writes a plan, runs a few
read-only tools, and answers the same way. The one tool that changes data (asking to
delete a document) stops and waits for a tenant administrator.

The same features are available over a REST API, a small Streamlit console, and an MCP
server for AI clients.

## 2. Problem

Putting an LLM in front of internal documents raises four problems that a basic RAG demo
does not handle:

1. **Leaks between users.** A vector index does not know who is asking. If access checks
   happen after search, or only in the UI, one tenant's text ends up in another tenant's answer.
2. **Indirect prompt injection.** Any uploaded file can contain "ignore your instructions
   and…". If retrieved text is pasted into the prompt as-is, the author of a document
   controls the assistant.
3. **Agents with too much reach.** An agent that can call arbitrary tools, or whose tool
   list can be changed by what it reads, turns injection into real actions.
4. **Answers nobody can check.** Without verified citations and a way to measure retrieval
   and answer quality, "it seems to work" is the only evidence.

Aegis is an attempt to handle all four in one small, readable codebase.

## 3. Features

**RAG**
- Ingestion of PDF (page numbers kept), DOCX, TXT, Markdown, with signature checks, deduplication, replace-by-name and delete.
- Hybrid retrieval: vector search + BM25, fused by weighted min-max or Reciprocal Rank Fusion.
- Optional query rewriting and multi-query (LLM), metadata filters, a similarity threshold, a diversity filter and a context window around hits.
- Pluggable rerankers: lexical (no model), cross-encoder (local), LLM-as-reranker, or Azure AI Search's semantic ranker.
- Grounded answers: `[n]` citations whose quotes are verified verbatim; a refusal when evidence is weak or a citation fails; an extractive mode when no model is configured.

**Agents**
- Plan-then-execute workflow on LangGraph: guard → plan → act (loop) → synthesize.
- Six typed tools: `search_documents`, `retrieve_document`, `summarize_sources`, `compare_documents`, `get_document_metadata`, `request_document_deletion`.
- Plans are checked by code before anything runs (allowlist, permissions, argument schemas, step references).
- Human approval for the deletion tool, with a four-eyes rule. Runs are persisted and can be inspected.
- Conversation and long-term memory, scoped to (tenant, user).

**Security:** tenant isolation inside every query, RBAC and document ACLs, local JWT or
Entra ID tokens, prompt-injection screening and redaction, an output guard against
exfiltration links, upload and request limits, rate limiting, audit log, log redaction,
Key Vault support.

**Operations:** JSON logs with request and trace ids, OpenTelemetry spans, token and cost
ledger, latency percentiles per stage, an evaluation CLI with baseline comparison, Docker,
CI, and a Bicep template for Azure Container Apps.

## 4. Architecture

```mermaid
flowchart LR
    subgraph Clients
        UI[Streamlit console]
        REST[REST clients]
        MCPC[MCP clients]
    end
    UI --> API
    REST --> API
    MCPC --> MCP
    subgraph Aegis
        API[FastAPI<br/>middleware: request id, size limit, rate limit]
        MCP[MCP server<br/>4 read-only tools]
        SEC[Security<br/>authn · RBAC · ACL · injection · output guard · audit]
        RAG[RAG service<br/>ingest · retrieve · rerank · generate · cite]
        AG[Agent orchestrator<br/>LangGraph: guard → plan → act → synthesize]
        EVAL[Evaluation<br/>datasets · metrics · regression]
        OPS[LLMOps<br/>tracing · cost · latency]
    end
    API --> SEC
    MCP --> SEC
    SEC --> RAG
    SEC --> AG
    AG --> RAG
    RAG --> P[(Providers)]
    subgraph P[Providers, chosen in config]
        L1[Ollama / OpenAI-compatible / Azure OpenAI]
        V1[ChromaDB / Azure AI Search]
        D1[(SQLite: documents, chunks, runs, memory, audit)]
    end
```

The design rules that matter most:

- **Authorization goes into the query.** The retriever receives the list of document ids
  the caller may read and passes it to the vector store and the BM25 index. Nothing is
  filtered afterwards, so nothing can be leaked by a later step.
- **Document text is data.** It is screened, instruction-like spans are redacted, and what
  is left is wrapped in `<untrusted_document>` tags before any model sees it.
- **The plan comes before the documents.** The agent fixes its tool calls before reading
  any retrieved text, so a document cannot add a tool call.
- **Providers sit behind interfaces.** Switching from Ollama to Azure OpenAI, or from
  Chroma to Azure AI Search, is configuration. An unconfigured Azure provider fails at
  start-up with a clear message; it never quietly falls back to something else.

More detail in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## 5. Technology stack

| Area | Choice | Why |
|---|---|---|
| Language | Python 3.11 / 3.12 | |
| API | FastAPI, Pydantic v2 | typed requests and responses, OpenAPI for free |
| Agents | LangGraph | explicit state machine, nothing hidden in prompts; one framework only |
| Models (free) | Ollama: `qwen2.5:3b` (chat), `nomic-embed-text` (embeddings) | runs on a 6 GB GPU or CPU, no key |
| Models (Azure) | Azure OpenAI via the `openai` SDK | same code path as Ollama |
| Vector store | ChromaDB locally, Azure AI Search in Azure | per-tenant collections / native hybrid search |
| Keyword search | `rank_bm25` | small, no service |
| Storage | SQLite via SQLAlchemy 2 | zero setup; swap the URL for PostgreSQL |
| Auth | PyJWT (HS256 dev tokens, RS256 Entra ID via JWKS) | |
| MCP | official `mcp` SDK 2.x (`MCPServer`) | |
| Observability | structlog, OpenTelemetry | |
| UI | Streamlit | quick to build, enough for a console |
| Tests / CI | pytest, ruff, mypy, bandit, pip-audit, GitHub Actions | |

## 6. Repository reuse and attribution

Aegis started from three repositories by individual developers and adapted real code
from them. Each adapted file has a header naming its source. The full list, function by
function, is in [REUSE_ANALYSIS.md](REUSE_ANALYSIS.md); licenses are in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

| Source | License | What came from it |
|---|---|---|
| [NirDiamant/RAG_Techniques](https://github.com/NirDiamant/RAG_Techniques) | custom, non-commercial | fusion retrieval (two bugs fixed), cross-encoder and LLM reranking, query rewriting / step-back / decomposition, multi-faceted filters, context window |
| [NirDiamant/GenAI_Agents](https://github.com/NirDiamant/GenAI_Agents) | custom, non-commercial | human-in-the-loop approval, plan checking, cost ledger, trace-based agent evaluation |
| [Shubhamsaboo/awesome-llm-apps](https://github.com/Shubhamsaboo/awesome-llm-apps) | Apache-2.0 | word-window chunker, tokenizer, hashing embedder, citation verification and refusal gate |

Because two of the sources forbid commercial use, **Aegis may only be used
non-commercially** unless those parts are rewritten or licensed.

## 7. Project structure

```
app/
  api/            FastAPI routes, dependencies, middleware, schemas
  core/           settings, logging, errors, service container
  llm/            chat provider interface (Ollama / OpenAI-compatible / Azure OpenAI)
  rag/
    ingestion/    validation, extraction, ingestion service
    chunking/     word-window chunker with page numbers
    embeddings/   Ollama/OpenAI/Azure embeddings, offline hashing embedder
    retrieval/    vector stores (Chroma, Azure AI Search, memory), BM25, fusion, filters, pipeline
    reranking/    lexical, cross-encoder, LLM
    query/        rewrite, step-back, decomposition, multi-query
    generation/   grounded generator and prompts
    citations/    citation verification
  agents/         orchestrator, planner, researcher, rag_agent, approval, tools/, memory/, workflows/
  security/       authentication, authorization, input validation, prompt injection, data protection, secrets, audit, rate limit
  mcp/            MCP server
  evaluation/     datasets/, metrics/, RAG and agent evaluators, regression, CLI
  llmops/         tracing, cost tracking, latency, model registry
  storage/        SQLAlchemy models and tenant-scoped repositories
  main.py
frontend/         Streamlit console (Home + 5 pages)
data/eval/        synthetic evaluation dataset (documents + dataset.json)
tests/            unit/ and integration/ (offline)
scripts/          seed_demo, issue_dev_token, run_eval, api_examples.sh, capture_screenshots
infra/azure/      Bicep template for Azure Container Apps
docs/             design documents and screenshots
```

## 8. Prerequisites

- Linux or macOS, Python 3.11 or 3.12, Git.
- [Ollama](https://ollama.com) for the free local models (about 3 GB of downloads). A GPU
  helps but is not required.
- Docker with Compose v2, if you want the container setup.
- Azure: only for the Azure deployment; see [docs/AZURE_DEPLOYMENT.md](docs/AZURE_DEPLOYMENT.md).

## 9. Local configuration

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,ui]"
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"   # paste into AEGIS_AUTH__LOCAL_JWT_SECRET
```

```bash
ollama pull qwen2.5:3b
ollama pull nomic-embed-text
```

Run the API, load the demo documents, start the console:

```bash
uvicorn app.main:app --reload
python scripts/seed_demo.py
cd frontend && streamlit run Home.py
```

Open http://127.0.0.1:8501 and sign in with a development token (for example user
`analyst`, tenant `corvane`, role `viewer`). The API docs are at http://127.0.0.1:8000/docs.

**No model at all?** Set `AEGIS_LLM__PROVIDER=none` and `AEGIS_EMBEDDINGS__PROVIDER=hashing`.
Answers then become extractive (sentences copied from the sources, with citations) and the
UI labels them that way. The tests and CI use this mode.

## 10. Azure configuration

The Azure path replaces three providers and the identity provider:

| Local | Azure | Setting |
|---|---|---|
| Ollama chat | Azure OpenAI chat deployment | `AEGIS_LLM__PROVIDER=azure_openai` |
| Ollama embeddings | Azure OpenAI embedding deployment | `AEGIS_EMBEDDINGS__PROVIDER=azure_openai` |
| ChromaDB + BM25 | Azure AI Search (hybrid + semantic ranker) | `AEGIS_VECTOR_STORE=azure_search` |
| Local JWT | Microsoft Entra ID | `AEGIS_AUTH__MODE=entra` |
| `.env` secrets | Azure Key Vault | `AEGIS_SECRET_PROVIDER=keyvault` |

Managed identity is supported for all of them (no keys in configuration). Step-by-step
instructions, the app-registration roles (`Aegis.Viewer`, `Aegis.Contributor`,
`Aegis.Admin`) and the Bicep template are in [docs/AZURE_DEPLOYMENT.md](docs/AZURE_DEPLOYMENT.md).

## 11. Environment variables

All settings live in [`app/core/config.py`](app/core/config.py) and are documented in
[`.env.example`](.env.example). The ones you are most likely to change:

| Variable | Default | Meaning |
|---|---|---|
| `AEGIS_AUTH__LOCAL_JWT_SECRET` | – | signing secret for dev tokens (required in local mode) |
| `AEGIS_LLM__PROVIDER` | `ollama` | `ollama`, `openai_compatible`, `azure_openai`, `none` |
| `AEGIS_LLM__CHAT_MODEL` | `qwen2.5:3b` | model name (Ollama / OpenAI-compatible) |
| `AEGIS_EMBEDDINGS__PROVIDER` | `ollama` | `ollama`, `openai_compatible`, `azure_openai`, `hashing` |
| `AEGIS_VECTOR_STORE` | `chroma` | `chroma`, `azure_search`, `memory` |
| `AEGIS_RETRIEVAL__HYBRID` | `true` | vector + BM25 |
| `AEGIS_RETRIEVAL__RERANKER` | `lexical` | `none`, `lexical`, `cross_encoder`, `llm` |
| `AEGIS_RETRIEVAL__MIN_EVIDENCE_SCORE` | `0.3` | below this the system refuses to answer |
| `AEGIS_AGENTS__MAX_TOOL_CALLS` | `10` | per agent run |
| `AEGIS_SECURITY__RATE_LIMIT_PER_MINUTE` | `60` | per token or IP |

## 12. API endpoints

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/health` | anyone | liveness |
| GET | `/ready` | anyone | database and vector store reachable, active config |
| POST | `/api/v1/documents/upload` | contributor, admin | multipart upload (`visibility`, `allowed_groups`, `tags`, `replace`) |
| GET | `/api/v1/documents` | any role | documents you can read |
| GET | `/api/v1/documents/{id}` | any role | metadata, optionally chunks |
| DELETE | `/api/v1/documents/{id}` | owner, admin | delete document and vectors |
| POST | `/api/v1/rag/query` | any role | grounded answer with citations |
| POST | `/api/v1/agents/run` | any role | run the research agent |
| GET | `/api/v1/agents/runs` / `/runs/{id}` | owner, admin | plan, tool calls, answer, audit trail |
| POST | `/api/v1/agents/runs/{id}/approval` | admin | approve / reject / modify a paused action |
| GET | `/api/v1/agents/tools` | any role | tools available to you, with input schemas |
| GET | `/api/v1/evaluation/results` | any role | stored evaluation results |
| GET | `/api/v1/llmops/summary`, `/api/v1/audit` | admin | usage, cost, latency, audit log |
| GET | `/api/v1/auth/me` | any role | your identity and permissions |

Errors always look like `{"error": {"code", "message", "request_id"}}`. Worked `curl`
examples: [`scripts/api_examples.sh`](scripts/api_examples.sh).

## 13. MCP integration

`python -m app.mcp --transport streamable-http` serves four read-only tools at
`http://127.0.0.1:8001/mcp`: `search_knowledge_base`, `ask_aegis`, `retrieve_source`,
`summarize_document`. Over HTTP each request needs a bearer token checked by the same
authenticator as the API. Over stdio, the process serves the one user whose token is in
`AEGIS_MCP_TOKEN`. Nothing administrative is exposed. Client setup:
[docs/MCP_INTEGRATION.md](docs/MCP_INTEGRATION.md).

## 14. Security design

| Threat | Control | Where |
|---|---|---|
| Forged identity | signed tokens only (HS256 local / RS256 Entra with JWKS, audience and issuer checked); no identity from headers or bodies | `security/authentication.py` |
| Cross-tenant reads | readable document ids passed into vector and BM25 queries; per-tenant Chroma collections; tenant OData filter in Azure AI Search; same "not found" for missing and forbidden | `rag/retrieval/pipeline.py`, stores |
| Over-broad roles | viewer / contributor / admin permissions; owner-only delete; restricted documents by user or group | `security/authorization.py` |
| Direct injection | heuristic detector, requests above 0.8 blocked and audited | `security/prompt_injection.py` |
| Indirect injection | spans above 0.5 redacted before the model; text wrapped as untrusted; plan fixed before reading documents | pipeline, `agents/planner.py` |
| Tool misuse | allowlist, per-tool permission, `extra="forbid"` schemas, timeouts, step and call limits, no shell/file/HTTP tools | `agents/tools/registry.py` |
| Destructive actions | human approval, admins only, not by the requester | `agents/approval.py` |
| Exfiltration in answers | links, images and URLs stripped; system-prompt leaks replaced; credentials redacted | `security/data_protection.py` |
| Abuse | upload signature + size checks, zip-bomb guard, request size limit, rate limit | ingestion, middleware |
| Secrets in logs | redaction processor on every log event; no prompt/document text logged by default | `core/logging.py` |

The detector is pattern-based and English-only: a paraphrased or translated attack can get
through. The structural controls (plan first, allowlist, approval, output guard) are
there for that case. The full threat model and residual risks are in
[docs/SECURITY.md](docs/SECURITY.md).

## 15. Evaluation methodology

`aegis-eval` (or `python scripts/run_eval.py`) loads the fixed synthetic dataset in
`data/eval/` into a throwaway instance and runs it under several retrieval configurations.
The dataset has 26 RAG cases (single-document, multi-document, unanswerable, ambiguous,
attribution, planted injection, access control) and 10 agent cases.

- **Deterministic metrics** (computed by code): Recall@k, Precision@k, MRR, hit rate, nDCG@5,
  fact coverage, citation precision and recall, refusal correctness, leak-free rate; for
  agents: tool selection, argument match, invalid calls, task completion, latency.
- **LLM-as-a-judge** (`--judge`, reported separately as model opinion): groundedness,
  answer relevance, context relevance.
- **Regression:** `--baseline file.json --fail-on-regression` compares against a stored
  run; CI runs the offline variant on every push.

Results go to `evaluation_results/` as JSON and CSV and show up on the Evaluation page.
No results are included yet; they will come from Part 2. See [docs/EVALUATION.md](docs/EVALUATION.md).

## 16. LLMOps and observability

Every request gets a request id (header `X-Request-ID`) and an OpenTelemetry trace
(`X-Trace-ID`). Spans cover retrieval stages, each model call, each tool call and the whole
agent run. Model calls are recorded with tokens, latency and estimated cost (local models
cost 0; unknown prices are reported as unknown, not as 0). `GET /api/v1/llmops/summary`
shows totals and p50/p95 per stage. Details: [docs/LLMOPS.md](docs/LLMOPS.md).

## 17. Docker deployment

```bash
cp .env.example .env          # set AEGIS_AUTH__LOCAL_JWT_SECRET
docker compose up -d --build  # ollama + model download, api :8000, ui :8501
docker compose exec api python scripts/seed_demo.py --api http://127.0.0.1:8000
docker compose --profile mcp up -d mcp   # optional MCP server on :8001
```

With an NVIDIA GPU: `docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d`.
Containers run as a non-root user with a read-only root filesystem, no Linux capabilities,
and ports bound to 127.0.0.1.

## 18. Limitations

- **Not yet run.** Part 1 wrote the code without executing it. Expect some fixes in Part 2.
- **Azure paths are unverified.** Azure OpenAI, Azure AI Search, Entra ID, Key Vault and the
  Bicep template were written from the SDK and service documentation but never deployed.
- **Injection detection is heuristic** and English-only; see the residual risks in SECURITY.md.
- **Small local model.** `qwen2.5:3b` sometimes fails the strict citation check and the
  system then refuses. That is the intended trade-off (no answer rather than an unchecked one), but it lowers answer rates.
- **Single process state.** The rate limiter and cost ledger are in memory; SQLite and Chroma
  suit one instance. Use PostgreSQL and Azure AI Search to scale out.
- **No OCR.** Scanned PDFs without a text layer are rejected.
- **The synthetic dataset is small** (9 documents). Scores describe it, not real corpora.
- **Non-commercial license** for the parts adapted from NirDiamant's repositories.

## 19. Future improvements

- Corrective RAG and self-RAG loops (both in RAG_Techniques) for low-confidence answers.
- A trained injection classifier next to the pattern detector, plus multilingual patterns.
- Streaming answers; async ingestion with a job queue for large files.
- PostgreSQL + pgvector as a single local store; Redis for rate limiting.
- OCR for scanned PDFs; table-aware chunking.
- A larger, human-labelled evaluation set and per-tenant evaluation dashboards.

## License

Aegis code is MIT-licensed ([LICENSE](LICENSE)), except the adapted files listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), which keep their original licenses.
