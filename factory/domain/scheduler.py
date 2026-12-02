"""Dependency-aware, deterministic scheduling.

The scheduler is a pure function over persisted task snapshots. It never
mutates state; the orchestrator applies the plan through the state machine.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from factory.schemas.enums import TaskStatus, WorkflowStatus
from factory.schemas.task import TaskEnvelope

_TERMINAL_UNSUCCESSFUL = frozenset(
    {TaskStatus.FAILED, TaskStatus.BLOCKED, TaskStatus.CANCELLED}
)
_EXECUTING = frozenset({TaskStatus.RUNNING, TaskStatus.VALIDATING})


@dataclass(frozen=True, slots=True)
class BlockedTask:
    task_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class SchedulePlan:
    ready: tuple[str, ...]
    blocked: tuple[BlockedTask, ...]
    waiting: tuple[str, ...]

    @property
    def has_work(self) -> bool:
        return bool(self.ready or self.blocked)


def plan(
    tasks: Sequence[TaskEnvelope],
    *,
    max_parallel: int,
    running_count: int = 0,
    order: Sequence[str] | None = None,
) -> SchedulePlan:
    """Return ready tasks, dependency-blocked tasks, and waiting tasks."""
    if max_parallel < 1:
        raise ValueError("max_parallel must be at least 1")

    by_id = {task.task_id: task for task in tasks}
    rank = {task_id: index for index, task_id in enumerate(order or ())}

    included_executing = sum(
        1 for task in tasks if task.status in _EXECUTING
    )
    external_executing = max(0, running_count - included_executing)
    executing = included_executing + external_executing
    slots = max(0, max_parallel - executing)

    ready: list[str] = []
    blocked: list[BlockedTask] = []
    waiting: list[str] = []

    for task in tasks:
        if task.status in {
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.BLOCKED,
            TaskStatus.CANCELLED,
        }:
            continue

        # A running or validating task already holds an execution slot. It is
        # neither ready nor waiting; reporting it as waiting would be a lie.
        if task.status in _EXECUTING:
            continue

        dependency_failure = _failed_dependency(task, by_id)
        if dependency_failure is not None:
            blocked.append(
                BlockedTask(
                    task_id=task.task_id,
                    reason=f"dependency_failed:{dependency_failure}",
                )
            )
            continue

        if task.status is TaskStatus.READY and _dependencies_completed(task, by_id):
            ready.append(task.task_id)
        else:
            waiting.append(task.task_id)

    ready.sort(key=lambda task_id: (rank.get(task_id, len(rank)), task_id))
    selected = tuple(ready[:slots])
    overflow = tuple(ready[slots:])
    waiting.extend(overflow)
    waiting.sort(key=lambda task_id: (rank.get(task_id, len(rank)), task_id))

    return SchedulePlan(ready=selected, blocked=tuple(blocked), waiting=tuple(waiting))


def workflow_outcome(tasks: Sequence[TaskEnvelope]) -> WorkflowStatus | None:
    """Decide a terminal workflow status once every task is terminal.

    Active tasks always yield ``None``. Fail-fast cancellation is an
    orchestration decision, not a scheduler outcome.
    """
    statuses = [task.status for task in tasks]
    if not statuses:
        return WorkflowStatus.FAILED
    if not all(
        status in _TERMINAL_UNSUCCESSFUL or status is TaskStatus.COMPLETED
        for status in statuses
    ):
        return None
    if all(status is TaskStatus.COMPLETED for status in statuses):
        return WorkflowStatus.COMPLETED
    if any(status in {TaskStatus.FAILED, TaskStatus.BLOCKED} for status in statuses):
        return WorkflowStatus.FAILED
    return WorkflowStatus.CANCELLED


def has_human_gate(tasks: Sequence[TaskEnvelope]) -> bool:
    return any(
        task.status in {TaskStatus.REVIEWING, TaskStatus.AWAITING_MERGE}
        for task in tasks
    )


def has_pending_approval(tasks: Sequence[TaskEnvelope]) -> bool:
    return any(task.status is TaskStatus.AWAITING_APPROVAL for task in tasks)


def _failed_dependency(
    task: TaskEnvelope, by_id: dict[str, TaskEnvelope]
) -> str | None:
    for dependency in sorted(task.depends_on):
        candidate = by_id.get(dependency)
        if candidate is None:
            return dependency
        if candidate.status in _TERMINAL_UNSUCCESSFUL:
            return dependency
    return None


def _dependencies_completed(
    task: TaskEnvelope, by_id: dict[str, TaskEnvelope]
) -> bool:
    for dependency in task.depends_on:
        candidate = by_id.get(dependency)
        if candidate is None or candidate.status is not TaskStatus.COMPLETED:
            return False
    return True


__all__ = [
    "BlockedTask",
    "SchedulePlan",
    "has_human_gate",
    "has_pending_approval",
    "plan",
    "workflow_outcome",
]
