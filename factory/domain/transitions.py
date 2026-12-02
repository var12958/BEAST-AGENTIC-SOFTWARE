"""Explicit legal transitions for tasks and workflows.

Retries are modeled as explicit transitions back to ``ready``. There is no
implicit mutation path: every caller must pass through this module before a
status is persisted.
"""

from __future__ import annotations

from datetime import datetime

from factory.errors import StateTransitionError
from factory.schemas.enums import TERMINAL_TASK_STATUSES, TaskStatus, WorkflowStatus
from factory.schemas.task import TaskEnvelope

TASK_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.DRAFT: frozenset(
        {TaskStatus.AWAITING_APPROVAL, TaskStatus.READY, TaskStatus.CANCELLED}
    ),
    TaskStatus.AWAITING_APPROVAL: frozenset(
        {TaskStatus.READY, TaskStatus.BLOCKED, TaskStatus.CANCELLED}
    ),
    TaskStatus.READY: frozenset(
        {
            TaskStatus.RUNNING,
            TaskStatus.AWAITING_APPROVAL,
            TaskStatus.BLOCKED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.RUNNING: frozenset(
        {
            TaskStatus.VALIDATING,
            TaskStatus.READY,
            TaskStatus.FAILED,
            TaskStatus.BLOCKED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.VALIDATING: frozenset(
        {
            TaskStatus.REVIEWING,
            TaskStatus.AWAITING_MERGE,
            TaskStatus.COMPLETED,
            TaskStatus.READY,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.REVIEWING: frozenset(
        {
            TaskStatus.AWAITING_MERGE,
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.AWAITING_MERGE: frozenset(
        {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}
    ),
    TaskStatus.COMPLETED: frozenset(),
    TaskStatus.FAILED: frozenset(),
    TaskStatus.BLOCKED: frozenset(),
    TaskStatus.CANCELLED: frozenset(),
}

WORKFLOW_TRANSITIONS: dict[WorkflowStatus, frozenset[WorkflowStatus]] = {
    WorkflowStatus.DRAFT: frozenset(
        {WorkflowStatus.AWAITING_APPROVAL, WorkflowStatus.RUNNING, WorkflowStatus.CANCELLED}
    ),
    WorkflowStatus.AWAITING_APPROVAL: frozenset(
        {WorkflowStatus.RUNNING, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED}
    ),
    WorkflowStatus.RUNNING: frozenset(
        {WorkflowStatus.COMPLETED, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED}
    ),
    WorkflowStatus.COMPLETED: frozenset(),
    WorkflowStatus.FAILED: frozenset(),
    WorkflowStatus.CANCELLED: frozenset(),
}


def is_task_terminal(status: TaskStatus) -> bool:
    return status in TERMINAL_TASK_STATUSES


def task_transition_allowed(current: TaskStatus, target: TaskStatus) -> bool:
    return target in TASK_TRANSITIONS.get(current, frozenset())


def workflow_transition_allowed(current: WorkflowStatus, target: WorkflowStatus) -> bool:
    return target in WORKFLOW_TRANSITIONS.get(current, frozenset())


def transition_task(
    task: TaskEnvelope, target: TaskStatus, *, now: datetime
) -> TaskEnvelope:
    """Return a validated copy of ``task`` in the target status."""
    if not task_transition_allowed(task.status, target):
        raise StateTransitionError(
            "Illegal task status transition.",
            context={
                "task_id": task.task_id,
                "from": task.status.value,
                "to": target.value,
            },
        )
    return TaskEnvelope.model_validate(
        {**task.model_dump(mode="json"), "status": target.value, "updated_at": now.isoformat()}
    )


def ensure_workflow_transition(current: WorkflowStatus, target: WorkflowStatus) -> None:
    if not workflow_transition_allowed(current, target):
        raise StateTransitionError(
            "Illegal workflow status transition.",
            context={"from": current.value, "to": target.value},
        )


__all__ = [
    "TASK_TRANSITIONS",
    "WORKFLOW_TRANSITIONS",
    "ensure_workflow_transition",
    "is_task_terminal",
    "task_transition_allowed",
    "transition_task",
    "workflow_transition_allowed",
]
