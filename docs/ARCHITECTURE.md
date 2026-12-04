# Architecture

## Layers

```mermaid
flowchart TB
    subgraph Interface
        A1[REST API<br/>app/api]
        A2[MCP server<br/>app/mcp]
        A3[Streamlit console<br/>frontend/]
    end
    subgraph Policy
        S1[authentication]
        S2[authorization: RBAC + document ACL]
        S3[input validation, injection screening]
        S4[output guard, audit, rate limit]
    end
    subgraph Services
        R[RAGService / IngestionService]
        G[AgentOrchestrator]
    end
    subgraph Engines
        P[RetrievalPipeline]
        GEN[GroundedGenerator]
        T[ToolRegistry + tools]
        PL[Planner]
    end
    subgraph Providers
        L[LLMProvider]
        E[EmbeddingProvider]
        V[VectorStore]
        K[BM25KeywordIndex]
        DB[(SQLAlchemy repositories)]
    end
    A3 -->|HTTP| A1
    A1 --> S1 --> S2 --> R & G
    A2 --> S1
    R --> P & GEN
    G --> PL & T
    T --> P & GEN
    P --> E & V & K & DB
    GEN --> L
    PL --> L
```

The arrows point one way. Routes never touch providers; providers never see HTTP. Each
layer can be tested without the ones above it (see `tests/unit`).

## Composition

`app/core/container.py` builds every object once from `Settings`. Tests build the same
container with an in-memory vector store, hashing embeddings and a scripted fake model.
There is no global state except two process-wide counters (cost ledger, latency recorder).

## Request walk-through: `POST /api/v1/rag/query`

1. `RequestContextMiddleware` assigns a request id and opens the root trace span.
   `BodySizeLimitMiddleware` and `RateLimitMiddleware` reject oversized or too-frequent calls.
2. `get_principal` verifies the bearer token and builds a `Principal` (user, tenant, roles, groups).
3. `require(Permission.RAG_QUERY)` checks the role.
4. `RAGService.query` cleans the question, screens it for injection (blocks ≥ 0.8), loads
   conversation history for (tenant, user, conversation).
5. `RetrievalPipeline.retrieve`:
   readable document ids → optional query expansion → vector + BM25 search restricted to
   those ids → fusion → filters → rerank → context window → injection redaction.
6. `GroundedGenerator.answer`: evidence gate → model call with wrapped sources → citation
   verification (one repair round) → output guard.
7. The answer, the evidence with all stage scores, and the timings return to the client.

## Data model

| Table | Key columns | Notes |
|---|---|---|
| `documents` | id, tenant_id, owner_id, visibility, allowed_users, allowed_groups, sha256, version | unique (tenant_id, sha256) |
| `chunks` | id = `<document_id>:<index>`, document_id, tenant_id, chunk_index, page_number, text | text kept for BM25, context windows, citations |
| `agent_runs` | id, tenant_id, user_id, status, plan, steps, result, pending_approval, audit_log | full trace of every run |
| `conversation_turns` | tenant_id, user_id, conversation_id, role, content | short-term memory |
| `memories` | tenant_id, user_id, kind, content | long-term memory |
| `audit_log` | tenant_id, user_id, action, resource, outcome, request_id, details | security events |

Vectors live in the vector store, keyed by chunk id. Chroma uses one collection per tenant;
Azure AI Search uses one index with a filterable `tenant_id`.

## Design decisions

| Decision | Alternatives | Reason |
|---|---|---|
| LangGraph for the agent | OpenAI Agents SDK, AutoGen, plain loop | explicit, inspectable state machine; one framework only |
| Plan-then-execute instead of ReAct | ReAct tool loop | the tool list is fixed before untrusted text is read |
| `openai` SDK for every model | LangChain wrappers, provider SDKs | Ollama, OpenAI-compatible servers and Azure OpenAI share one code path |
| No LangChain in the RAG pipeline | LangChain retrievers | the adapted algorithms are short; LangChain added dependencies and hid the tenant filter |
| Authorization by document-id list | post-filtering, per-user indexes | correct by construction; list size is the scaling limit (documented) |
| SQLite by default | PostgreSQL | zero setup for a student laptop; SQLAlchemy keeps the switch to a URL change |
| Extractive mode when no LLM | fail without a model | CI and offline demos work, and the mode is always labelled |
| Streamlit console | React | the backend is the project; the UI only has to exercise it |

## Scaling notes

- The readable-ids list grows with the number of documents a user can see. Past a few
  thousand, switch to ACL fields in the index (group ids on each chunk) and filter on those.
- BM25 is rebuilt per tenant after each upload or delete. Fine for thousands of chunks;
  with Azure AI Search there is no local BM25 at all.
- Agent runs are synchronous HTTP calls. Long tasks would need a queue and polling
  (`GET /runs/{id}` already exists for that).
