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

from pydantic import AliasChoices, BaseModel, Field

from app.rag.models import Citation, ScoredChunk

MIN_QUOTE_CHARS = 8
_MARKER = re.compile(r"\[(\d{1,3})\]")


def normalize_quote(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


class DraftCitation(BaseModel):
    # The number of the source the quote comes from ("marker" accepted for older prompts).
    source: int = Field(ge=1, validation_alias=AliasChoices("source", "marker"))
    quote: str

    @property
    def marker(self) -> int:
        return self.source


class CitationCheck(BaseModel):
    valid: list[Citation] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def markers_in(text: str) -> set[int]:
    return {int(m) for m in _MARKER.findall(text)}


def _locate(quote: str, sources: list[ScoredChunk], preferred: int) -> int | None:
    """Return the 1-based source whose text contains the normalised quote, preferring ``preferred``."""
    texts = [normalize_quote(s.chunk.text) for s in sources]
    if 1 <= preferred <= len(texts) and quote in texts[preferred - 1]:
        return preferred
    for i, text in enumerate(texts, start=1):
        if quote in text:
            return i
    return None


def check_citations(
    answer_text: str, drafts: list[DraftCitation], sources: list[ScoredChunk]
) -> CitationCheck:
    """Verify every quote verbatim against the sources.

    A quote that names the wrong source number but appears verbatim in another source is
    attributed to the source that really contains it (models often number citations 1, 2, 3
    instead of using source numbers). The quote is still checked word for word; nothing is
    accepted that is not in the provided text.
    """
    check = CitationCheck()
    seen: set[int] = set()
    for d in drafts:
        quote = normalize_quote(d.quote)
        if len(quote) < MIN_QUOTE_CHARS:
            check.problems.append(f"[{d.source}] quote is shorter than {MIN_QUOTE_CHARS} characters")
            continue
        idx = _locate(quote, sources, d.source)
        if idx is None:
            check.problems.append(f"[{d.source}] quote is not verbatim text from any source")
            continue
        seen.add(idx)
        chunk = sources[idx - 1].chunk
        if any(c.marker == idx and normalize_quote(c.quote) == quote for c in check.valid):
            continue
        check.valid.append(
            Citation(
                marker=idx,
                chunk_id=chunk.chunk_id,
                document_id=chunk.document_id,
                document_name=chunk.document_name,
                page_number=chunk.page_number,
                quote=d.quote.strip()[:400],
            )
        )
    used = markers_in(answer_text)
    for m in sorted(used - seen):
        if 1 <= m <= len(sources):
            # The text points at a source that has no verified quote.
            if not drafts or m not in {d.source for d in drafts}:
                check.problems.append(f"[{m}] is used in the answer but has no verified quote")
        else:
            check.problems.append(f"[{m}] is used in the answer but no such source exists")
    return check


def with_markers(answer_text: str, check: CitationCheck) -> str:
    """If the model gave verified citations but no [n] markers in the text, add them at the end."""
    if markers_in(answer_text) or not check.valid:
        return answer_text
    return answer_text.rstrip() + " " + "".join(f"[{m}]" for m in sorted({c.marker for c in check.valid}))
