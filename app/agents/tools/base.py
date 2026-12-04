"""Tool definitions.

A tool is a typed function with:

* an input model (Pydantic, ``extra="forbid"``: unknown arguments are an error, not ignored),
* an output model (the result is validated before the agent sees it),
* the permission it needs,
* a risk level: ``low`` runs directly, ``high`` pauses for human approval.

The handler receives a ``ToolContext`` with the authenticated principal. The model never
supplies identity: there is no ``user_id`` or ``tenant_id`` argument on any tool.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict

from app.rag.models import ScoredChunk
from app.security.authorization import Permission
from app.security.principal import Principal

if TYPE_CHECKING:
    from app.agents.tools.document_tools import ToolServices


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ToolOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass
class ToolContext:
    principal: Principal
    services: ToolServices
    run_id: str | None = None


@dataclass
class ToolResult:
    output: ToolOutput
    evidence: list[ScoredChunk] = field(default_factory=list)
    answer: Any = None  # a RAGAnswer when the tool produced a grounded answer


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[ToolInput]
    output_model: type[ToolOutput]
    permission: Permission
    handler: Callable[[ToolContext, Any], ToolResult]
    risk: Literal["low", "high"] = "low"
    # Output fields later plan steps may reference with "$sN.<field>".
    referenceable: tuple[str, ...] = ()

    def openai_schema(self) -> dict[str, Any]:
        params = self.input_model.model_json_schema()
        params.pop("title", None)
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": params},
        }
