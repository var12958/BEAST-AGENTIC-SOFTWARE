"""Compose an ECC agent, a task, and a model into one execution proposal."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from factory.agents.prompt import ExecutionProposal, build_messages, parse_proposal
from factory.ecc.agents import AgentCatalog, LoadedSkill
from factory.errors import ComponentNotFoundError
from factory.models.router import ModelRouter, ModelUsage
from factory.schemas.components import AgentDefinition
from factory.schemas.handoff import HandoffEnvelope
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import WorkflowDefinition

_FALLBACK_INSTRUCTIONS = (
    "You are a general software engineering agent. Read the task description "
    "carefully, make the smallest correct change, and explain what you changed. "
    "You have no repository history beyond the task and any handoffs provided."
)


@dataclass(frozen=True, slots=True)
class AgentRun:
    """The model's proposal plus the routing evidence for it."""

    proposal: ExecutionProposal
    usage: ModelUsage
    agent: AgentDefinition
    used_fallback_agent: bool
    skills: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "agent": self.agent.name,
            "used_fallback_agent": self.used_fallback_agent,
            "skills": list(self.skills),
            "usage": self.usage.to_dict(),
            "actions": len(self.proposal.actions),
        }


class AgentRuntime:
    """Turn a persisted task into a structured proposal from a local model."""

    def __init__(
        self,
        router: ModelRouter,
        catalog: AgentCatalog | None = None,
        *,
        skill_limit: int = 3,
        include_catalog_summary: bool = True,
    ) -> None:
        self.router = router
        self.catalog = catalog
        self.skill_limit = skill_limit
        self.include_catalog_summary = include_catalog_summary

    async def propose(
        self,
        task: TaskEnvelope,
        workflow: WorkflowDefinition,
        *,
        handoffs: Sequence[HandoffEnvelope] = (),
    ) -> AgentRun:
        agent, used_fallback = self._agent_for(task)
        skills = self._skills_for(task, agent)
        summary = (
            self.catalog.summary()
            if self.catalog is not None and self.include_catalog_summary
            else ()
        )
        messages = build_messages(
            agent,
            task,
            workflow,
            handoffs=handoffs,
            skills=skills,
            catalog_summary=summary,
        )
        routing = await self.router.complete(
            task.model_role or task.role,
            messages,
            timeout=task.timeout_seconds,
        )
        proposal = parse_proposal(routing.response.text)
        return AgentRun(
            proposal=proposal,
            usage=routing.usage,
            agent=agent,
            used_fallback_agent=used_fallback,
            skills=tuple(skill.name for skill in skills),
        )

    def _agent_for(self, task: TaskEnvelope) -> tuple[AgentDefinition, bool]:
        if self.catalog is not None:
            try:
                return self.catalog.resolve(task.model_role or task.role), False
            except ComponentNotFoundError:
                pass
        return _fallback_agent(task), True

    def _skills_for(
        self, task: TaskEnvelope, agent: AgentDefinition
    ) -> tuple[LoadedSkill, ...]:
        if self.catalog is None:
            return ()
        requested = _requested_skills(task)
        return self.catalog.select_skills(
            agent, requested, limit=self.skill_limit
        )


def _requested_skills(task: TaskEnvelope) -> tuple[str, ...]:
    raw = task.metadata.get("skills")
    if not isinstance(raw, list):
        return ()
    return tuple(str(item) for item in raw if isinstance(item, str) and item.strip())


def _fallback_agent(task: TaskEnvelope) -> AgentDefinition:
    role = _safe_identifier(task.role)
    return AgentDefinition(
        name=role,
        description=f"Generic {role} agent (no matching ECC component).",
        role=role,
        capabilities=task.capabilities,
        instructions=_FALLBACK_INSTRUCTIONS,
        declared_tools=(),
        model=None,
        source_component_id=None,
        metadata={"ecc": False},
    )


def _safe_identifier(value: str) -> str:
    cleaned = value.strip().replace("_", "-").replace(" ", "-")
    if not cleaned or not cleaned[0].isalpha():
        return "generic-agent"
    return cleaned[:128]


__all__ = ["AgentRun", "AgentRuntime"]
