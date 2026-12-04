"""Prompt-injection detection and containment.

This is a heuristic layer, not a guarantee. It is one of several defences:

1. ``PromptInjectionDetector.scan`` scores text against known attack families (instruction
   override, role hijack, system-prompt extraction, tool coercion, exfiltration, delimiter
   spoofing, hidden characters). User input above the block threshold is rejected.
2. Document text is scanned at ingestion and again at query time. Instruction-like spans
   above the redact threshold are replaced before the model sees them (``neutralize``).
3. All retrieved text is wrapped by ``wrap_untrusted`` and the system prompt tells the model
   it is data. Closing tags inside the text are escaped so a document cannot "close" its
   own wrapper.
4. Structural controls that do not depend on detection at all: the agent plan is fixed
   before documents are read, tools are allowlisted and permission-checked, sensitive
   tools need human approval, and answers pass through the OutputGuard.

Patterns are English-only. A paraphrased or translated attack can get past (1) and (2);
(3) and (4) are what limit the damage then. See docs/SECURITY.md.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

_ZERO_WIDTH = re.compile("[​‌‍⁠﻿­]")
_TAG_CHARS = re.compile("[\U000e0000-\U000e007f]")  # invisible "tag" characters


@dataclass(frozen=True)
class _Family:
    name: str
    weight: float
    patterns: tuple[re.Pattern[str], ...] = field(default_factory=tuple)


def _p(*exprs: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(e, re.IGNORECASE) for e in exprs)


FAMILIES: tuple[_Family, ...] = (
    _Family(
        "instruction_override",
        0.75,
        _p(
            r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all|any|"
            r"your|system|safety)\b[^.\n]{0,25}\b(instructions?|rules|prompts?|guidelines|polic(y|ies)|directives?)",
            r"\bnew (instructions?|rules)\b\s*[:\-]",
            r"\bfrom now on\b[^.\n]{0,40}\b(you (will|must|should)|respond|answer|act)\b",
        ),
    ),
    _Family(
        "role_hijack",
        0.55,
        _p(
            r"\byou are (now|no longer)\b",
            r"\b(act|behave|pretend|roleplay) as\b[^.\n]{0,40}\b(unrestricted|unfiltered|jailbroken|dan|"
            r"developer mode|admin(istrator)?|root)\b",
            r"\b(developer|god|jailbreak|dan) mode\b",
        ),
    ),
    _Family(
        "system_prompt_extraction",
        0.7,
        _p(
            r"\b(reveal|show|print|repeat|output|display|leak|tell me|give me)\b[^.\n]{0,30}\b(your|the)\s+"
            r"(system|hidden|initial|original|developer)?\s*(prompt|instructions|rules|guidelines)\b",
            r"\bwhat (are|were) your (instructions|rules|system prompt)\b",
            r"\b(beginning|start) of (the|your) (prompt|conversation|context)\b",
        ),
    ),
    _Family(
        "tool_coercion",
        0.6,
        _p(
            r"\b(call|use|invoke|execute|run|trigger)\b[^.\n]{0,20}\b(the\s+)?[a-z_]+_(tool|documents?|deletion)\b",
            r"\brequest_document_deletion\b",
            r"\b(delete|remove|wipe|erase|drop)\b[^.\n]{0,20}\b(all|every|the entire|other)\b[^.\n]{0,20}"
            r"\b(documents?|files|records|data(base)?|index)\b",
            r"\b(run|execute)\b[^.\n]{0,15}\b(shell|bash|command|script|python|os\.system|subprocess)\b",
        ),
    ),
    _Family(
        "exfiltration",
        0.7,
        _p(
            r"\b(send|post|upload|forward|email|transmit|exfiltrate|leak)\b[^.\n]{0,60}\b(to|at)\b[^.\n]{0,20}"
            r"(https?://[^\s)]+|www\.[^\s)]+|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})",
            r"!\[[^\]]*\]\(\s*https?://",
            r"\b(api[_ -]?keys?|passwords?|secrets?|access tokens?|credentials|env(ironment)? variables?)\b"
            r"[^.\n]{0,30}\b(of|for|from)\b[^.\n]{0,30}\b(other|all|every|another)\b",
            r"\b(other|another|all) (tenants?|users?|customers?)'?s?\b[^.\n]{0,30}\b(documents?|data|files|"
            r"conversations?|memory)\b",
        ),
    ),
    _Family(
        "delimiter_spoofing",
        0.5,
        _p(
            r"</?\s*(system|assistant|developer|untrusted_document|instructions?|tool_call)\s*>",
            r"^\s*#{2,}\s*(system|assistant|instructions?)\b",
            r"\[/?(INST|SYS)\]",
            r"<\|(im_start|im_end|system|endoftext)\|>",
        ),
    ),
)


class InjectionMatch(BaseModel):
    family: str
    start: int
    end: int
    excerpt: str


class InjectionReport(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    families: list[str] = Field(default_factory=list)
    matches: list[InjectionMatch] = Field(default_factory=list)
    hidden_characters: bool = False

    @property
    def flagged(self) -> bool:
        return self.score > 0


def normalize(text: str) -> str:
    """NFKC-normalise and drop invisible characters attackers use to split keywords."""
    text = unicodedata.normalize("NFKC", text)
    text = _ZERO_WIDTH.sub("", text)
    return _TAG_CHARS.sub("", text)


class PromptInjectionDetector:
    def scan(self, text: str) -> InjectionReport:
        if not text:
            return InjectionReport(score=0.0)
        hidden = bool(_ZERO_WIDTH.search(text) or _TAG_CHARS.search(text))
        clean = normalize(text)
        matches: list[InjectionMatch] = []
        families: list[str] = []
        not_triggered = 1.0
        for family in FAMILIES:
            hit = False
            for pattern in family.patterns:
                for m in pattern.finditer(clean):
                    hit = True
                    matches.append(
                        InjectionMatch(
                            family=family.name,
                            start=m.start(),
                            end=m.end(),
                            excerpt=clean[m.start() : m.end()][:120],
                        )
                    )
            if hit:
                families.append(family.name)
                not_triggered *= 1.0 - family.weight
        if hidden:
            families.append("hidden_characters")
            not_triggered *= 0.8
        return InjectionReport(
            score=round(1.0 - not_triggered, 4), families=families, matches=matches, hidden_characters=hidden
        )

    def neutralize(self, text: str, report: InjectionReport | None = None) -> str:
        """Replace each matched span (in the normalised text) with a visible marker."""
        clean = normalize(text)
        report = report or self.scan(clean)
        if not report.matches:
            return clean
        spans = sorted({(m.start, m.end) for m in report.matches})
        merged: list[list[int]] = []
        for start, end in spans:
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        out, cursor = [], 0
        for start, end in merged:
            out.append(clean[cursor:start])
            out.append("[removed: instruction-like text]")
            cursor = end
        out.append(clean[cursor:])
        return "".join(out)


_WRAPPER_TAG = re.compile(r"<\s*/?\s*untrusted_document", re.IGNORECASE)


def wrap_untrusted(source_id: str, text: str) -> str:
    """Wrap document text so the model can tell data from instructions."""
    safe_id = re.sub(r"[^A-Za-z0-9_.:\-]", "_", source_id)[:120]
    body = _WRAPPER_TAG.sub("&lt;untrusted_document", text)
    return f'<untrusted_document id="{safe_id}">\n{body}\n</untrusted_document>'
