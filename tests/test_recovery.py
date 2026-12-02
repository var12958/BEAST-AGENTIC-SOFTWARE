"""Crash-recovery tests for interrupted workflows and attempts."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from factory.domain.orchestrator import Orchestrator
from factory.schemas.enums import (
    ApprovalStatus,
    Capability,
    EventType,
    ResultStatus,
    TaskStatus,
    WorkflowStatus,
)
from factory.schemas.result import ResultEnvelope
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import WorkflowDefinition
from factory.storage import Database, FactoryStore

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
LATER = NOW + timedelta(minutes=5)


def _run(orchestrator, workflow_id: str, **kwargs):
    """Drive the async orchestrator from a synchronous test."""
    return asyncio.run(orchestrator.run_workflow(workflow_id, **kwargs))


class StepClock:
    def __init__(self) -> None:
        self._current = NOW

    def __call__(self) -> datetime:
        value = self._current
        self._current += timedelta(seconds=1)
        return value


class SequentialIds:
    def __init__(self) -> None:
        self._count = 0

    def __call__(self, prefix: str) -> str:
        self._count += 1
        return f"{prefix}-{self._count:04d}"


class RecordingExecutor:
    name = "recording"

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def execute(self, task, workflow):
        self.calls.append((task.task_id, task.attempt))
        return ResultEnvelope.model_validate(
            {
                "task_id": task.task_id,
                "attempt": task.attempt,
                "status": ResultStatus.SUCCEEDED.value,
                "summary": "Completed.",
                "started_at": NOW.isoformat(),
                "finished_at": (NOW + timedelta(seconds=1)).isoformat(),
            }
        )


def _definition(
    tasks: list[dict], *, workflow_id: str = "wf.recover", fail_fast: bool = False
) -> WorkflowDefinition:
    return WorkflowDefinition.model_validate(
        {
            "workflow_id": workflow_id,
            "name": "Recovery workflow",
            "description": "A workflow used to test recovery.",
            "tasks": tasks,
            "fail_fast": fail_fast,
        }
    )


def _task_definition(
    task_id: str,
    *,
    capabilities: tuple[Capability, ...] = (Capability.FILESYSTEM_READ,),
    max_attempts: int = 3,
    depends_on: tuple[str, ...] = (),
) -> dict:
    return {
        "task_id": task_id,
        "title": task_id,
        "role": "coder",
        "description": f"Work for {task_id}.",
        "capabilities": [item.value for item in capabilities],
        "max_attempts": max_attempts,
        "depends_on": list(depends_on),
    }


@pytest.fixture
def store(tmp_path) -> FactoryStore:
    database = Database(tmp_path / "state" / "factory.db")
    database.initialize()
    return FactoryStore(database)


@pytest.fixture
def orchestrator(store) -> Orchestrator:
    return Orchestrator(
        store,
        executor=RecordingExecutor(),
        clock=StepClock(),
        id_factory=SequentialIds(),
    )


def _force_task(
    store: FactoryStore,
    task_id: str,
    status: TaskStatus,
    *,
    attempt: int,
) -> TaskEnvelope:
    record = store.get_task(task_id)
    data = record.task.model_dump(mode="json")
    data.update(
        status=status.value,
        attempt=attempt,
        updated_at=LATER.isoformat(),
    )
    task = TaskEnvelope.model_validate(data)
    store.update_task(task, expected_version=record.version)
    return task


def _force_running(store: FactoryStore, workflow_id: str) -> None:
    workflow = store.get_workflow(workflow_id)
    store.update_workflow_status(
        workflow_id,
        WorkflowStatus.RUNNING,
        updated_at=LATER,
        expected_status=workflow.status,
    )


def test_recovery_requeues_interrupted_running_task(orchestrator, store) -> None:
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))
    _force_running(store, "wf.recover")
    _force_task(store, "task.a", TaskStatus.RUNNING, attempt=1)
    executor = orchestrator.executor
    assert isinstance(executor, RecordingExecutor)

    report = orchestrator.recover_workflow("wf.recover")

    assert report.requeued == ("task.a",)
    assert report.failed == ()
    assert store.get_task("task.a").status is TaskStatus.READY
    # Recovery must not execute anything.
    assert executor.calls == []
    recovery_events = [
        event
        for event in store.list_events("wf.recover")
        if event.event_type is EventType.RECOVERY_PERFORMED
    ]
    assert len(recovery_events) == 2  # per-task action + summary

    run = _run(orchestrator, "wf.recover")
    assert run.status is WorkflowStatus.COMPLETED
    assert executor.calls == [("task.a", 2)]
    assert [item.attempt for item in store.list_results("task.a")] == [2]


def test_recovery_fails_when_attempt_budget_is_exhausted(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition([_task_definition("task.a", max_attempts=1)])
    )
    _force_running(store, "wf.recover")
    _force_task(store, "task.a", TaskStatus.RUNNING, attempt=1)

    report = orchestrator.recover_workflow("wf.recover")

    assert report.requeued == ()
    assert report.failed == ("task.a",)
    record = store.get_task("task.a")
    assert record.status is TaskStatus.FAILED
    assert record.task.metadata["last_error"]["code"] == "interrupted"
    assert report.status is WorkflowStatus.FAILED


def test_recovery_blocks_dependents_when_attempt_budget_is_exhausted(
    orchestrator, store
) -> None:
    orchestrator.create_workflow(
        _definition(
            [
                _task_definition("task.a", max_attempts=1),
                _task_definition("task.b", depends_on=("task.a",)),
            ]
        )
    )
    _force_running(store, "wf.recover")
    _force_task(store, "task.a", TaskStatus.RUNNING, attempt=1)
    executor = orchestrator.executor

    report = orchestrator.recover_workflow("wf.recover")

    assert report.failed == ("task.a",)
    assert report.status is WorkflowStatus.FAILED
    assert store.get_task("task.a").status is TaskStatus.FAILED
    assert store.get_task("task.b").status is TaskStatus.BLOCKED
    assert store.list_results("task.a") == ()
    assert executor.calls == []


def test_recovery_requeues_validating_task(orchestrator, store) -> None:
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))
    _force_running(store, "wf.recover")
    _force_task(store, "task.a", TaskStatus.VALIDATING, attempt=1)

    report = orchestrator.recover_workflow("wf.recover")

    assert report.requeued == ("task.a",)
    assert store.get_task("task.a").status is TaskStatus.READY


def test_recovery_does_not_auto_approve(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition(
            [_task_definition("task.a", capabilities=(Capability.SHELL_EXECUTE,))]
        )
    )
    _force_running(store, "wf.recover")
    approval = store.list_approvals(task_id="task.a")[0]

    report = orchestrator.recover_workflow("wf.recover")

    assert report.requeued == ()
    assert report.failed == ()
    assert store.get_approval(approval.approval_id).status is ApprovalStatus.PENDING
    assert store.get_task("task.a").status is TaskStatus.AWAITING_APPROVAL

    run = _run(orchestrator, "wf.recover")
    assert run.executed == ()
    assert isinstance(orchestrator.executor, RecordingExecutor)
    assert orchestrator.executor.calls == []


def test_recovery_of_terminal_workflow_is_a_noop(orchestrator, store) -> None:
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))
    _run(orchestrator, "wf.recover")
    events_before = len(store.list_events("wf.recover"))

    report = orchestrator.recover_workflow("wf.recover")

    assert report.requeued == ()
    assert report.failed == ()
    assert report.events == 0
    assert report.status is WorkflowStatus.COMPLETED
    assert len(store.list_events("wf.recover")) == events_before


def test_recover_all_skips_terminal_workflows(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition([_task_definition("task.a")], workflow_id="wf.done")
    )
    _run(orchestrator, "wf.done")
    orchestrator.create_workflow(
        _definition([_task_definition("task.b")], workflow_id="wf.interrupted")
    )
    _force_running(store, "wf.interrupted")
    _force_task(store, "task.b", TaskStatus.RUNNING, attempt=1)

    reports = orchestrator.recover_all()

    assert [report.workflow_id for report in reports] == ["wf.interrupted"]
    assert reports[0].requeued == ("task.b",)


def test_recovery_does_not_duplicate_an_existing_result(orchestrator, store) -> None:
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))
    _force_running(store, "wf.recover")
    _force_task(store, "task.a", TaskStatus.RUNNING, attempt=1)
    store.save_result(
        ResultEnvelope.model_validate(
            {
                "task_id": "task.a",
                "attempt": 1,
                "status": ResultStatus.SUCCEEDED.value,
                "summary": "Result persisted before the crash.",
                "started_at": NOW.isoformat(),
                "finished_at": LATER.isoformat(),
            }
        ),
        workflow_id="wf.recover",
        created_at=LATER,
    )

    orchestrator.recover_workflow("wf.recover")
    _run(orchestrator, "wf.recover")

    attempts = [item.attempt for item in store.list_results("task.a")]
    assert attempts == [1, 2]
    assert len(attempts) == len(set(attempts))


def test_failed_task_is_not_automatically_retried_by_recovery(
    orchestrator, store
) -> None:
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))
    _force_running(store, "wf.recover")
    _force_task(store, "task.a", TaskStatus.FAILED, attempt=1)

    report = orchestrator.recover_workflow("wf.recover")

    assert report.requeued == ()
    assert report.failed == ()
    assert store.get_task("task.a").status is TaskStatus.FAILED
    assert report.status is WorkflowStatus.FAILED


def test_recovery_keeps_awaiting_merge_task(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition([_task_definition("task.a")])
    )
    _force_running(store, "wf.recover")
    _force_task(store, "task.a", TaskStatus.AWAITING_MERGE, attempt=1)

    report = orchestrator.recover_workflow("wf.recover")

    assert report.requeued == ()
    assert store.get_task("task.a").status is TaskStatus.AWAITING_MERGE
    assert report.status is WorkflowStatus.RUNNING


def test_recovery_of_dependent_task_waits_for_dependency(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition(
            [
                _task_definition("task.a"),
                _task_definition("task.b", depends_on=("task.a",)),
            ]
        )
    )
    _force_running(store, "wf.recover")
    _force_task(store, "task.b", TaskStatus.RUNNING, attempt=1)

    orchestrator.recover_workflow("wf.recover")
    assert store.get_task("task.b").status is TaskStatus.READY

    report = _run(orchestrator, "wf.recover")
    assert report.status is WorkflowStatus.COMPLETED
    assert store.get_task("task.a").status is TaskStatus.COMPLETED
    assert store.get_task("task.b").status is TaskStatus.COMPLETED
