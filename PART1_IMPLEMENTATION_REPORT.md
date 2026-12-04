# Part 1 – Implementation report

Date: 2026-12-04. Scope: implementation only. **Nothing was installed, started or tested.**
The only checks run were static: every Python file parses, every internal
`from app… import X` resolves to a real symbol, and no name is used without being defined
or imported. Those checks say nothing about runtime behaviour; Part 2 will.

## 1. What was implemented

A multi-tenant agentic RAG service with:

- **Ingestion** of PDF (per page), DOCX, TXT and Markdown: signature checks, zip-bomb guard,
  deduplication by hash, replace-by-name with versioning, deletion, per-chunk injection scan.
- **Retrieval**: ChromaDB, Azure AI Search and in-memory stores behind one interface; BM25
  per tenant; weighted or RRF fusion; query rewrite and multi-query; metadata, threshold,
  keyword and diversity filters; lexical, cross-encoder and LLM rerankers; context window;
  redaction of injected spans.
- **Grounded generation**: evidence gate, JSON output with `[n]` citations, verbatim-quote
  verification with one repair round, refusal on failure, output guard, extractive mode
  without a model.
- **Agents**: LangGraph workflow (guard → plan → act → synthesize), LLM planner with
  code-checked plans and a rule-based fallback, six typed tools, approval workflow with
  four-eyes rule, persisted runs, conversation and long-term memory per (tenant, user),
  limits on steps, tool calls, tool time and run time.
- **Security**: local HS256 and Entra ID RS256/JWKS authentication, RBAC, document ACLs
  enforced inside queries, injection detection, log redaction, Key Vault secrets, upload and
  request limits, rate limiting, security headers, audit log.
- **REST API** (all required endpoints plus run listing, approval, tools, identity, LLMOps,
  audit), **MCP server** (4 tools, HTTP with token verification or stdio).
- **Evaluation**: dataset schema, synthetic dataset (9 documents, 26 RAG cases, 10 agent
  cases), deterministic retrieval/answer/agent metrics, LLM-judge metrics kept separate,
  regression comparison and quality gate, JSON/CSV export, CLI.
- **LLMOps**: structured logs with request/trace ids, OpenTelemetry spans, token/cost
  ledger, per-stage latency percentiles, model registry.
- **Frontend**: Streamlit console (sign-in, documents, ask, agents with approvals,
  evaluation dashboard, operations).
- **Delivery**: Dockerfile (non-root), docker-compose (Ollama + API + UI + optional MCP),
  GPU override, GitHub Actions CI, Bicep template for Azure Container Apps.

Size: 176 files; about 8,800 lines in `app/`, 1,700 in `tests/` (121 test functions),
600 in `frontend/`.

## 2. Architecture summary

Interface (REST, MCP, UI) → policy (authentication, RBAC/ACL, screening, output guard,
audit) → services (RAG, ingestion, agent orchestrator) → engines (retrieval pipeline,
generator, planner, tool registry) → providers (LLM, embeddings, vector store, BM25,
SQL repositories). All wiring is in `app/core/container.py`. Main rules: authorization
goes into the query; document text is untrusted; the agent's plan is fixed before it reads
documents; providers are swapped by configuration and never silently.
Details: `docs/ARCHITECTURE.md`.

## 3. Repositories and the exact components reused

All three repositories were reachable and read on 2026-12-04. Per-function detail is in
`REUSE_ANALYSIS.md`.

| Repository | Files read | Adapted into |
|---|---|---|
| NirDiamant/RAG_Techniques | `all_rag_techniques_runnable_scripts/fusion_retrieval.py`, `reranking.py`, `query_transformations.py`, `multi_faceted_filtering.py`, `context_enrichment_window_around_chunk.py`; `evaluation/evalute_rag.py`; `helper_functions.py` | `rag/retrieval/fusion.py` (+2 bug fixes), `rag/reranking/cross_encoder.py`, `rag/reranking/llm.py`, `rag/query/transformations.py`, `rag/retrieval/filters.py`, `rag/retrieval/context_window.py`, `evaluation/metrics/llm_judge.py` (prompt idea) |
| NirDiamant/GenAI_Agents | `human_in_the_loop_approval_agent.ipynb`, `plan_then_execute_from_scratch.ipynb`, `trace_based_agent_evaluation.ipynb`, `memory-agent-tutorial.ipynb`, `designing_tools_for_agents.ipynb`, `scripts/mcp_server.py` | `agents/approval.py`, `agents/planner.py` (plan checks), `llmops/cost_tracking.py`, `evaluation/metrics/agent.py`, `evaluation/agent_evaluator.py`, `evaluation/regression.py`; memory scoping, tool design and MCP were patterns only |
| Shubhamsaboo/awesome-llm-apps | `rag_tutorials/agentic_typed_rag_pydanticai/rag.py`, `agent.py`; `knowledge_graph_rag_citations/knowledge_graph_rag.py`; `hybrid_search_rag/main.py` | `rag/chunking/chunker.py`, `rag/retrieval/text.py`, `rag/embeddings/hashing.py`, `rag/citations/validator.py`, refusal gate in `rag/generation/generator.py`; UI layout pattern |

Defects found in the sources while adapting them: the fusion function adds scores of
different chunks (misaligned orders) and divides by zero on equal scores; the evaluation
helper's `calculate_average_scores` is an empty stub; the MCP example uses the `FastMCP`
import that no longer exists in `mcp` 2.x.

## 4. New components (no suitable source)

Authentication and authorization, prompt-injection detector and containment, output guard
and log redaction, tool registry, LangGraph wiring and run persistence, tenant-scoped
storage, the three vector stores, BM25 index, RRF, retrieval pipeline, extractive
generation, FastAPI layer and middleware, MCP tools and token verifier, deterministic
metrics, evaluation runner and dataset, tracing/latency/model registry, Streamlit console,
Docker/CI/Bicep.

## 5. Files created

Everything in the repository is new (the folder was empty). Main groups:

- `app/` – application code (api, core, llm, rag, agents, security, mcp, evaluation, llmops, storage)
- `tests/unit/` (10 files), `tests/integration/` (API, MCP), `tests/helpers.py`, `tests/conftest.py`
- `frontend/` – `Home.py`, `pages/1_Documents.py` … `5_Operations.py`, `aegis_ui/client.py`
- `data/eval/` – `dataset.json`, `README.md`, 9 documents
- `scripts/` – `seed_demo.py`, `issue_dev_token.py`, `run_eval.py`, `api_examples.sh`, `capture_screenshots.py`
- `infra/azure/` – `main.bicep`, `main.parameters.example.json`
- `docs/` – ARCHITECTURE, RAG_PIPELINE, AGENT_WORKFLOWS, SECURITY, EVALUATION, AZURE_DEPLOYMENT, MCP_INTEGRATION, LLMOPS, DEVELOPMENT, `screenshots/README.md`
- Root – README, REUSE_ANALYSIS, THIRD_PARTY_NOTICES, LICENSE, pyproject.toml, Dockerfile,
  docker-compose.yml, docker-compose.gpu.yml, .dockerignore, .env.example, .gitignore,
  `.github/workflows/ci.yml`, this report.

A git repository was initialised; nothing has been committed.

## 6. Azure services supported (code written, not exercised)

Azure OpenAI (chat and embeddings, API key or managed identity), Azure AI Search (index
creation, hybrid + vector + semantic ranker, tenant filter), Microsoft Entra ID (JWKS token
validation, app roles), Azure Key Vault (secret provider), Azure Container Apps (Bicep with
managed identity, role assignments, Azure Files, probes).

## 7. Security features

Signed-token identity only; RBAC (viewer/contributor/admin); document visibility and ACLs;
tenant and ACL filters inside every vector and keyword query; per-tenant Chroma
collections; uniform 404 for hidden resources; injection screening (block ≥ 0.8) and
redaction (≥ 0.5); untrusted-content wrapping; plan-before-read; tool allowlist,
permissions, strict schemas, timeouts and limits; approval with four-eyes rule; output
guard against links/images/prompt leaks/credentials; upload signature checks and zip-bomb
guard; request size limit while streaming; rate limiting; security headers; safe error
bodies; log redaction; audit table; Key Vault. Residual risks: `docs/SECURITY.md`.

## 8. Evaluation framework

`app/evaluation/` with `datasets/schema.py`, `metrics/{retrieval,generation,llm_judge,agent}.py`,
`rag_evaluator.py`, `agent_evaluator.py`, `regression.py`, `reporting.py`, `cli.py`
(`aegis-eval`). Five predefined configurations (vector only → hybrid + rerank + rewrite),
offline mode for CI, baseline comparison and quality gate. **No scores exist yet.**

## 9. Known limitations and risks for Part 2

- **Not executed.** Expect import-time and runtime fixes. Places most likely to need them,
  because they depend on library versions released after my training data and checked only
  against documentation:
  - `mcp` 2.3 (`MCPServer`, `Client(server)` in-memory, `result.structured_content`,
    `tool.input_schema`, `is_error` attribute names) – `app/mcp/server.py`, `tests/integration/test_mcp.py`;
  - `openai` 3.x error constructors used in `tests/unit/test_llm_and_llmops.py`;
  - ChromaDB 1.5 `get_or_create_collection(configuration=…, embedding_function=None)` and `include=["embeddings"]` return types;
  - LangGraph 1.2 `stream(stream_mode="values")` with pydantic objects in state;
  - Streamlit 1.68 widget labels used by `scripts/capture_screenshots.py`.
- `min_evidence_score=0.3` is a guess; it must be calibrated with the evaluation runner.
- With `qwen2.5:3b`, strict citation checking may refuse often; measure before tuning.
- Azure code paths cannot be validated without a subscription.
- MCP server and API share a Chroma volume in docker-compose (documented caveat).
- README screenshot links are empty until Part 2 captures them.

## 10. Instructions for Part 2

Start a new session in this folder and give it the Part 2 prompt. Recommended order:

1. Read `README.md`, this report, `REUSE_ANALYSIS.md`, `docs/ARCHITECTURE.md`,
   `docs/SECURITY.md`, `docs/EVALUATION.md`, `docs/AZURE_DEPLOYMENT.md`.
2. Environment: Python 3.12 is installed (`/usr/bin/python3`, 3.12.3); Ollama is installed
   (server was not running); Docker is installed; GPU: RTX 4050 6 GB.
3. Install:
   ```bash
   python3.12 -m venv .venv && source .venv/bin/activate
   pip install -e ".[dev,ui,azure,screenshots]"
   ```
4. Offline tests first (no model needed): `pytest -m "not ollama and not azure"`. Fix real
   defects in the code, not the tests (see the list in §9 for likely spots).
5. Lint/types/security: `ruff check .`, `ruff format --check .`, `mypy app`, `bandit -c pyproject.toml -r app`, `pip-audit`.
6. Configure: `cp .env.example .env` (only if `.env` does not exist), generate
   `AEGIS_AUTH__LOCAL_JWT_SECRET`, keep `AEGIS_AUTH__ENABLE_DEV_TOKEN_ENDPOINT=true`.
7. Models: `ollama serve` (if not running as a service), `ollama pull qwen2.5:3b`,
   `ollama pull nomic-embed-text`.
8. Run: `uvicorn app.main:app`, `python scripts/seed_demo.py`, `cd frontend && streamlit run Home.py`,
   `python -m app.mcp --transport streamable-http`. Exercise `scripts/api_examples.sh`.
9. Evaluation: offline run (`aegis-eval --llm none --embeddings hashing`), then with Ollama
   (`aegis-eval --configs vector_only,hybrid,hybrid_rerank,hybrid_rerank_rewrite --judge`).
   Save the first trusted run as `evaluation_results/baseline.json`.
10. Security tests from the Part 2 prompt; record them in `SECURITY_TEST_REPORT.md`.
11. Docker: `docker compose up -d --build`; check health, non-root user, logs, restarts.
12. Screenshots: `python scripts/capture_screenshots.py` → `docs/screenshots/`.
13. Azure: no subscription → mark every Azure check BLOCKED and use the checklist in
    `docs/AZURE_DEPLOYMENT.md` §6 as the deployment checklist.
14. Write `TEST_REPORT.md`, `SECURITY_TEST_REPORT.md`, `EVALUATION_REPORT.md`,
    `LLMOPS_VALIDATION_REPORT.md`, `AZURE_VALIDATION_REPORT.md`, `FINAL_PROJECT_REPORT.md`.
