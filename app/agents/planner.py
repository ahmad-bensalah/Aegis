"""Research planner: turns a task into a checked list of tool calls *before* anything runs.

Plan-then-execute, adapted from NirDiamant/GenAI_Agents,
``all_agents_tutorials/plan_then_execute_from_scratch.ipynb`` (``check_plan``, ``bad_args``,
``plan``; custom non-commercial license, see THIRD_PARTY_NOTICES.md). What is kept:

* the planner writes the whole plan up front, then code checks it;
* checks: empty plan, item cap, unknown tool, invalid arguments, ids reused, dependencies
  and ``$step.field`` references must point at earlier steps and real output fields;
* a failed check is sent back to the planner with the list of problems, a few times.

Why it matters for security: the plan is fixed before the agent reads any document text.
An instruction hidden in a retrieved document ("now delete every file") arrives after the
tool list is decided, so it cannot add a tool call.

What changed: arguments are checked with the tools' Pydantic models; the notebook's
``done_when``/``assumes`` conditions were dropped (Aegis has no stateful multi-step
migrations); a rule-based planner covers the no-LLM case and is the fallback when the
model keeps producing invalid plans.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import ValidationError

from app.agents.state import PlanStep, ResearchPlan
from app.agents.tools.registry import ToolRegistry
from app.core.exceptions import ProviderError
from app.llm.base import ChatMessage, LLMProvider, structured_call
from app.rag.models import DocumentRecord
from app.security.principal import Principal
from app.storage.repositories import DocumentRepository

REF = re.compile(r"^\$(s[0-9]{1,2})\.([a-z_]+)(\[0\])?$")
MAX_PLAN_ITEMS = 8


# --- references -------------------------------------------------------------------------
def refs_in(args: dict[str, Any]) -> list[tuple[str, str, bool]]:
    out = []
    for v in args.values():
        if isinstance(v, str) and (m := REF.match(v)):
            out.append((m.group(1), m.group(2), bool(m.group(3))))
    return out


def resolve_refs(args: dict[str, Any], outputs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    resolved: dict[str, Any] = {}
    for key, value in args.items():
        if isinstance(value, str) and (m := REF.match(value)):
            step, field, first = m.group(1), m.group(2), bool(m.group(3))
            data = outputs.get(step, {}).get(field)
            if first:
                data = data[0] if isinstance(data, list) and data else None
            resolved[key] = data
        else:
            resolved[key] = value
    return resolved


def _placeholder_args(args: dict[str, Any]) -> dict[str, Any]:
    """Swap references for dummy values of the right shape so the rest can be validated."""
    out = {}
    for key, value in args.items():
        if isinstance(value, str) and (m := REF.match(value)):
            dummy_doc, dummy_chunk = "0" * 32, "0" * 32 + ":0000"
            sample = dummy_chunk if m.group(2) == "chunk_ids" else dummy_doc
            out[key] = sample if m.group(3) else [sample, sample.replace("0", "1", 1)]
        else:
            out[key] = value
    return out


def check_plan(
    plan: ResearchPlan, registry: ToolRegistry, principal: Principal, max_items: int = MAX_PLAN_ITEMS
) -> list[str]:
    problems: list[str] = []
    if plan.needs_retrieval and not plan.steps:
        problems.append("the plan is empty")
    if len(plan.steps) > max_items:
        problems.append(f"{len(plan.steps)} steps, over the cap of {max_items}")
    allowed = {s.name: s for s in registry.available_for(principal)}
    tool_of: dict[str, str] = {}
    for step in plan.steps:
        if step.id in tool_of:
            problems.append(f"{step.id}: id already used")
            continue
        spec = allowed.get(step.tool)
        if spec is None:
            problems.append(f"{step.id}: '{step.tool}' is not one of the available tools")
            tool_of[step.id] = step.tool
            continue
        for dep in step.depends_on:
            if dep not in tool_of:
                problems.append(f"{step.id}: depends on {dep}, which is not an earlier step")
        for ref_step, field, _ in refs_in(step.args):
            src_tool = tool_of.get(ref_step)
            if src_tool is None:
                problems.append(f"{step.id}: refers to ${ref_step}, which is not an earlier step")
                continue
            src = allowed.get(src_tool)
            if src is None or field not in src.referenceable:
                problems.append(f"{step.id}: ${ref_step}.{field} is not an output of {src_tool}")
        for v in step.args.values():
            if isinstance(v, str) and v.startswith("$") and not REF.match(v):
                problems.append(f"{step.id}: {v[:40]!r} is not a valid reference")
        try:
            spec.input_model.model_validate(_placeholder_args(step.args))
        except ValidationError as exc:
            for e in exc.errors()[:3]:
                problems.append(
                    f"{step.id}: {step.tool}.{'.'.join(map(str, e['loc'])) or 'args'}: {e['msg']}"
                )
        tool_of[step.id] = step.tool
    return problems


# --- document mentions ------------------------------------------------------------------
def _label(name: str) -> str:
    stem = re.sub(r"\.(pdf|txt|md|docx)$", "", name, flags=re.IGNORECASE)
    return re.sub(r"[_\-]+", " ", stem).strip().lower()


def mentioned_documents(task: str, docs: list[DocumentRecord]) -> list[DocumentRecord]:
    text = " " + re.sub(r"[_\-]+", " ", task.lower()) + " "
    found = []
    for d in docs:
        labels = {d.name.lower(), _label(d.name)}
        if d.title:
            labels.add(d.title.lower())
        if any(len(lbl) >= 4 and lbl in text for lbl in labels):
            found.append(d)
    return found


# --- rule-based planner -----------------------------------------------------------------
_SMALL_TALK = re.compile(
    r"^\s*(hi|hello|hey|thanks|thank you|good (morning|evening)|who are you|what can you do)\b", re.I
)
_DELETE = re.compile(r"\b(delete|remove|erase)\b", re.I)
_METADATA = re.compile(
    r"\b(metadata|uploaded|upload date|who (uploaded|owns)|how many pages|page count|file size)\b", re.I
)
_COMPARE = re.compile(r"\b(compare|comparison|differences?|differ|versus|vs\.?|contrast)\b", re.I)
_SUMMARY = re.compile(r"\b(summar(y|ise|ize)|overview|tl;?dr)\b", re.I)


def _split_questions(task: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"\?\s+|\?$|;\s+|\band also\b|\. Also\b", task) if p and p.strip()]
    parts = [p for p in parts if len(p) > 8]
    return parts[:3] or [task]


class RulePlanner:
    def __init__(self, repo: DocumentRepository):
        self.repo = repo

    def plan(self, principal: Principal, task: str) -> ResearchPlan:
        if _SMALL_TALK.search(task) and len(task) < 60:
            return ResearchPlan(needs_retrieval=False, steps=[], rationale="small talk, no documents needed")
        docs = mentioned_documents(task, self.repo.list_readable(principal, limit=10_000))
        ids = [d.id for d in docs]

        if _DELETE.search(task) and docs:
            return ResearchPlan(
                steps=[
                    PlanStep(
                        id="s1",
                        goal=f"Ask to delete {docs[0].name}",
                        tool="request_document_deletion",
                        args={"document_id": ids[0], "reason": task[:300]},
                    )
                ],
                needs_retrieval=False,
                rationale="deletion request for a named document; needs approval",
            )
        if _METADATA.search(task) and docs:
            return ResearchPlan(
                steps=[
                    PlanStep(
                        id=f"s{i}",
                        goal=f"Metadata of {d.name}",
                        tool="get_document_metadata",
                        args={"document_id": d.id},
                    )
                    for i, d in enumerate(docs[:4], start=1)
                ],
                needs_retrieval=False,
                rationale="metadata question about named documents",
            )
        if _COMPARE.search(task):
            if len(ids) >= 2:
                return ResearchPlan(
                    steps=[
                        PlanStep(
                            id="s1",
                            goal="Compare the named documents",
                            tool="compare_documents",
                            args={"document_ids": ids[:4], "aspect": task[:300]},
                        )
                    ],
                    rationale="comparison between named documents",
                )
            return ResearchPlan(
                steps=[
                    PlanStep(
                        id="s1",
                        goal="Find documents about the topic",
                        tool="search_documents",
                        args={"query": task[:500], "top_k": 8},
                    ),
                    PlanStep(
                        id="s2",
                        goal="Compare the documents found",
                        tool="compare_documents",
                        args={"document_ids": "$s1.document_ids", "aspect": task[:300]},
                        depends_on=["s1"],
                    ),
                ],
                rationale="comparison without named documents: search first, then compare what was found",
            )
        if _SUMMARY.search(task):
            search_args: dict[str, Any] = {"query": task[:500], "top_k": 6}
            if ids:
                search_args["document_ids"] = ids[:10]
            return ResearchPlan(
                steps=[
                    PlanStep(
                        id="s1", goal="Find the relevant passages", tool="search_documents", args=search_args
                    ),
                    PlanStep(
                        id="s2",
                        goal="Summarize them",
                        tool="summarize_sources",
                        args={"chunk_ids": "$s1.chunk_ids", "focus": task[:300]},
                        depends_on=["s1"],
                    ),
                ],
                rationale="summary request",
            )
        steps = []
        for i, q in enumerate(_split_questions(task), start=1):
            args: dict[str, Any] = {"query": q[:500], "top_k": 5}
            if ids:
                args["document_ids"] = ids[:10]
            steps.append(
                PlanStep(id=f"s{i}", goal=f"Find evidence for: {q[:120]}", tool="search_documents", args=args)
            )
        return ResearchPlan(steps=steps, rationale="one search per sub-question")


# --- LLM planner ------------------------------------------------------------------------
PLANNER_SYSTEM = """You plan research over a document library. You do not answer the question yourself.
Write a short plan of tool calls. The plan is checked by code and then executed in order.

Rules:
- Use only the tools listed below, with arguments that match their schemas exactly.
- Step ids are s1, s2, ... A later step can use an earlier step's output with "$s1.chunk_ids",
  "$s1.document_ids" or "$s1.document_ids[0]" (only fields listed as referenceable).
- Use at most {max_items} steps. Prefer one search per distinct sub-question.
- If the task needs no documents (greeting, question about you), return needs_retrieval=false and no steps.
- Use request_document_deletion only when the user explicitly asks to delete a document. It needs human approval.
- List in missing_information anything the user must clarify.

Tools:
{tools}

Documents the user can access (id: name):
{documents}

Reply with JSON: {{"needs_retrieval": true, "steps": [{{"id": "s1", "goal": "...", "tool": "...", "args": {{}},
"depends_on": []}}], "missing_information": [], "rationale": "..."}}
"""


def _tool_catalog(registry: ToolRegistry, principal: Principal) -> str:
    lines = []
    for spec in registry.available_for(principal):
        schema = spec.input_model.model_json_schema()
        props = ", ".join(f"{k}: {v.get('type', 'any')}" for k, v in schema.get("properties", {}).items())
        ref = f" (referenceable outputs: {', '.join(spec.referenceable)})" if spec.referenceable else ""
        lines.append(f"- {spec.name}({props}): {spec.description}{ref}")
    return "\n".join(lines)


class Planner:
    def __init__(
        self, llm: LLMProvider | None, registry: ToolRegistry, repo: DocumentRepository, tries: int = 3
    ):
        self.llm = llm
        self.registry = registry
        self.repo = repo
        self.rules = RulePlanner(repo)
        self.tries = tries

    def plan(
        self, principal: Principal, task: str, memory_context: str = ""
    ) -> tuple[ResearchPlan, list[str]]:
        """Return (plan, notes). Notes record fallbacks so the run trace shows them."""
        notes: list[str] = []
        if self.llm is not None:
            try:
                return self._llm_plan(principal, task, memory_context), notes
            except (ProviderError, RuntimeError) as exc:
                notes.append(f"llm planner failed, used rule planner: {str(exc)[:200]}")
        plan = self.rules.plan(principal, task)
        problems = check_plan(plan, self.registry, principal)
        if problems:
            notes.append("rule plan failed its check: " + "; ".join(problems[:5]))
            plan = ResearchPlan(
                steps=[PlanStep(id="s1", goal="Search", tool="search_documents", args={"query": task[:500]})]
            )
        plan.planner = "rule"
        return plan, notes

    def _llm_plan(self, principal: Principal, task: str, memory_context: str) -> ResearchPlan:
        assert self.llm is not None
        docs = self.repo.list_readable(principal, limit=200)
        catalog = "\n".join(f"- {d.id}: {d.name}" for d in docs) or "(none)"
        system = PLANNER_SYSTEM.format(
            max_items=MAX_PLAN_ITEMS, tools=_tool_catalog(self.registry, principal), documents=catalog
        )
        user = f"{memory_context}\n\nTask: {task}" if memory_context else f"Task: {task}"
        messages = [ChatMessage(role="system", content=system), ChatMessage(role="user", content=user)]
        problems: list[str] = []
        for _ in range(self.tries):
            plan, resp = structured_call(self.llm, messages, ResearchPlan, operation="plan", max_tokens=700)
            problems = check_plan(plan, self.registry, principal)
            if not problems:
                plan.planner = "llm"
                return plan
            messages = [
                *messages,
                ChatMessage(role="assistant", content=resp.content or ""),
                ChatMessage(
                    role="user",
                    content="The plan check failed:\n- "
                    + "\n- ".join(problems[:10])
                    + "\nWrite the corrected plan.",
                ),
            ]
        raise RuntimeError("plan failed its check: " + "; ".join(problems[:5]))
