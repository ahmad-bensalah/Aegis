# Agent workflows

## The graph

```mermaid
flowchart TD
    S([start]) -->|new run| G[guard<br/>screen the task]
    S -->|resume after approval| A
    G -->|injection| E([end: blocked])
    G --> P[plan<br/>LLM or rules, checked by code]
    P --> A[act<br/>run next step through the tool registry]
    A -->|more steps, within limits| A
    A -->|high-risk tool| W([end: awaiting approval])
    A -->|run timeout| F([end: failed])
    A --> Y[synthesize<br/>grounded answer from evidence]
    Y --> D([end: completed])
```

Built with LangGraph in `app/agents/workflows/graph.py`. Nodes are methods of
`AgentOrchestrator`. The graph has no checkpointer: the orchestrator saves the run in the
database after every invocation, which is what lets an approval arrive hours later.

## Roles

| Component | File | Job |
|---|---|---|
| Orchestrator | `agents/orchestrator.py` | runs the graph, enforces limits, persists runs, applies approvals |
| Planner | `agents/planner.py` | turns the task into a `ResearchPlan` of tool calls; checks it |
| Research agent | `agents/researcher.py` | executes one step: resolves references, calls the registry, retries, records |
| RAG agent | `agents/rag_agent.py` | builds the final answer from the evidence (or tool output) |
| Tools | `agents/tools/` | typed, permission-checked operations on documents |
| Approval | `agents/approval.py` | pause, decide, audit (adapted from GenAI_Agents) |
| Memory | `agents/memory/store.py` | conversation turns and run summaries per (tenant, user) |

## Plans

```json
{
  "needs_retrieval": true,
  "steps": [
    {"id": "s1", "goal": "Find the passages", "tool": "search_documents", "args": {"query": "incident runbook", "top_k": 6}},
    {"id": "s2", "goal": "Summarize them", "tool": "summarize_sources", "args": {"chunk_ids": "$s1.chunk_ids"}, "depends_on": ["s1"]}
  ],
  "missing_information": [],
  "rationale": "summary request"
}
```

`check_plan` rejects: an empty plan, more than 8 steps, tools that are not allowlisted or
not permitted for the caller, arguments that fail the tool's schema, references to later
or missing steps, and references to output fields that are not marked referenceable. The
LLM planner gets the list of problems and up to three attempts; after that the rule
planner takes over and the trace says so (`plan_note`).

The **rule planner** handles the no-LLM case: greetings (no tools), deletion requests,
metadata questions, comparisons (with or without named documents), summaries, and
otherwise one search per sub-question. Documents are recognised by name or title among
those the caller can read.

## Tools

| Tool | Input | Permission | Risk |
|---|---|---|---|
| `search_documents` | query, top_k ≤ 10, document_ids? | rag:query | low |
| `retrieve_document` | document_id, max_chunks ≤ 40 | documents:read | low |
| `summarize_sources` | chunk_ids (1–10), focus? | rag:query | low |
| `compare_documents` | document_ids (2–4), aspect | rag:query | low |
| `get_document_metadata` | document_id or document_name | documents:read | low |
| `request_document_deletion` | document_id, reason | documents:write | **high** |

All inputs use `extra="forbid"`; ids are validated with regular expressions; outputs are
validated again after the handler returns. No tool takes a user or tenant argument: the
handler gets the authenticated principal from the runtime.

## Limits

| Limit | Setting | Default | What happens |
|---|---|---|---|
| Plan length | `agents.max_steps` | 8 | extra steps dropped, `plan_truncated` in the audit trail |
| Tool calls per run | `agents.max_tool_calls` | 10 | remaining steps `skipped` |
| Tool time | `agents.tool_timeout_seconds` | 60 s | step `timeout` |
| Retries | `agents.tool_retries` | 1 | only for timeouts and provider errors |
| Run time | `agents.run_timeout_seconds` | 180 s | run `failed` |
| Graph steps | recursion limit `2 × max_steps + 10` | | run `failed` |

## Human approval

```mermaid
sequenceDiagram
    participant C as Contributor
    participant API
    participant O as Orchestrator
    participant A as Admin
    C->>API: POST /agents/run "delete old_notes"
    API->>O: start
    O->>O: plan → request_document_deletion (high risk)
    O-->>API: status=awaiting_approval, pending_approval{tool, args, target}
    A->>API: POST /agents/runs/{id}/approval {"decision":"approve"}
    API->>O: decide (admin, same tenant, not the requester)
    O->>O: run the tool as the admin, continue the plan, synthesize
    O-->>API: status=completed
```

Decisions are `approve`, `reject` or `modify` (new arguments, validated again). Every step
lands in the run's audit trail and in the audit table. The LLM can only *ask* for a
high-risk tool; the registry refuses to execute it without `approved=True`, which only the
orchestrator's `decide` path sets.

## Memory

- **Conversation**: pass `conversation_id`; the last turns are given to the generator as
  context. Stored per (tenant, user, conversation).
- **Long-term**: after a completed, answered run, a one-line summary is stored for that
  user. The planner sees summaries that share words with the new task, wrapped as untrusted
  text (they were built from documents and could carry injected text).

## Failure handling

A tool error never crashes the run: the step is recorded with its status (`error`,
`timeout`, `invalid`, `denied`, `skipped`) and the run continues. If generation fails at
the end, the run completes with a refusal and keeps the full tool trace. A crash inside the
graph marks the run `failed` but keeps the state reached so far.

## Alternatives considered

A ReAct loop (model picks the next tool after reading each result) is more flexible but
lets retrieved text influence which tool is called next. Multi-agent "crews" (AutoGen,
CrewAI) add conversation between agents that is hard to bound and test. Plan-then-execute
with a code-checked plan keeps the tool sequence inspectable before it runs.
