"""Workflow and task-definition schemas with DAG validation."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from factory.schemas.common import Identifier, LongText, ShortText, StrictModel
from factory.schemas.enums import Capability, IsolationMode


class TaskDefinition(StrictModel):
    task_id: Identifier
    title: ShortText
    role: Identifier
    description: LongText
    depends_on: tuple[Identifier, ...] = ()
    capabilities: tuple[Capability, ...] = ()
    skills: tuple[Identifier, ...] = ()
    model_role: Identifier | None = None
    max_attempts: int = Field(default=3, ge=1, le=10)
    timeout_seconds: float = Field(default=1800.0, gt=0, le=86_400)
    requires_review: bool = False
    require_validation: bool = False
    isolation: IsolationMode = IsolationMode.SHARED

    @model_validator(mode="after")
    def _reject_duplicate_capabilities(self) -> "TaskDefinition":
        if len(set(self.capabilities)) != len(self.capabilities):
            raise ValueError("capabilities must not contain duplicates")
        if len(set(self.skills)) != len(self.skills):
            raise ValueError("skills must not contain duplicates")
        if self.task_id in self.depends_on:
            raise ValueError("a task cannot depend on itself")
        return self


class WorkflowDefinition(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    workflow_id: Identifier
    name: ShortText
    description: ShortText
    tasks: tuple[TaskDefinition, ...] = Field(min_length=1)
    max_parallel: int = Field(default=1, ge=1, le=16)
    fail_fast: bool = False

    @model_validator(mode="after")
    def _validate_graph(self) -> "WorkflowDefinition":
        task_ids = [task.task_id for task in self.tasks]
        if len(set(task_ids)) != len(task_ids):
            duplicates = sorted({item for item in task_ids if task_ids.count(item) > 1})
            raise ValueError(f"duplicate task ids: {duplicates}")

        known = set(task_ids)
        for task in self.tasks:
            unknown = sorted(set(task.depends_on) - known)
            if unknown:
                raise ValueError(
                    f"task {task.task_id!r} has unknown dependencies: {unknown}"
                )

        ordered = _topological_order(self.tasks)
        if len(ordered) != len(task_ids):
            raise ValueError("workflow dependency graph contains a cycle")
        return self

    def topological_order(self) -> tuple[str, ...]:
        return tuple(_topological_order(self.tasks))


def _topological_order(tasks: tuple[TaskDefinition, ...]) -> list[str]:
    indegree = {task.task_id: len(set(task.depends_on)) for task in tasks}
    dependents: dict[str, list[str]] = {task.task_id: [] for task in tasks}
    for task in tasks:
        for dependency in set(task.depends_on):
            dependents[dependency].append(task.task_id)

    ready = sorted(task_id for task_id, degree in indegree.items() if degree == 0)
    order: list[str] = []
    while ready:
        current = ready.pop(0)
        order.append(current)
        for dependent in sorted(dependents[current]):
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                ready.append(dependent)
                ready.sort()
    return order
