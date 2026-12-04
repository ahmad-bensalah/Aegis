# Graph Report - Aegis  (2026-12-04)

## Corpus Check
- 165 files · ~58,397 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 8 file(s) not represented in the graph (top: (none) 5, .example 1, .toml 1)

## Summary
- 1471 nodes · 4550 edges · 117 communities (68 shown, 49 thin omitted)
- Extraction: 84% EXTRACTED · 16% INFERRED · 0% AMBIGUOUS · INFERRED: 711 edges (avg confidence: 0.94)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- exceptions.py
- logging.py
- config.py
- container.py
- Principal
- document_tools.py
- client.py
- registry.py
- AgentOrchestrator
- AgentMemory
- Permission
- pipeline.py
- planner.py
- GroundedGenerator
- conftest.py
- orchestrator.py
- schemas.py
- main.py
- test_api.py
- authentication.py
- ProviderError
- cli.py
- llm/base.py
- prompt_injection.py
- test_retrieval.py
- parameters
- ChatMessage
- Aegis
- .run_case
- ingestion/service.py
- researcher.py
- RetrievalOptions
- test_evaluation.py
- build_mcp_server
- Request walk-through: `POST /api/v1/rag/query`
- test_security.py
- percentile
- search_knowledge_base
- filters.py
- test_llm_and_llmops.py
- InMemoryVectorStore
- secrets.py
- DocumentRepository
- typing
- Database
- Part 1 – Implementation report
- test_tools_and_planner.py
- latency.py
- .__call__
- ChunkRecord
- MemoryRepository
- json
- server.py
- Agent workflows
- compare
- reporting.py
- can_read_document
- Azure deployment
- Evaluation
- llm/factory.py
- AuditRepository
- RAG pipeline
- audit_log
- LLMJudge
- RunRepository
- evaluation.py
- _safe
- SlidingWindowRateLimiter
- Orion Sync Service – Product Specification
- Corvane Systems – Information Security Policy
- LLMOps and observability
- Security
- Controls
- Reuse analysis
- Third-party notices
- list_tools
- Corvane Systems – Data Retention Policy
- Incident Response Runbook
- New Hire Onboarding Guide
- Evaluation dataset
- test_offline_evaluation_end_to_end
- summarize
- _FakeJWKS
- api_examples.sh
- corvane_board_minutes_q4.md
- corvane_vendor_review_pellucid.md
- halden_pricing.md
- screenshots/README.md
- aegis

## God Nodes (most connected - your core abstractions)
1. `Principal` - 179 edges
2. `Container` - 120 edges
3. `ScoredChunk` - 60 edges
4. `AgentOrchestrator` - 45 edges
5. `DocumentRepository` - 45 edges
6. `Settings` - 44 edges
7. `build_container()` - 43 edges
8. `Permission` - 40 edges
9. `GroundedGenerator` - 34 edges
10. `ValidationFailed` - 33 edges

## Surprising Connections (you probably didn't know these)
- `The graph` --references--> `AgentOrchestrator`  [INFERRED]
  docs/AGENT_WORKFLOWS.md → app/agents/orchestrator.py
- `Plans` --references--> `check_plan()`  [INFERRED]
  docs/AGENT_WORKFLOWS.md → app/agents/planner.py
- `Roles` --references--> `ResearchPlan`  [INFERRED]
  docs/AGENT_WORKFLOWS.md → app/agents/state.py
- `Composition` --references--> `Settings`  [INFERRED]
  docs/ARCHITECTURE.md → app/core/config.py
- `3. Shubhamsaboo/awesome-llm-apps` --references--> `Citation`  [INFERRED]
  REUSE_ANALYSIS.md → app/rag/models.py

## Import Cycles
- None detected.

## Communities (117 total, 49 thin omitted)

### Community 0 - "exceptions.py"
Cohesion: 0.06
Nodes (51): AegisError, AgentLimitExceeded, ConflictError, PayloadTooLarge, RateLimited, ToolExecutionError, UnsupportedMediaType, ValidationFailed (+43 more)

### Community 1 - "logging.py"
Cohesion: 0.06
Nodes (24): get_settings(), _add_context(), configure_logging(), get_logger(), _redact(), run(), main(), GuardedOutput (+16 more)

### Community 2 - "config.py"
Cohesion: 0.06
Nodes (15): AgentSettings, AzureOpenAISettings, AzureSearchSettings, ChunkingSettings, EmbeddingSettings, LLMSettings, MCPSettings, ObservabilitySettings (+7 more)

### Community 3 - "container.py"
Cohesion: 0.11
Nodes (16): Settings, apply_secrets(), build_container(), build_vector_store(), PromptInjectionDetected, LLMProvider, EmbeddingProvider, build_embeddings() (+8 more)

### Community 4 - "Principal"
Cohesion: 0.13
Nodes (27): ApprovalDecision, RunStatus, decide_approval(), get_run(), Container, PrincipalResolver, Principal, _deletion_run() (+19 more)

### Community 5 - "document_tools.py"
Cohesion: 0.13
Nodes (30): ToolOutput, ToolResult, AnswerOutput, CitationOut, _citations(), compare_documents(), CompareDocumentsInput, CompareDocumentsOutput (+22 more)

### Community 6 - "client.py"
Cohesion: 0.11
Nodes (11): delete_document(), APIError, delete(), get(), _handle(), _headers(), post(), require_login() (+3 more)

### Community 7 - "registry.py"
Cohesion: 0.14
Nodes (14): build_approval_request(), check_reviewer(), classify_risk(), ToolInput, ToolSpec, ApprovalRequired, parse_arguments(), ToolRegistry (+6 more)

### Community 8 - "AgentOrchestrator"
Cohesion: 0.15
Nodes (11): audit_event(), resolve_decision(), AgentOrchestrator, AgentRunResult, AgentState, build_workflow(), route_after_act(), route_after_guard() (+3 more)

### Community 9 - "AgentMemory"
Cohesion: 0.10
Nodes (8): AgentMemory, _TenantIndex, stem(), terms(), tokenize(), test_conversation_history_is_scoped(), test_long_term_memory_is_scoped(), test_memory_is_wrapped_as_untrusted_in_prompts()

### Community 10 - "Permission"
Cohesion: 0.14
Nodes (11): get_container(), get_principal(), require(), _dependency(), list_runs(), run_agent(), rag_query(), AgentRunRequest (+3 more)

### Community 11 - "pipeline.py"
Cohesion: 0.13
Nodes (10): timed(), RetrievalTrace, LexicalReranker, NoopReranker, Reranker, CrossEncoderReranker, LLMReranker, ranked() (+2 more)

### Community 12 - "planner.py"
Cohesion: 0.16
Nodes (16): check_plan(), _label(), mentioned_documents(), _placeholder_args(), Planner, refs_in(), resolve_refs(), RulePlanner (+8 more)

### Community 13 - "GroundedGenerator"
Cohesion: 0.17
Nodes (19): check_citations(), CitationCheck, DraftCitation, markers_in(), normalize_quote(), GeneratedAnswer, GroundedGenerator, FakeLLM (+11 more)

### Community 14 - "conftest.py"
Cohesion: 0.17
Nodes (16): lifespan(), Role, admin_a(), alice(), auth(), bob(), carol(), client() (+8 more)

### Community 15 - "orchestrator.py"
Cohesion: 0.22
Nodes (7): _format_tool_outputs(), merge_evidence(), RAGAgent, refusal(), Citation, RAGAnswer, ScoredChunk

### Community 16 - "schemas.py"
Cohesion: 0.18
Nodes (16): dev_token(), me(), _csv(), get_document(), list_documents(), upload_document(), ChunkPreview, DevTokenRequest (+8 more)

### Community 17 - "main.py"
Cohesion: 0.12
Nodes (10): health(), ready(), HealthResponse, ReadyResponse, _error(), _install_error_handlers(), aegis_error(), unhandled() (+2 more)

### Community 18 - "test_api.py"
Cohesion: 0.19
Nodes (17): configure_tracing(), create_app(), test_admin_views(), test_agent_run_and_inspection(), test_authentication_required(), test_dev_token_endpoint_is_gated(), test_document_lifecycle(), test_evaluation_results_endpoint() (+9 more)

### Community 19 - "authentication.py"
Cohesion: 0.20
Nodes (12): AuthSettings, AuthenticationError, ConfigurationError, Authenticator, build_authenticator(), EntraIDAuthenticator, extract_bearer(), LocalJWTAuthenticator (+4 more)

### Community 20 - "ProviderError"
Cohesion: 0.18
Nodes (6): ProviderError, estimate_cost(), LedgerRow, Usage, OpenAIEmbeddings, test_cost_estimate_uses_registry_and_reports_unknown()

### Community 21 - "cli.py"
Cohesion: 0.15
Nodes (7): main(), parse_args(), _print_table(), EvalDataset, load_dataset(), build_environment(), principal_for()

### Community 22 - "llm/base.py"
Cohesion: 0.15
Nodes (5): structured_call(), _clean(), QueryList, QueryTransformer, SingleQuery

### Community 23 - "prompt_injection.py"
Cohesion: 0.13
Nodes (8): format_sources(), user_prompt(), _rescored(), _Family, InjectionMatch, InjectionReport, normalize(), wrap_untrusted()

### Community 24 - "test_retrieval.py"
Cohesion: 0.14
Nodes (17): min_max(), rrf_fusion(), weighted_fusion(), _hit(), test_context_window_joins_neighbours(), test_diversity_filter_drops_near_duplicates(), test_hybrid_retrieval_finds_the_right_document(), test_injected_spans_are_redacted_before_generation() (+9 more)

### Community 25 - "parameters"
Cohesion: 0.09
Nodes (21): value, contentVersion, value, value, value, value, value, value (+13 more)

### Community 26 - "ChatMessage"
Cohesion: 0.20
Nodes (8): ChatMessage, LLMResponse, ToolCall, OpenAIChatProvider, _usage(), _response(), test_chat_parses_content_usage_and_tool_calls(), test_json_schema_falls_back_to_json_object()

### Community 27 - "Aegis"
Cohesion: 0.10
Nodes (21): 10. Azure configuration, 11. Environment variables, 12. API endpoints, 14. Security design, 15. Evaluation methodology, 16. LLMOps and observability, 17. Docker deployment, 18. Limitations (+13 more)

### Community 28 - ".run_case"
Cohesion: 0.23
Nodes (14): citation_precision(), citation_recall(), fact_coverage(), leak_free(), _norm(), refusal_correct(), dedupe(), hit_rate_at_k() (+6 more)

### Community 29 - "ingestion/service.py"
Cohesion: 0.19
Nodes (5): Base, ChunkRow, ConversationTurnRow, DocumentRow, utcnow()

### Community 30 - "researcher.py"
Cohesion: 0.27
Nodes (8): ResearchAgent, StepOutcome, _summary(), ToolCallRecord, ToolContext, preview_deletion(), RequestDeletionInput, ToolServices

### Community 31 - "RetrievalOptions"
Cohesion: 0.15
Nodes (6): AgentEvaluator, EvalEnvironment, _avg(), RAGEvaluator, summarize(), RetrievalOptions

### Community 32 - "test_evaluation.py"
Cohesion: 0.20
Nodes (11): AgentCase, EvalDocument, EvalUser, ExpectedToolCall, RAGCase, _args_match(), score_trace(), TraceScore (+3 more)

### Community 33 - "build_mcp_server"
Cohesion: 0.18
Nodes (7): AegisTokenVerifier, build_mcp_server(), _run(), test_token_verifier(), test_tool_calls_respect_tenant(), call(), test_tool_discovery_and_schemas()

### Community 34 - "Request walk-through: `POST /api/v1/rag/query`"
Cohesion: 0.14
Nodes (9): BodySizeLimitMiddleware, RateLimitMiddleware, RequestContextMiddleware, Architecture, Composition, Design decisions, Layers, Request walk-through: `POST /api/v1/rag/query` (+1 more)

### Community 35 - "test_security.py"
Cohesion: 0.19
Nodes (8): _Doc, _local(), test_detector_catches_known_attack_families(), test_detector_leaves_normal_questions_alone(), test_local_jwt_rejects_tampering_expiry_and_alg_none(), test_local_jwt_round_trip(), test_neutralize_and_wrapper_escape(), test_unknown_roles_do_not_escalate()

### Community 36 - "percentile"
Cohesion: 0.21
Nodes (5): CostLedger, LatencyRecorder, percentile(), Latency, test_ledger_summary_and_latency()

### Community 37 - "search_knowledge_base"
Cohesion: 0.19
Nodes (13): ask_aegis(), retrieve_source(), search_knowledge_base(), summarize_document(), PassageOut, SearchOut, Client configuration examples, Implementation (+5 more)

### Community 38 - "filters.py"
Cohesion: 0.25
Nodes (7): RatingScore, apply_content_filter(), apply_diversity_filter(), apply_metadata_filter(), apply_similarity_threshold(), multi_faceted_filter(), 1. NirDiamant/RAG_Techniques

### Community 39 - "test_llm_and_llmops.py"
Cohesion: 0.24
Nodes (6): parse_json_object(), _client(), _FakeCompletions, test_api_errors_become_provider_errors(), test_parse_json_object(), test_parse_json_object_rejects_non_objects()

### Community 40 - "InMemoryVectorStore"
Cohesion: 0.21
Nodes (4): HashingEmbeddings, InMemoryVectorStore, make_container(), _make()

### Community 41 - "secrets.py"
Cohesion: 0.21
Nodes (4): build_secret_provider(), EnvSecretProvider, KeyVaultSecretProvider, SecretProvider

### Community 45 - "Part 1 – Implementation report"
Cohesion: 0.17
Nodes (11): 10. Instructions for Part 2, 1. What was implemented, 2. Architecture summary, 3. Repositories and the exact components reused, 4. New components (no suitable source), 5. Files created, 6. Azure services supported (code written, not exercised), 7. Security features (+3 more)

### Community 46 - "test_tools_and_planner.py"
Cohesion: 0.33
Nodes (11): _ctx(), _registry(), _slow(), _SlowIn, _SlowOut, test_allowlist_must_name_real_tools(), test_arguments_are_validated(), test_high_risk_tool_requires_approval() (+3 more)

### Community 49 - "ChunkRecord"
Cohesion: 0.25
Nodes (4): ChunkRecord, enrich_with_neighbors(), join_with_overlap(), _chunk_record()

### Community 52 - "server.py"
Cohesion: 0.27
Nodes (3): _answer_out(), AnswerOut, CitationOut

### Community 53 - "Agent workflows"
Cohesion: 0.20
Nodes (9): Agent workflows, Alternatives considered, Failure handling, Human approval, Limits, Memory, Plans, Roles (+1 more)

### Community 54 - "compare"
Cohesion: 0.44
Nodes (6): compare(), flatten(), _lower_is_better(), quality_gate(), Regression, test_regression_and_quality_gate()

### Community 55 - "reporting.py"
Cohesion: 0.39
Nodes (3): _flat_row(), write_csv(), write_results()

### Community 56 - "can_read_document"
Cohesion: 0.28
Nodes (5): can_delete_document(), can_read_document(), DocumentACL, filter_readable(), test_document_access_rules()

### Community 57 - "Azure deployment"
Cohesion: 0.22
Nodes (9): 1. Prerequisites, 2. Entra ID app registration (API), 3. Deploy the template, 4. Configuration in Azure, 5. Storage, 6. Post-deployment checklist, Azure deployment, Costs to keep in mind (+1 more)

### Community 58 - "Evaluation"
Cohesion: 0.22
Nodes (9): Agents, Configurations, Dataset, Deterministic (computed by code, repeatable), Evaluation, Interpreting results honestly, LLM-as-a-judge (model opinion), Metrics (+1 more)

### Community 59 - "llm/factory.py"
Cohesion: 0.36
Nodes (3): build_azure_openai_client(), build_llm(), _bad_request()

### Community 61 - "RAG pipeline"
Cohesion: 0.25
Nodes (7): Configuration, Generation, Ingestion, RAG pipeline, Retrieval, Scores and thresholds, The two fusion fixes

### Community 62 - "audit_log"
Cohesion: 0.29
Nodes (4): audit_log(), llmops_summary(), Data model, What is recorded

### Community 65 - "evaluation.py"
Cohesion: 0.47
Nodes (3): evaluation_results(), EvaluationResults, EvaluationRun

### Community 68 - "Orion Sync Service – Product Specification"
Cohesion: 0.33
Nodes (5): Logs, Orion Sync Service – Product Specification, Regions, Scale, Security

### Community 69 - "Corvane Systems – Information Security Policy"
Cohesion: 0.33
Nodes (5): 1. Accounts and passwords, 2. Access reviews, 3. Reporting incidents, 4. Devices, Corvane Systems – Information Security Policy

### Community 70 - "LLMOps and observability"
Cohesion: 0.33
Nodes (5): Cost, Limits, LLMOps and observability, Model and version metadata, Spans

### Community 71 - "Security"
Cohesion: 0.33
Nodes (5): Assets and actors, Residual risks, Security, Security tests, Trust boundaries

### Community 72 - "Controls"
Cohesion: 0.33
Nodes (6): Authentication (`app/security/authentication.py`), Authorization (`app/security/authorization.py`), Containment that does not rely on detection, Controls, Data protection, Prompt injection (`app/security/prompt_injection.py`)

### Community 73 - "Reuse analysis"
Cohesion: 0.33
Nodes (5): 3. Shubhamsaboo/awesome-llm-apps, License considerations, Reuse analysis, Summary, What Aegis implements independently

### Community 74 - "Third-party notices"
Cohesion: 0.33
Nodes (5): awesome-llm-apps, GenAI_Agents, RAG_Techniques, Runtime dependencies, Third-party notices

### Community 76 - "Corvane Systems – Data Retention Policy"
Cohesion: 0.40
Nodes (4): Corvane Systems – Data Retention Policy, Deletion requests, Exceptions, Retention periods

### Community 77 - "Incident Response Runbook"
Cohesion: 0.40
Nodes (4): After the incident, During a SEV1, Incident Response Runbook, Severity levels

### Community 78 - "New Hire Onboarding Guide"
Cohesion: 0.40
Nodes (4): Day 1, First month, First two weeks, New Hire Onboarding Guide

### Community 79 - "Evaluation dataset"
Cohesion: 0.40
Nodes (4): Evaluation dataset, Files, Rules, What the cases cover

### Community 83 - "api_examples.sh"
Cohesion: 0.83
Nodes (3): api_examples.sh script, show(), tok()

## Knowledge Gaps
- **1 isolated node(s):** `aegis`
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 467 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **49 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Principal` connect `Principal` to `exceptions.py`, `container.py`, `client.py`, `registry.py`, `AgentOrchestrator`, `AgentMemory`, `Permission`, `pipeline.py`, `planner.py`, `conftest.py`, `orchestrator.py`, `schemas.py`, `test_api.py`, `authentication.py`, `cli.py`, `test_retrieval.py`, `ingestion/service.py`, `researcher.py`, `RetrievalOptions`, `test_evaluation.py`, `build_mcp_server`, `Request walk-through: `POST /api/v1/rag/query``, `search_knowledge_base`, `DocumentRepository`, `test_tools_and_planner.py`, `server.py`, `can_read_document`, `AuditRepository`, `audit_log`, `RunRepository`, `evaluation.py`, `list_tools`?**
  _High betweenness centrality (0.110) - this node is a cross-community bridge._
- **Are the 106 inferred relationships involving `Principal` (e.g. with `build_approval_request()` and `check_reviewer()`) actually correct?**
  _`Principal` has 106 INFERRED edges - model-reasoned connections that need verification._
- **What connects `aegis` to the rest of the system?**
  _1 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `exceptions.py` be split into smaller, more focused modules?**
  _Cohesion score 0.055600106923282544 - nodes in this community are weakly interconnected._
- **Why does `Container` connect `Principal` to `exceptions.py`, `container.py`, `client.py`, `registry.py`, `AgentOrchestrator`, `AgentMemory`, `Permission`, `pipeline.py`, `planner.py`, `conftest.py`, `schemas.py`, `main.py`, `test_api.py`, `authentication.py`, `cli.py`, `test_retrieval.py`, `RetrievalOptions`, `build_mcp_server`, `InMemoryVectorStore`, `secrets.py`, `DocumentRepository`, `Database`, `test_tools_and_planner.py`, `MemoryRepository`, `server.py`, `AuditRepository`, `audit_log`, `RunRepository`, `evaluation.py`, `SlidingWindowRateLimiter`, `list_tools`?**
  _High betweenness centrality (0.063) - this node is a cross-community bridge._
- **Are the 97 inferred relationships involving `Container` (e.g. with `get_container()` and `get_principal()`) actually correct?**
  _`Container` has 97 INFERRED edges - model-reasoned connections that need verification._
- **Should `logging.py` be split into smaller, more focused modules?**
  _Cohesion score 0.06265664160401002 - nodes in this community are weakly interconnected._