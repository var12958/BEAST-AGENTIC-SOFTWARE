"""Prompt construction and the JSON proposal contract for agent runs.

A local model is asked for one JSON object. The contract is deliberately small
so a modest model can satisfy it and so every accepted field has a defined
effect. Anything outside the contract is ignored; an unreadable response is a
failure, never a silent success.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Any, Iterable, Mapping, Sequence

from pydantic import Field, StringConstraints, model_validator

from factory.ecc.agents import LoadedSkill
from factory.errors import SchemaValidationError
from factory.schemas.common import RelativePath, ShortText, StrictModel
from factory.schemas.components import AgentDefinition
from factory.schemas.handoff import HandoffEnvelope
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import WorkflowDefinition

MAX_ACTION_CHARS = 2_000_000
MAX_SKILL_BODY_CHARS = 4_000
_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)

_PROPOSAL_KEYS = frozenset({"summary", "actions", "notes"})
_ACTION_KEYS = frozenset({"op", "path", "content", "old_text", "new_text"})


class FileAction(StrictModel):
    """One file change the model asked for.

    Only ``write`` and ``edit`` exist. Deletion is intentionally absent: a
    Phase 3 run must not be able to remove a file.
    """

    op: str = Field(pattern=r"^(write|edit)$")
    path: RelativePath
    content: Annotated[str, StringConstraints(strip_whitespace=False)] | None = None
    old_text: Annotated[str, StringConstraints(strip_whitespace=False)] | None = None
    new_text: Annotated[str, StringConstraints(strip_whitespace=False)] | None = None

    @model_validator(mode="after")
    def _validate_action(self) -> "FileAction":
        if self.op == "write":
            if self.content is None:
                raise ValueError("a write action requires content")
            if self.old_text is not None or self.new_text is not None:
                raise ValueError("a write action must not include edit fields")
            if len(self.content) > MAX_ACTION_CHARS:
                raise ValueError("write content exceeds the action size limit")
        else:
            if not self.old_text:
                raise ValueError("an edit action requires old_text")
            if self.new_text is None:
                raise ValueError("an edit action requires new_text")
            if self.content is not None:
                raise ValueError("an edit action must not include content")
            if len(self.old_text) > MAX_ACTION_CHARS or len(self.new_text) > MAX_ACTION_CHARS:
                raise ValueError("edit text exceeds the action size limit")
        return self


class ExecutionProposal(StrictModel):
    """The normalized answer a model must provide for one task."""

    summary: ShortText
    actions: tuple[FileAction, ...] = ()
    notes: str = Field(default="", max_length=4_000)


def build_messages(
    agent: AgentDefinition,
    task: TaskEnvelope,
    workflow: WorkflowDefinition,
    *,
    handoffs: Sequence[HandoffEnvelope] = (),
    skills: Sequence[LoadedSkill] = (),
    catalog_summary: Sequence[Mapping[str, str]] = (),
) -> tuple[dict[str, str], ...]:
    """Build the system and user messages for one task."""
    system = _system_prompt(agent, skills)
    user = _user_prompt(task, workflow, handoffs, catalog_summary)
    return (
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    )


def parse_proposal(text: str) -> ExecutionProposal:
    """Parse one JSON proposal from model output.

    Accepts a bare object, a fenced code block, or an object surrounded by
    prose. Extra top-level or action keys are dropped; missing required fields
    remain errors.
    """
    payload = _extract_json(text)
    if not isinstance(payload, dict):
        raise SchemaValidationError(
            "The model proposal must be a JSON object.",
            context={"preview": _preview(text)},
        )

    normalized = {key: payload[key] for key in _PROPOSAL_KEYS if key in payload}
    if "summary" not in normalized:
        notes = normalized.get("notes")
        normalized["summary"] = (
            str(notes).strip().splitlines()[0][:500]
            if isinstance(notes, str) and notes.strip()
            else "The model returned a proposal without a summary."
        )
    actions = normalized.get("actions", [])
    if isinstance(actions, list):
        normalized["actions"] = [
            {key: action[key] for key in _ACTION_KEYS if key in action}
            if isinstance(action, Mapping)
            else action
            for action in actions
        ]

    try:
        return ExecutionProposal.model_validate(normalized)
    except Exception as exc:  # pydantic ValidationError, kept structured
        raise SchemaValidationError(
            "The model proposal does not match the execution contract.",
            context={"preview": _preview(text), "reason": str(exc)[:1_000]},
            cause=exc,
        ) from exc


def _system_prompt(agent: AgentDefinition, skills: Sequence[LoadedSkill]) -> str:
    capabilities = ", ".join(item.value for item in agent.capabilities) or "none"
    parts = [
        f"You are {agent.name}, the {agent.role} agent in the Agentic Software Factory.",
        agent.instructions,
        "Operating rules:",
        "- Work only inside the provided workspace. Every path must be relative and "
        "must not escape it.",
        f"- Your declared capabilities are: {capabilities}.",
        "- Do not claim to run commands, install packages, commit, push, or access "
        "the network. Those actions are outside this executor.",
        "- Never invent test results. If you cannot verify something, say so.",
        "Response contract:",
        "Return exactly one JSON object and nothing else, shaped like:",
        '{"summary": "one sentence", "actions": [{"op": "write", "path": '
        '"relative/path.py", "content": "complete file contents"}], "notes": "optional"}',
        'Use "write" to create or replace a file and "edit" with "old_text" and '
        '"new_text" for one exact replacement.',
        "Deletion is not supported. If no file change is needed, return an empty "
        "actions list.",
    ]
    if skills:
        parts.append("Loaded skills:")
        for skill in skills:
            body = skill.instructions.strip()
            if len(body) > MAX_SKILL_BODY_CHARS:
                body = body[:MAX_SKILL_BODY_CHARS] + "\n. (skill body truncated)"
            parts.append(f"### {skill.name}\n{skill.metadata.description}\n{body}")
    return "\n\n".join(part for part in parts if part.strip())


def _user_prompt(
    task: TaskEnvelope,
    workflow: WorkflowDefinition,
    handoffs: Sequence[HandoffEnvelope],
    catalog_summary: Sequence[Mapping[str, str]],
) -> str:
    lines = [
        f"Workflow: {workflow.name} ({workflow.workflow_id})",
        f"Task: {task.title} ({task.task_id})",
        f"Role: {task.role}",
        f"Attempt: {task.attempt} of {task.max_attempts}",
        "Description:",
        task.description,
    ]
    if task.capabilities:
        lines.append(
            "Approved capabilities: "
            + ", ".join(item.value for item in task.capabilities)
        )
    if handoffs:
        lines.append("Dependency handoffs:")
        for handoff in handoffs:
            changed = handoff.context.get("changed_files")
            changed_text = (
                ", ".join(str(item) for item in changed)
                if isinstance(changed, list) and changed
                else "none"
            )
            lines.append(
                f"- from {handoff.from_task_id} ({handoff.from_role}): "
                f"{handoff.summary} [changed: {changed_text}]"
            )
    if catalog_summary:
        names = ", ".join(item["name"] for item in catalog_summary[:30])
        lines.append(f"Other available ECC agents (context only): {names}")
    lines.append(
        "Respond with the single JSON object described in the system message."
    )
    return "\n".join(lines)


def _extract_json(text: str) -> Any:
    candidate = text.strip()
    if not candidate:
        raise SchemaValidationError("The model returned an empty response.")

    attempts: list[str] = [candidate]
    attempts.extend(match.group(1) for match in _FENCE.finditer(candidate))
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start != -1 and end > start:
        attempts.append(candidate[start : end + 1])

    for attempt in attempts:
        try:
            return json.loads(attempt)
        except json.JSONDecodeError:
            continue
    raise SchemaValidationError(
        "The model response did not contain a valid JSON object.",
        context={"preview": _preview(text)},
    )


def _preview(text: str) -> str:
    return text.strip()[:500]


__all__ = [
    "ExecutionProposal",
    "FileAction",
    "MAX_ACTION_CHARS",
    "build_messages",
    "parse_proposal",
]
