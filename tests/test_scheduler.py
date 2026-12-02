"""Scheduler tests."""

from __future__ import annotations

from datetime import datetime, timezone

from factory.domain.scheduler import (
    has_human_gate,
    has_pending_approval,
    plan,
    workflow_outcome,
)
from factory.schemas.enums import TaskStatus, WorkflowStatus
from factory.schemas.task import TaskEnvelope

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _task(
    task_id: str,
    status: TaskStatus,
    depends_on: tuple[str, ...] = (),
) -> TaskEnvelope:
    return TaskEnvelope.model_validate(
        {
            "task_id": task_id,
            "workflow_id": "wf.one",
            "title": task_id,
            "description": "Task description.",
            "role": "coder",
            "status": status.value,
            "depends_on": list(depends_on),
            "created_at": NOW.isoformat(),
            "updated_at": NOW.isoformat(),
        }
    )


def test_ready_tasks_follow_topological_order() -> None:
    tasks = [
        _task("task.b", TaskStatus.READY),
        _task("task.a", TaskStatus.READY),
    ]

    schedule = plan(
        tasks,
        max_parallel=2,
        order=("task.a", "task.b"),
    )

    assert schedule.ready == ("task.a", "task.b")
    assert schedule.blocked == ()
    assert schedule.waiting == ()


def test_parallel_limit_moves_overflow_to_waiting() -> None:
    tasks = [_task("task.a", TaskStatus.READY), _task("task.b", TaskStatus.READY)]

    schedule = plan(tasks, max_parallel=1, order=("task.a", "task.b"))

    assert schedule.ready == ("task.a",)
    assert schedule.waiting == ("task.b",)


def test_running_task_consumes_a_slot() -> None:
    tasks = [_task("task.a", TaskStatus.READY), _task("task.b", TaskStatus.RUNNING)]

    schedule = plan(tasks, max_parallel=1)

    assert schedule.ready == ()
    assert schedule.waiting == ("task.a",)


def test_dependencies_must_complete() -> None:
    tasks = [
        _task("task.a", TaskStatus.RUNNING),
        _task("task.b", TaskStatus.READY, depends_on=("task.a",)),
    ]

    schedule = plan(tasks, max_parallel=2)

    assert schedule.ready == ()
    # The running dependency is executing, not waiting.
    assert schedule.waiting == ("task.b",)


def test_validating_task_is_not_reported_as_waiting() -> None:
    tasks = [_task("task.a", TaskStatus.VALIDATING)]

    schedule = plan(tasks, max_parallel=2)

    assert schedule.ready == ()
    assert schedule.waiting == ()
    assert schedule.blocked == ()


def test_running_count_does_not_double_count_tasks_in_the_snapshot() -> None:
    tasks = [
        _task("task.a", TaskStatus.RUNNING),
        _task("task.b", TaskStatus.READY),
    ]

    schedule = plan(tasks, max_parallel=1, running_count=1)

    assert schedule.ready == ()
    assert schedule.waiting == ("task.b",)


def test_empty_plan_is_valid() -> None:
    schedule = plan([], max_parallel=1)

    assert schedule.ready == ()
    assert schedule.waiting == ()
    assert schedule.blocked == ()
    assert not schedule.has_work


def test_failed_dependency_blocks_the_task() -> None:
    tasks = [
        _task("task.a", TaskStatus.FAILED),
        _task("task.b", TaskStatus.READY, depends_on=("task.a",)),
    ]

    schedule = plan(tasks, max_parallel=2)

    assert schedule.ready == ()
    assert [(item.task_id, item.reason) for item in schedule.blocked] == [
        ("task.b", "dependency_failed:task.a")
    ]


def test_missing_dependency_blocks_rather_than_runs() -> None:
    tasks = [_task("task.b", TaskStatus.READY, depends_on=("task.missing",))]

    schedule = plan(tasks, max_parallel=1)

    assert schedule.blocked[0].task_id == "task.b"


def test_awaiting_approval_is_not_ready() -> None:
    tasks = [_task("task.a", TaskStatus.AWAITING_APPROVAL)]

    schedule = plan(tasks, max_parallel=1)

    assert schedule.ready == ()
    assert schedule.waiting == ("task.a",)


def test_workflow_outcome_waits_for_every_task() -> None:
    tasks = [
        _task("task.a", TaskStatus.COMPLETED),
        _task("task.b", TaskStatus.READY),
    ]

    assert workflow_outcome(tasks) is None


def test_workflow_outcomes() -> None:
    assert (
        workflow_outcome([_task("task.a", TaskStatus.COMPLETED)])
        is WorkflowStatus.COMPLETED
    )
    assert (
        workflow_outcome(
            [_task("task.a", TaskStatus.COMPLETED), _task("task.b", TaskStatus.FAILED)]
        )
        is WorkflowStatus.FAILED
    )
    assert (
        workflow_outcome(
            [
                _task("task.a", TaskStatus.COMPLETED),
                _task("task.b", TaskStatus.CANCELLED),
            ]
        )
        is WorkflowStatus.CANCELLED
    )


def test_human_gates_and_pending_approvals_are_detected() -> None:
    assert has_human_gate([_task("task.a", TaskStatus.REVIEWING)])
    assert has_human_gate([_task("task.a", TaskStatus.AWAITING_MERGE)])
    assert not has_human_gate([_task("task.a", TaskStatus.READY)])
    assert has_pending_approval([_task("task.a", TaskStatus.AWAITING_APPROVAL)])
