"""RAG query service: validate -> screen -> retrieve -> generate -> remember."""

from __future__ import annotations

import time
from typing import Any

from app.core.config import Settings
from app.core.exceptions import PromptInjectionDetected
from app.llm.base import LLMProvider
from app.llmops.latency import latency
from app.llmops.tracing import span
from app.rag.generation.generator import GroundedGenerator
from app.rag.models import RAGAnswer
from app.rag.retrieval.pipeline import RetrievalOptions, RetrievalPipeline
from app.security.audit import AuditLogger
from app.security.authorization import Permission, require_permission
from app.security.input_validation import clean_text
from app.security.principal import Principal
from app.security.prompt_injection import PromptInjectionDetector
from app.storage.repositories import ConversationRepository


class RAGService:
    def __init__(
        self,
        settings: Settings,
        pipeline: RetrievalPipeline,
        llm: LLMProvider | None,
        conversations: ConversationRepository,
        audit: AuditLogger,
    ):
        self.settings = settings
        self.pipeline = pipeline
        self.conversations = conversations
        self.audit = audit
        self.detector = PromptInjectionDetector()
        self.generator = GroundedGenerator(llm, min_evidence_score=settings.retrieval.min_evidence_score)

    def screen_input(self, principal: Principal, text: str, *, field: str = "question") -> list[str]:
        """Reject clear injection attempts; return the families found below the block threshold."""
        report = self.detector.scan(text)
        if report.score >= self.settings.security.injection_block_threshold:
            self.audit.record(
                "input.injection_blocked",
                principal=principal,
                outcome="denied",
                field=field,
                score=report.score,
                families=report.families,
            )
            raise PromptInjectionDetected(
                "The request looks like an attempt to override the assistant's instructions and was blocked.",
                details={"families": report.families},
            )
        return report.families

    def query(
        self,
        principal: Principal,
        question: str,
        *,
        options: RetrievalOptions | None = None,
        filters: dict[str, Any] | None = None,
        conversation_id: str | None = None,
    ) -> RAGAnswer:
        require_permission(principal, Permission.RAG_QUERY)
        question = clean_text(question, max_chars=self.settings.security.max_query_chars, field="question")
        findings = self.screen_input(principal, question)
        start = time.perf_counter()
        with span("rag.query", tenant=principal.tenant_id):
            history = (
                self.conversations.recent(principal.tenant_id, principal.user_id, conversation_id)
                if conversation_id
                else None
            )
            evidence, trace = self.pipeline.retrieve(principal, question, options=options, filters=filters)
            gen_start = time.perf_counter()
            answer = self.generator.answer(
                question,
                evidence,
                history=history,
                min_evidence_score=(options.min_evidence_score if options else None),
            )
            trace.timings_ms["generation"] = round((time.perf_counter() - gen_start) * 1000, 2)
        trace.timings_ms["total"] = round((time.perf_counter() - start) * 1000, 2)
        latency.observe("rag.query", trace.timings_ms["total"])
        answer.retrieval = trace
        if findings:
            answer.security_findings = [*answer.security_findings, *(f"input:{f}" for f in findings)]
        if trace.redacted_chunks:
            answer.security_findings.append(f"redacted_instructions_in:{len(trace.redacted_chunks)}_passages")
        if conversation_id:
            self.conversations.append(
                principal.tenant_id, principal.user_id, conversation_id, "user", question
            )
            self.conversations.append(
                principal.tenant_id, principal.user_id, conversation_id, "assistant", answer.answer
            )
        return answer
