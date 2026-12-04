# LLMOps and observability

## What is recorded

| Signal | Where | Notes |
|---|---|---|
| Request id | `X-Request-ID` header, every log line, audit rows | client-supplied ids are accepted if safe (8–64 `[A-Za-z0-9-]`) |
| Trace id | `X-Trace-ID` header, log lines, agent runs (`trace_id`) | OpenTelemetry |
| HTTP access log | `http_request` events | method, path (no query string), status, duration |
| Retrieval timings | `retrieval.timings_ms` in every RAG answer | authorize, embed_query, vector, keyword, fusion, filters, rerank, generation, total |
| Model calls | cost ledger + `llm.chat` spans | provider, model, operation, tokens (incl. cached), latency, estimated cost, ok/error |
| Embedding calls | ledger + `embeddings.create` spans | |
| Tool calls | run record (`steps[].duration_ms`, `attempts`, `status`) + `agent.tool` spans | |
| Agent runs | `agent_runs` table | plan, steps, answer, audit trail, duration |
| Errors | logs (`request_failed`, `unhandled_error`, `tool_crashed`), span status | stack traces in logs only |
| Security events | `audit_log` table | uploads, deletions, denials, blocked injections, approvals |

## Spans

```
HTTP POST                       (middleware)
└── rag.query
    ├── rag.retrieve
    │   └── llm.chat (query_rewrite)         if enabled
    └── llm.chat (generate)
HTTP POST
└── agent.run
    ├── agent.plan → llm.chat (plan)
    ├── agent.step → agent.tool → rag.retrieve …
    └── agent.synthesize → llm.chat (generate)
```

Attributes are sizes, counts, names and timings. Prompt and document text are not attached
unless `AEGIS_OBSERVABILITY__LOG_CONTENT=true`.

Export: `AEGIS_OBSERVABILITY__TRACE_EXPORTER=console` prints spans; `otlp` sends them to an
OTLP/HTTP collector (Jaeger, Grafana Tempo, Azure Monitor via the OpenTelemetry Collector):

```bash
docker run -d -p 16686:16686 -p 4318:4318 jaegertracing/all-in-one
AEGIS_OBSERVABILITY__TRACE_EXPORTER=otlp AEGIS_OBSERVABILITY__OTLP_ENDPOINT=http://localhost:4318/v1/traces uvicorn app.main:app
```

## LangSmith (optional)

Set `LANGSMITH_API_KEY`, `LANGSMITH_TRACING=true` and `LANGSMITH_PROJECT` in `.env`. Each agent
run then appears in LangSmith as one trace: the LangGraph root, the `guard`, `plan`, `act` and
`synthesize` nodes, the routing decisions, and every model call (the OpenAI client is wrapped
with `langsmith.wrappers.wrap_openai`). Tool calls run in worker threads with a copy of the
caller's context, so their model calls nest under the right run.

LangSmith receives prompts, state and document text. Keep it for demo data; Aegis' own logs
stay content-free by default. The test suite forces `LANGSMITH_TRACING=false`.

## Cost

`app/llmops/cost_tracking.py` prices each call as
`(uncached input × input price + cached input × cached price + output × output price) / 1e6`
(formula from the GenAI_Agents plan-then-execute notebook). Prices come from
`app/llmops/model_registry.py`: local models are 0; for paid models, add entries with your
contract's prices in a JSON file and point `AEGIS_MODEL_PRICES` at it:

```json
{ "my-gpt-deployment": {"provider": "azure_openai", "kind": "chat",
  "input_per_million": 0.0, "cached_input_per_million": 0.0, "output_per_million": 0.0} }
```

Calls to a model without a known price are counted under `calls_with_unknown_price`
instead of being reported as free.

## Latency

`LatencyRecorder` keeps the last 2000 samples per stage and reports count, mean, p50 and
p95 (nearest rank). Stages include `http.request`, `rag.query`, `retrieval.*`, `llm.<operation>`,
`embeddings.*`, `tool.<name>`, `agent.run`.

`GET /api/v1/llmops/summary` (admins) returns the ledger summary, the latency table and the
model configuration. The Operations page of the console shows the same data.

## Model and version metadata

Every RAG answer carries `model` and `generation_mode`; every retrieval trace carries the
vector store, embedding model and reranker; every document stores the embedding model it
was indexed with, so a model change can be detected and documents re-indexed. Evaluation
results record the model, embeddings, store and judge model of the run.

## Limits

Counters are per process and reset on restart. For a multi-replica deployment, export
traces with OTLP and derive cost and latency dashboards from the collector instead.
