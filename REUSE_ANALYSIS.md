# Reuse analysis

This file records what Aegis took from existing repositories, what it changed, and what
was written from scratch. It was written after reading the source files listed below
(read-only, on 2026-12-04). A file is listed as "adapted" only if its code was read and
carried over in modified form. A file is listed as "pattern" if only the idea was used.

## Summary

| Repository | Owner type | License | Used for |
|---|---|---|---|
| [NirDiamant/RAG_Techniques](https://github.com/NirDiamant/RAG_Techniques) | Individual | Custom, non-commercial, attribution required | Hybrid fusion, reranking, query transforms, filters, context window, eval prompts |
| [NirDiamant/GenAI_Agents](https://github.com/NirDiamant/GenAI_Agents) | Individual | Custom, non-commercial, attribution required | Approval workflow, plan checking, trace-based agent evaluation, cost ledger, MCP skeleton |
| [Shubhamsaboo/awesome-llm-apps](https://github.com/Shubhamsaboo/awesome-llm-apps) | Individual | Apache-2.0 | Hashing embedder, tokenizer, word-window chunker, citation verification, refusal gate |

Aegis is an academic (non-commercial) project. That is the condition under which the two
Nir Diamant repositories may be used. If Aegis is ever used commercially, every file marked
"NirDiamant" below must be rewritten or licensed separately. Each adapted file carries a
header naming its source and saying that it was modified, as both licenses require.

## 1. NirDiamant/RAG_Techniques

The repository is a set of notebooks plus runnable scripts in
`all_rag_techniques_runnable_scripts/`. Everything there is built on LangChain, FAISS and
the OpenAI API, and the scripts load a single PDF from disk. None of it is an application.
Aegis keeps the algorithms and drops LangChain, because the platform needs provider-neutral
interfaces, tenant filters and typed outputs.

| Source file | What it does | Aegis file | How it was adapted |
|---|---|---|---|
| `all_rag_techniques_runnable_scripts/fusion_retrieval.py` (`create_bm25_index`, `fusion_retrieval`) | BM25 + vector search, min-max normalisation, `alpha` weighting | `app/rag/retrieval/fusion.py` | Kept the normalisation and the `alpha * vector + (1-alpha) * bm25` formula. Fixed two defects found while reading: (a) the original takes `all_docs`, BM25 scores and vector scores in three different orders and adds them position by position, so scores can belong to different chunks; Aegis aligns all scores by `chunk_id`. (b) It divides by `max - min` with no guard, which fails when all scores are equal. Added Reciprocal Rank Fusion as a second strategy. |
| `all_rag_techniques_runnable_scripts/reranking.py` (`RatingScore`, `rerank_documents`, `CrossEncoderRetriever`) | LLM 1-10 relevance rating, cross-encoder rerank | `app/rag/reranking/llm.py`, `app/rag/reranking/cross_encoder.py` | Kept the rating prompt and the `RatingScore` schema; the LLM call goes through Aegis' `LLMProvider` with JSON-schema output. Kept the `(query, text)` pair scoring and default model `cross-encoder/ms-marco-MiniLM-L-6-v2`; the model is loaded lazily and only if `sentence-transformers` is installed. |
| `all_rag_techniques_runnable_scripts/query_transformations.py` (`RAGQueryProcessor`) | Query rewrite, step-back query, sub-query decomposition | `app/rag/query/transformations.py` | Kept the three prompt templates (lightly edited). Replaced the line-splitting parser with a JSON-schema response. Added multi-query generation on top of the same prompts. |
| `all_rag_techniques_runnable_scripts/multi_faceted_filtering.py` (`apply_metadata_filter`, `apply_similarity_threshold`, `apply_content_filter`, `apply_diversity_filter`, `multi_faceted_filter`) | Post-retrieval filters | `app/rag/retrieval/filters.py` | Same four filters and the same order. Works on Aegis `ScoredChunk` objects. The diversity filter uses stored vectors instead of re-embedding every document. Metadata filtering here is only a *user* filter; tenant and ACL filters are applied inside the vector store query, never after. |
| `all_rag_techniques_runnable_scripts/context_enrichment_window_around_chunk.py` (`retrieve_with_context_overlap`) | Adds neighbouring chunks around each hit | `app/rag/retrieval/context_window.py` | Same neighbour window and overlap trimming. The original scans the whole FAISS index for every neighbour (`similarity_search("", k=ntotal)`); Aegis looks neighbours up by `(document_id, chunk_index)` in the database. |
| `evaluation/evalute_rag.py` (`evaluate_rag` prompt) | Judge prompt for relevance / completeness / conciseness | `app/evaluation/metrics/llm_judge.py` | Used the judge prompt idea (1-5 scale, JSON output). The original depends on `deepeval` and its `calculate_average_scores` is an empty stub (`pass`), so Aegis writes its own groundedness, answer-relevance and context-relevance judges and its own aggregation. |
| `helper_functions.py` | PDF loading, chunking, FAISS helpers | none | Read for context only. Not reused: Aegis uses `pypdf` per page directly so page numbers survive. |

Consulted but not used: `crag.py`, `self_rag.py`, `adaptive_retrieval.py`, `HyDe_*.py`
(useful later; listed in README "Future improvements").

## 2. NirDiamant/GenAI_Agents

Tutorial notebooks in `all_agents_tutorials/`. Code was extracted from the code cells.

| Source file | What it does | Aegis file | How it was adapted |
|---|---|---|---|
| `all_agents_tutorials/human_in_the_loop_approval_agent.ipynb` (`ApprovalDecision`, `validate_action`, `classify_risk`, `audit`, `run_until_pause`, `resume_with_decision`, LangGraph `interrupt` graph) | Pauses high-risk tool calls for a reviewer, records an audit trail | `app/agents/approval.py` | Kept the decision vocabulary (approve / reject / modify), the "reads are low risk, everything else is gated" rule, the audit event shape and the serialisable approval request. Argument validation now uses the tool's Pydantic input model. The pending request is persisted in the database instead of an `InMemorySaver`, so an approval can arrive in a later HTTP request or after a restart. Added: only an `admin` of the same tenant can decide. |
| `all_agents_tutorials/plan_then_execute_from_scratch.ipynb` (`check_plan`, `bad_args`, `plan`, `chat` cost ledger, `PRICE`) | Planner writes a whole plan before any tool output is read; code checks the plan; the planner retries with the problems | `app/agents/planner.py`, `app/llmops/cost_tracking.py` | Kept the core checks (empty plan, item cap, unknown tool, invalid arguments, references to earlier steps only, `$step.field` references) and the retry-with-problems loop. Dropped the `done_when` / `assumes` conditions, which serve a stateful migration scenario Aegis does not have. Kept the token-cost formula (input, cached input, output per million tokens). The notebook's main security point is kept as a design rule: **the plan is fixed before any retrieved text is read**, so instructions inside documents cannot add tool calls. |
| `all_agents_tutorials/trace_based_agent_evaluation.ipynb` (`EvalCase`, `AgentTrace`, `TraceScore`, `score_trace`, `percentile`, `evaluate_suite`, `check_quality_gate`) | Deterministic scoring of agent traces against expected tool calls | `app/evaluation/metrics/agent.py`, `app/evaluation/agent_evaluator.py`, `app/evaluation/regression.py` | Kept the frozen-case design, per-check booleans, nearest-rank percentile and the quality gate. Changed the checks to Aegis' needs: tool selection, argument validity, expected evidence documents, invalid tool calls, failures, latency. Argument matching is subset-based (expected keys must match) instead of exact equality. |
| `all_agents_tutorials/memory-agent-tutorial.ipynb` | LangGraph store with namespaces `(app, user_id, kind)` | `app/agents/memory/` | Pattern only: namespacing memory by user. Aegis uses `(tenant_id, user_id)` columns in SQL, enforced in every repository query. LangMem was not used. |
| `all_agents_tutorials/designing_tools_for_agents.ipynb` | Tool design: the session, not the model, says who the user is | `app/agents/tools/` | Pattern only: tools receive the authenticated `Principal` from the runtime, never as a model argument. |
| `all_agents_tutorials/scripts/mcp_server.py` | Minimal FastMCP server with one `@mcp.tool()` | `app/mcp/server.py` | Pattern only. The script targets `mcp.server.fastmcp`, which was removed in `mcp` 2.x; Aegis uses `mcp.server.MCPServer` (2.x API, checked against the SDK v2.3.0 docs) and adds a `TokenVerifier`. |

## 3. Shubhamsaboo/awesome-llm-apps

A collection of small apps, mostly Streamlit front-ends over a single library.

| Source file | What it does | Aegis file | How it was adapted |
|---|---|---|---|
| `rag_tutorials/agentic_typed_rag_pydanticai/rag.py` (`chunk_text`, `_stem`, `_terms`, `_STOP_WORDS`, `HashingEmbeddingBackend`) | Word-window chunker, light stemmer + bigram tokenizer, offline hashing embedder | `app/rag/chunking/chunker.py`, `app/rag/retrieval/text.py`, `app/rag/embeddings/hashing.py` | Chunker kept, extended with page numbers and chunk metadata. Tokenizer reused as the BM25 analyser (the RAG_Techniques version only did `text.split()`). Hashing embedder kept; it is the explicit offline/test embedder and is labelled as such everywhere. |
| `rag_tutorials/agentic_typed_rag_pydanticai/agent.py` (`Citation`, `Answer`, `REFUSAL_TEXT`, `_normalize_quote`, `_valid_citations`, `validate_grounded_answer`, preflight gate in `answer_question`) | Structured answer with citations that must quote the chunk verbatim; refuses when evidence is weak or a citation is invalid | `app/rag/citations/validator.py`, `app/rag/generation/generator.py` | Kept the rules: a citation must name a chunk that was actually retrieved and quote at least 8 normalised characters from it; one bad citation turns the answer into a refusal (because dropping it would leave an unsupported claim); retrieval below a threshold refuses before calling the model. Pydantic AI was not used; the same checks run on Aegis' own models. |
| `rag_tutorials/knowledge_graph_rag_citations/knowledge_graph_rag.py` | Inline `[n]` citation markers checked after generation | `app/rag/citations/validator.py` | Pattern only: inline `[n]` markers mapped to sources. |
| `rag_tutorials/hybrid_search_rag/main.py` | Streamlit app around `raglite` hybrid search + Cohere rerank | `frontend/` | Pattern only: sidebar configuration, upload-then-chat layout. |

## What Aegis implements independently

No suitable individual-developer code was found for these, so they are new:

- Multi-tenant authentication (local HS256 JWT and Microsoft Entra ID via JWKS), RBAC and
  document ACLs enforced inside the retrieval query.
- Prompt-injection detector, untrusted-content wrapping, output exfiltration guard, log redaction.
- Tool registry with allowlist, per-tool permissions, Pydantic argument validation, timeouts and call limits.
- LangGraph workflow wiring, run persistence, tenant-scoped memory.
- ChromaDB and Azure AI Search vector stores with the same interface, BM25 index per tenant.
- FastAPI service, middleware (request IDs, body limit, rate limit, security headers), MCP tool layer.
- Deterministic retrieval metrics (Recall@k, Precision@k, MRR, hit rate, nDCG), citation correctness, regression runner.
- OpenTelemetry tracing, cost and latency tracking, model registry.
- Synthetic evaluation dataset, Streamlit dashboard, Docker, CI and Bicep.

## License considerations

- **RAG_Techniques, GenAI_Agents:** custom license. Non-commercial use, modification and
  distribution are allowed with credit to Nir Diamant, a link to the repository and a note
  of changes. No commercial use without written permission. No implied endorsement.
  Aegis meets this with per-file headers, `THIRD_PARTY_NOTICES.md` and this file.
- **awesome-llm-apps:** Apache-2.0. Requires keeping the license text and stating changes.
  Done in `THIRD_PARTY_NOTICES.md` and in file headers.
- Aegis' own code is released under the MIT license (see `LICENSE`), except the adapted
  parts, which stay under their original terms.
