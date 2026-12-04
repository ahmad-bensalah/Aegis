"""Citation checking.

Adapted from ``_normalize_quote``, ``_valid_citations`` and ``validate_grounded_answer`` in
Shubhamsaboo/awesome-llm-apps, ``rag_tutorials/agentic_typed_rag_pydanticai/agent.py``
(Apache-2.0, see THIRD_PARTY_NOTICES.md). Rules kept from the original:

* a citation must point at a passage that was actually given to the model;
* its quote must be at least 8 characters and appear verbatim (after whitespace/case
  normalisation) in that passage;
* if any citation fails, the answer is not trusted, because dropping the bad citation would
  leave its claim in the text without support.

Changes: citations use ``[n]`` markers (pattern from the ``knowledge_graph_rag_citations``
example in the same repository), and markers used in the text without a citation entry are
also reported.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from app.rag.models import Citation, ScoredChunk

MIN_QUOTE_CHARS = 8
_MARKER = re.compile(r"\[(\d{1,3})\]")


def normalize_quote(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


class DraftCitation(BaseModel):
    marker: int = Field(ge=1)
    quote: str


class CitationCheck(BaseModel):
    valid: list[Citation] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def markers_in(text: str) -> set[int]:
    return {int(m) for m in _MARKER.findall(text)}


def check_citations(answer_text: str, drafts: list[DraftCitation], sources: list[ScoredChunk]) -> CitationCheck:
    check = CitationCheck()
    seen: set[int] = set()
    for d in drafts:
        if not 1 <= d.marker <= len(sources):
            check.problems.append(f"[{d.marker}] does not match any provided source")
            continue
        chunk = sources[d.marker - 1].chunk
        quote = normalize_quote(d.quote)
        if len(quote) < MIN_QUOTE_CHARS:
            check.problems.append(f"[{d.marker}] quote is shorter than {MIN_QUOTE_CHARS} characters")
            continue
        if quote not in normalize_quote(chunk.text):
            check.problems.append(f"[{d.marker}] quote is not verbatim text from source {d.marker}")
            continue
        seen.add(d.marker)
        check.valid.append(
            Citation(
                marker=d.marker,
                chunk_id=chunk.chunk_id,
                document_id=chunk.document_id,
                document_name=chunk.document_name,
                page_number=chunk.page_number,
                quote=d.quote.strip()[:400],
            )
        )
    for m in sorted(markers_in(answer_text) - seen):
        if 1 <= m <= len(sources):
            check.problems.append(f"[{m}] is used in the answer but has no verified quote")
        else:
            check.problems.append(f"[{m}] is used in the answer but no such source exists")
    return check
