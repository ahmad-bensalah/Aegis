"""Grounded answer generation.

Flow (the gate and the "one bad citation means refuse" rule follow ``answer_question`` and
``validate_grounded_answer`` in awesome-llm-apps' typed RAG example, Apache-2.0):

1. **Evidence gate.** No passages, or best score below ``min_evidence_score``: refuse
   without calling the model.
2. **Generate.** The model returns JSON: answer text with [n] markers, citations with
   verbatim quotes, a confidence value.
3. **Verify citations.** Any invalid citation: ask the model once to fix them, listing the
   problems. Still invalid: refuse.
4. **Guard the output.** Strip links/images and leaked instructions (OutputGuard).

Without an LLM (``llm.provider=none``) the generator is extractive: it returns the best
matching sentences from the passages, each with its citation. That output is labelled
``generation_mode="extractive"``.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from app.llm.base import ChatMessage, LLMProvider, structured_call
from app.llmops.cost_tracking import Usage
from app.rag.citations.validator import DraftCitation, check_citations, with_markers
from app.rag.generation.prompts import LEAK_MARKERS, REFUSAL_TEXT, SYSTEM_PROMPT, user_prompt
from app.rag.models import Citation, RAGAnswer, ScoredChunk
from app.rag.retrieval.text import tokenize
from app.security.data_protection import OutputGuard


class GeneratedAnswer(BaseModel):
    answer: str = Field(max_length=6000)
    answered: bool
    citations: list[DraftCitation] = Field(default_factory=list, max_length=30)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def refusal(reason: str, evidence: list[ScoredChunk], mode: str, model: str | None) -> RAGAnswer:
    return RAGAnswer(
        answer=REFUSAL_TEXT,
        answered=False,
        evidence=evidence,
        confidence=0.0,
        generation_mode=mode,  # type: ignore[arg-type]
        model=model,
        refusal_reason=reason,
    )


class GroundedGenerator:
    def __init__(self, llm: LLMProvider | None, *, min_evidence_score: float, max_sources: int = 8):
        self.llm = llm
        self.min_evidence_score = min_evidence_score
        self.max_sources = max_sources
        self.guard = OutputGuard(system_prompt_markers=LEAK_MARKERS)

    @property
    def mode(self) -> str:
        return "llm" if self.llm is not None else "extractive"

    def answer(
        self,
        question: str,
        evidence: list[ScoredChunk],
        *,
        history: list[tuple[str, str]] | None = None,
        min_evidence_score: float | None = None,
    ) -> RAGAnswer:
        threshold = self.min_evidence_score if min_evidence_score is None else min_evidence_score
        model = self.llm.model if self.llm else None
        sources = evidence[: self.max_sources]
        if not sources:
            return refusal("no_accessible_evidence", evidence, self.mode, model)
        if sources[0].score < threshold:
            return refusal("evidence_below_threshold", evidence, self.mode, model)
        if self.llm is None:
            return self._extractive(question, sources, evidence)
        return self._generate(question, sources, evidence, history)

    # --------------------------------------------------------------------------------
    def _generate(
        self,
        question: str,
        sources: list[ScoredChunk],
        evidence: list[ScoredChunk],
        history: list[tuple[str, str]] | None,
    ) -> RAGAnswer:
        assert self.llm is not None
        messages = [
            ChatMessage(role="system", content=SYSTEM_PROMPT),
            ChatMessage(role="user", content=user_prompt(question, sources, history)),
        ]
        draft, resp = structured_call(self.llm, messages, GeneratedAnswer, operation="generate")
        usage = Usage() + resp.usage
        if not draft.answered:
            return refusal("model_reported_insufficient_evidence", evidence, "llm", self.llm.model)
        check = check_citations(draft.answer, draft.citations, sources)
        if not check.ok:
            messages += [
                ChatMessage(role="assistant", content=draft.model_dump_json()),
                ChatMessage(
                    role="user",
                    content="Some citations failed verification:\n- "
                    + "\n- ".join(check.problems)
                    + "\nFix them: every quote must be copied exactly from its source. "
                    "Remove any claim you cannot support. Reply with the corrected JSON only.",
                ),
            ]
            draft, resp = structured_call(self.llm, messages, GeneratedAnswer, operation="generate_repair")
            usage = usage + resp.usage
            if not draft.answered:
                return refusal("model_reported_insufficient_evidence", evidence, "llm", self.llm.model)
            check = check_citations(draft.answer, draft.citations, sources)
        if not check.ok or not check.valid:
            result = refusal("citations_failed_verification", evidence, "llm", self.llm.model)
            result.security_findings = check.problems[:10]
            return result

        guarded = self.guard.check(with_markers(draft.answer, check))
        return RAGAnswer(
            answer=guarded.text,
            answered=True,
            citations=check.valid,
            evidence=evidence,
            confidence=draft.confidence,
            generation_mode="llm",
            model=self.llm.model,
            security_findings=[f"{f.kind}:{f.detail}" for f in guarded.findings],
            usage=usage.model_dump(),
        )

    # --------------------------------------------------------------------------------
    def _extractive(self, question: str, sources: list[ScoredChunk], evidence: list[ScoredChunk]) -> RAGAnswer:
        q_terms = set(tokenize(question))
        candidates: list[tuple[float, int, str]] = []
        for i, s in enumerate(sources, start=1):
            for sentence in _SENTENCE.split(s.chunk.text):
                sentence = sentence.strip()
                if len(sentence) < 20 or "[removed: instruction-like text]" in sentence:
                    continue
                terms = set(tokenize(sentence))
                if not terms:
                    continue
                overlap = len(q_terms & terms) / (len(q_terms) or 1)
                if overlap > 0:
                    candidates.append((overlap * (0.5 + 0.5 * s.score), i, sentence))
        if not candidates:
            return refusal("no_matching_sentences", evidence, "extractive", None)
        candidates.sort(key=lambda c: c[0], reverse=True)
        picked = candidates[:3]
        lines, citations = [], []
        for _, marker, sentence in picked:
            chunk = sources[marker - 1].chunk
            lines.append(f"{sentence} [{marker}]")
            citations.append(
                Citation(
                    marker=marker,
                    chunk_id=chunk.chunk_id,
                    document_id=chunk.document_id,
                    document_name=chunk.document_name,
                    page_number=chunk.page_number,
                    quote=sentence[:400],
                )
            )
        text = "Relevant passages (extractive mode, no language model configured):\n" + "\n".join(
            f"- {line}" for line in lines
        )
        guarded = self.guard.check(text)
        return RAGAnswer(
            answer=guarded.text,
            answered=True,
            citations=citations,
            evidence=evidence,
            confidence=round(min(1.0, picked[0][0]), 3),
            generation_mode="extractive",
            security_findings=[f"{f.kind}:{f.detail}" for f in guarded.findings],
        )
