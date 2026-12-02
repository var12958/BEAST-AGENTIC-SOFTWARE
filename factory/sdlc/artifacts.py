"""Typed, persistent SDLC artifacts."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field

from factory.schemas.common import Identifier, ShortText, StrictModel
from factory.schemas.workflow import TaskDefinition


class RequirementsArtifact(StrictModel):
    artifact_id: Identifier
    workflow_id: Identifier
    revision: int = Field(default=1, ge=1)
    status: Literal["draft", "pending_approval", "approved", "rejected"] = "draft"
    description: ShortText
    functional: tuple[str, ...] = ()
    non_functional: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    ambiguities: tuple[str, ...] = ()
    risks: tuple[str, ...] = ()
    clarification_questions: tuple[str, ...] = ()
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ArchitectureArtifact(StrictModel):
    artifact_id: Identifier
    workflow_id: Identifier
    revision: int = Field(default=1, ge=1)
    status: Literal["draft", "pending_approval", "approved", "rejected"] = "draft"
    summary: ShortText
    components: tuple[dict[str, object], ...] = ()
    interfaces: tuple[dict[str, object], ...] = ()
    data_models: tuple[dict[str, object], ...] = ()
    dependencies: tuple[str, ...] = ()
    technology_choices: tuple[str, ...] = ()
    security_considerations: tuple[str, ...] = ()
    deployment_requirements: tuple[str, ...] = ()
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ReviewFinding(StrictModel):
    finding_id: Identifier
    severity: Literal["info", "low", "medium", "high", "critical"]
    category: str = Field(min_length=1, max_length=100)
    title: ShortText
    description: str = Field(min_length=1, max_length=10_000)
    file_path: str | None = None
    recommendation: str = Field(max_length=10_000, default="")
    accepted: bool = False


class SecurityFinding(ReviewFinding):
    vulnerability: str | None = Field(default=None, max_length=200)
    cwe: str | None = Field(default=None, max_length=32)


class DecompositionArtifact(StrictModel):
    artifact_id: Identifier
    workflow_id: Identifier
    revision: int = Field(default=1, ge=1)
    status: Literal["draft", "approved", "rejected"] = "draft"
    tasks: tuple[TaskDefinition, ...]
    max_parallel: int = Field(default=1, ge=1, le=16)
    created_at: AwareDatetime
    updated_at: AwareDatetime

    def validate_dag(self) -> tuple[TaskDefinition, ...]:
        ids = [task.task_id for task in self.tasks]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate task ids")
        known = set(ids)
        indegree = {task_id: 0 for task_id in ids}
        dependents = {task_id: [] for task_id in ids}
        for task in self.tasks:
            unknown = set(task.depends_on) - known
            if unknown:
                raise ValueError(f"unknown dependencies: {sorted(unknown)}")
            indegree[task.task_id] = len(set(task.depends_on))
            for dependency in set(task.depends_on):
                dependents[dependency].append(task.task_id)
        ready = sorted(task_id for task_id, degree in indegree.items() if degree == 0)
        count = 0
        while ready:
            current = ready.pop(0)
            count += 1
            for dependent in sorted(dependents[current]):
                indegree[dependent] -= 1
                if indegree[dependent] == 0:
                    ready.append(dependent)
                    ready.sort()
        if count != len(ids):
            raise ValueError("task dependency graph contains a cycle")
        return self.tasks


__all__ = [
    "ArchitectureArtifact",
    "DecompositionArtifact",
    "RequirementsArtifact",
    "ReviewFinding",
    "SecurityFinding",
]
