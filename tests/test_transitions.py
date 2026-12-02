"""State machine tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from factory.domain.transitions import (
    ensure_workflow_transition,
    task_transition_allowed,
    transition_task,
    workflow_transition_allowed,
)
from factory.errors import StateTransitionError
from factory.schemas.enums import TaskStatus, WorkflowStatus
from factory.schemas.task import TaskEnvelope

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _task(status: TaskStatus = TaskStatus.DRAFT) -> TaskEnvelope:
    return TaskEnvelope.model_validate(
        {
            "task_id": "task.one",
            "workflow_id": "wf.one",
            "title": "Task",
            "description": "Task description.",
            "role": "coder",
            "status": status.value,
            "created_at": NOW.isoformat(),
            "updated_at": NOW.isoformat(),
        }
    )


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (TaskStatus.DRAFT, TaskStatus.READY),
        (TaskStatus.DRAFT, TaskStatus.AWAITING_APPROVAL),
        (TaskStatus.AWAITING_APPROVAL, TaskStatus.READY),
        (TaskStatus.READY, TaskStatus.RUNNING),
        (TaskStatus.READY, TaskStatus.FAILED),
        (TaskStatus.READY, TaskStatus.AWAITING_APPROVAL),
        (TaskStatus.RUNNING, TaskStatus.VALIDATING),
        (TaskStatus.RUNNING, TaskStatus.READY),
        (TaskStatus.VALIDATING, TaskStatus.COMPLETED),
        (TaskStatus.VALIDATING, TaskStatus.REVIEWING),
        (TaskStatus.REVIEWING, TaskStatus.AWAITING_MERGE),
        (TaskStatus.AWAITING_MERGE, TaskStatus.COMPLETED),
    ],
)
def test_allowed_task_transitions(current: TaskStatus, target: TaskStatus) -> None:
    assert task_transition_allowed(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (TaskStatus.COMPLETED, TaskStatus.READY),
        (TaskStatus.FAILED, TaskStatus.RUNNING),
        (TaskStatus.BLOCKED, TaskStatus.READY),
        (TaskStatus.CANCELLED, TaskStatus.READY),
        (TaskStatus.DRAFT, TaskStatus.RUNNING),
        (TaskStatus.READY, TaskStatus.COMPLETED),
        (TaskStatus.REVIEWING, TaskStatus.RUNNING),
    ],
)
def test_forbidden_task_transitions(current: TaskStatus, target: TaskStatus) -> None:
    assert not task_transition_allowed(current, target)


def test_transition_task_returns_a_validated_copy() -> None:
    original = _task()
    updated = transition_task(
        original, TaskStatus.READY, now=NOW + timedelta(seconds=1)
    )

    assert original.status is TaskStatus.DRAFT
    assert updated.status is TaskStatus.READY
    assert updated.updated_at > original.updated_at


def test_terminal_task_cannot_move() -> None:
    terminal = _task(TaskStatus.COMPLETED)
    with pytest.raises(StateTransitionError, match="Illegal task status transition"):
        transition_task(terminal, TaskStatus.READY, now=NOW)


def test_workflow_transition_rules() -> None:
    assert workflow_transition_allowed(WorkflowStatus.DRAFT, WorkflowStatus.RUNNING)
    assert workflow_transition_allowed(
        WorkflowStatus.AWAITING_APPROVAL, WorkflowStatus.RUNNING
    )
    assert workflow_transition_allowed(WorkflowStatus.RUNNING, WorkflowStatus.FAILED)
    assert not workflow_transition_allowed(
        WorkflowStatus.COMPLETED, WorkflowStatus.RUNNING
    )

    with pytest.raises(StateTransitionError):
        ensure_workflow_transition(WorkflowStatus.FAILED, WorkflowStatus.COMPLETED)
