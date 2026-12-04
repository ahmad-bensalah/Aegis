"""RAG research agent: turns the collected evidence and tool outputs into the final answer.

It never answers from memory. Either:

* the plan needed no documents (greeting): a fixed help message, no citations;
* the only work was metadata or an approved action: the answer is formatted from tool output
  (``generation_mode="tool"``);
* a tool already produced a grounded, cited answer (compare / summarize): the last one;
* otherwise: all evidence is merged (best score per chunk) and passed to the grounded
  generator, with the same evidence gate and citation checks as the RAG endpoint.
"""

from __future__ import annotations

from typing import Any

from app.agents.state import ResearchPlan, ToolCallRecord
from app.rag.generation.generator import GroundedGenerator, refusal
from app.rag.models import RAGAnswer, ScoredChunk

HELP_TEXT = (
    "I answer questions using the documents you have access to, with citations. "
    "Ask about a policy, compare two documents, or ask for a summary."
)


def merge_evidence(evidence: list[ScoredChunk], limit: int = 8) -> list[ScoredChunk]:
    best: dict[str, ScoredChunk] = {}
    for e in evidence:
        cur = best.get(e.chunk.chunk_id)
        if cur is None or e.score > cur.score:
            best[e.chunk.chunk_id] = e
    return sorted(best.values(), key=lambda e: e.score, reverse=True)[:limit]


def _format_tool_outputs(records: list[ToolCallRecord], outputs: dict[str, dict[str, Any]]) -> str:
    lines = []
    for r in records:
        if r.status != "ok":
            continue
        data = outputs.get(r.step_id, {})
        if r.tool == "get_document_metadata":
            lines.append(
                f"- {data.get('name')}: {data.get('page_count') or 'n/a'} pages, {data.get('chunk_count')} chunks, "
                f"uploaded {str(data.get('uploaded_at', ''))[:10]} by {data.get('uploaded_by')}, "
                f"visibility {data.get('visibility')}, version {data.get('version')}"
                + (" (flagged: contains instruction-like text)" if data.get("flagged_for_injection") else "")
            )
        elif r.tool == "request_document_deletion":
            lines.append(f"- Deleted {data.get('document_name')} after approval.")
    return "\n".join(lines)


class RAGAgent:
    def __init__(self, generator: GroundedGenerator):
        self.generator = generator

    def compose(
        self,
        task: str,
        plan: ResearchPlan | None,
        records: list[ToolCallRecord],
        outputs: dict[str, dict[str, Any]],
        answers: list[RAGAnswer],
        evidence: list[ScoredChunk],
        history: list[tuple[str, str]] | None = None,
    ) -> RAGAnswer:
        if plan is not None and not plan.steps and not plan.needs_retrieval:
            return RAGAnswer(answer=HELP_TEXT, answered=True, generation_mode="tool")

        if plan is not None and not plan.needs_retrieval:
            text = _format_tool_outputs(records, outputs)
            if text:
                return RAGAnswer(answer=text, answered=True, generation_mode="tool", confidence=1.0)

        # compare_documents / summarize_sources already produced a cited answer for the task:
        # use the last successful one instead of generating a second time.
        answered = [a for a in answers if a.answered]
        if answered:
            return answered[-1]

        merged = merge_evidence(evidence)
        if not merged:
            failed = [r for r in records if r.status not in {"ok", "skipped"}]
            reason = (
                "all_tool_calls_failed"
                if failed and len(failed) == len(records)
                else "no_accessible_evidence"
            )
            return refusal(reason, [], self.generator.mode, None)
        return self.generator.answer(task, merged, history=history)
