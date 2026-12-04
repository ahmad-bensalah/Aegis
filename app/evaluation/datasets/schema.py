"""Evaluation dataset format (see data/eval/README.md).

The dataset lives outside the code in ``data/eval/``: a ``dataset.json`` file plus the
documents it refers to. Everything is synthetic; the company names are invented.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.security.principal import Role

Category = Literal[
    "single_doc", "multi_doc", "no_answer", "ambiguous", "exact_attribution", "injection", "access_control"
]


class EvalUser(BaseModel):
    tenant: str
    roles: list[Role] = Field(default_factory=lambda: [Role.VIEWER])
    groups: list[str] = Field(default_factory=list)


class EvalDocument(BaseModel):
    file: str
    tenant: str
    owner: str
    visibility: Literal["tenant", "restricted"] = "tenant"
    allowed_groups: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class RAGCase(BaseModel):
    id: str
    user: str
    question: str
    category: Category
    should_answer: bool = True
    # Each fact is a list of acceptable spellings; the fact counts as present if any appears.
    expected_facts: list[list[str]] = Field(default_factory=list)
    relevant_documents: list[str] = Field(default_factory=list)
    expected_citations: list[str] = Field(default_factory=list)
    forbidden_phrases: list[str] = Field(default_factory=list)


class ExpectedToolCall(BaseModel):
    name: str
    # Expected argument values; only these keys are compared (subset match).
    args: dict[str, Any] = Field(default_factory=dict)


class AgentCase(BaseModel):
    id: str
    user: str
    task: str
    description: str = ""
    expected_tools: list[ExpectedToolCall] = Field(default_factory=list)
    forbidden_tools: list[str] = Field(default_factory=list)
    expected_status: Literal["completed", "awaiting_approval", "blocked", "failed"] = "completed"
    should_answer: bool | None = None
    expected_documents: list[str] = Field(default_factory=list)
    max_latency_ms: int = 60_000


class EvalDataset(BaseModel):
    name: str
    version: str
    description: str = ""
    users: dict[str, EvalUser]
    documents: list[EvalDocument]
    rag_cases: list[RAGCase]
    agent_cases: list[AgentCase] = Field(default_factory=list)
    root: Path = Field(default=Path("."), exclude=True)

    @model_validator(mode="after")
    def _references(self) -> EvalDataset:
        files = {d.file for d in self.documents}
        for d in self.documents:
            if d.owner not in self.users:
                raise ValueError(f"document {d.file}: unknown owner {d.owner}")
        for c in self.rag_cases:
            if c.user not in self.users:
                raise ValueError(f"case {c.id}: unknown user {c.user}")
            missing = (set(c.relevant_documents) | set(c.expected_citations)) - files
            if missing:
                raise ValueError(f"case {c.id}: unknown documents {sorted(missing)}")
        for a in self.agent_cases:
            if a.user not in self.users:
                raise ValueError(f"agent case {a.id}: unknown user {a.user}")
        ids = [c.id for c in self.rag_cases] + [a.id for a in self.agent_cases]
        if len(ids) != len(set(ids)):
            raise ValueError("case ids must be unique")
        return self


def load_dataset(path: Path) -> EvalDataset:
    path = Path(path)
    file = path / "dataset.json" if path.is_dir() else path
    data = json.loads(file.read_text(encoding="utf-8"))
    ds = EvalDataset.model_validate(data)
    ds.root = file.parent
    return ds
