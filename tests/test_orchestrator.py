"""Orchestrator tests: creation, approvals, execution, retries, gates, cancel."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from factory.domain.executor import DryRunExecutor
from factory.domain.orchestrator import Orchestrator
from factory.errors import ExecutionError, StateTransitionError, StorageError
from factory.schemas.approval import ApprovalRequest
from factory.schemas.enums import (
    ApprovalStatus,
    Capability,
    EventType,
    ResultStatus,
    TaskStatus,
    ValidationStatus,
    WorkflowStatus,
)
from factory.schemas.result import ErrorInfo, ResultEnvelope, ValidationOutcome
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import WorkflowDefinition
from factory.storage import Database, FactoryStore

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _run(orchestrator, workflow_id: str, **kwargs):
    """Drive the async orchestrator from a synchronous test."""
    return asyncio.run(orchestrator.run_workflow(workflow_id, **kwargs))


class StepClock:
    def __init__(self, start: datetime = NOW) -> None:
        self._current = start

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


def _definition(
    tasks: list[dict],
    *,
    workflow_id: str = "wf.demo",
    max_parallel: int = 1,
    fail_fast: bool = False,
) -> WorkflowDefinition:
    return WorkflowDefinition.model_validate(
        {
            "workflow_id": workflow_id,
            "name": "Demo workflow",
            "description": "A deterministic workflow.",
            "tasks": tasks,
            "max_parallel": max_parallel,
            "fail_fast": fail_fast,
        }
    )


def _task_definition(
    task_id: str,
    *,
    depends_on: tuple[str, ...] = (),
    capabilities: tuple[Capability, ...] = (Capability.FILESYSTEM_READ,),
    requires_review: bool = False,
    require_validation: bool = False,
    isolation: str = "shared",
    max_attempts: int = 3,
) -> dict:
    return {
        "task_id": task_id,
        "title": task_id,
        "role": "coder",
        "description": f"Work for {task_id}.",
        "depends_on": list(depends_on),
        "capabilities": [item.value for item in capabilities],
        "requires_review": requires_review,
        "require_validation": require_validation,
        "isolation": isolation,
        "max_attempts": max_attempts,
    }


def _success(task, *, validations=()) -> ResultEnvelope:
    return ResultEnvelope.model_validate(
        {
            "task_id": task.task_id,
            "attempt": task.attempt,
            "status": ResultStatus.SUCCEEDED.value,
            "summary": "Completed.",
            "validations": [
                {"name": name, "status": status.value} for name, status in validations
            ],
            "started_at": NOW.isoformat(),
            "finished_at": (NOW + timedelta(seconds=1)).isoformat(),
        }
    )


def _failure(task, *, retryable: bool) -> ResultEnvelope:
    return ResultEnvelope.model_validate(
        {
            "task_id": task.task_id,
            "attempt": task.attempt,
            "status": ResultStatus.FAILED.value,
            "summary": "Failed.",
            "error": ErrorInfo(
                code="scripted_failure", message="Scripted failure.", retryable=retryable
            ).model_dump(mode="json"),
            "started_at": NOW.isoformat(),
            "finished_at": (NOW + timedelta(seconds=1)).isoformat(),
        }
    )


class RecordingExecutor:
    name = "recording"

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def execute(self, task, workflow):
        self.calls.append((task.task_id, task.attempt))
        return _success(task)


class FlakyExecutor:
    name = "flaky"

    def __init__(self, failures: int, *, retryable: bool = True) -> None:
        self.failures = failures
        self.retryable = retryable
        self.calls = 0

    async def execute(self, task, workflow):
        self.calls += 1
        if self.calls <= self.failures:
            return _failure(task, retryable=self.retryable)
        return _success(task)


class RaisingExecutor:
    name = "raising"

    async def execute(self, task, workflow):
        raise RuntimeError("executor exploded")


class ContractViolatingExecutor:
    name = "contract-violating"

    async def execute(self, task, workflow):
        return _success(task).model_copy(update={"task_id": "task.other"})


class CancellingExecutor:
    name = "cancelling"

    def __init__(self, orchestrator) -> None:
        self.orchestrator = orchestrator

    async def execute(self, task, workflow):
        self.orchestrator.cancel_workflow(
            workflow.workflow_id,
            reason="cancelled while executor was active",
        )
        return _success(task)


class InterruptingExecutor:
    name = "interrupting"

    async def execute(self, task, workflow):
        raise asyncio.CancelledError


class ValidatingExecutor:
    name = "validating"

    def __init__(self, validations) -> None:
        self.validations = validations

    async def execute(self, task, workflow):
        return _success(task, validations=self.validations)


@pytest.fixture
def store(tmp_path) -> FactoryStore:
    database = Database(tmp_path / "state" / "factory.db")
    database.initialize()
    return FactoryStore(database)


@pytest.fixture
def orchestrator(store) -> Orchestrator:
    return Orchestrator(
        store, executor=DryRunExecutor(), clock=StepClock(), id_factory=SequentialIds()
    )


def test_read_only_workflow_runs_to_completion(orchestrator, store) -> None:
    record = orchestrator.create_workflow(_definition([_task_definition("task.a")]))
    assert record.status is WorkflowStatus.DRAFT
    assert store.get_task("task.a").status is TaskStatus.READY

    report = _run(orchestrator, "wf.demo")

    assert report.status is WorkflowStatus.COMPLETED
    assert report.executed == ("task.a",)
    assert report.blocked == ()
    assert store.get_task("task.a").status is TaskStatus.COMPLETED
    events = [event.event_type for event in store.list_events("wf.demo")]
    assert EventType.WORKFLOW_CREATED in events
    assert EventType.TASK_STARTED in events
    assert EventType.TASK_COMPLETED in events
    assert EventType.WORKFLOW_COMPLETED in events


def test_orchestrator_preserves_task_skill_selection(orchestrator, store) -> None:
    definition = _task_definition("task.skills")
    definition["skills"] = ["tdd-workflow", "python-testing"]
    orchestrator.create_workflow(_definition([definition]))

    task = store.get_task("task.skills").task
    assert task.metadata["skills"] == ["tdd-workflow", "python-testing"]


def test_mutating_workflow_waits_for_approval(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition(
            [
                _task_definition(
                    "task.a", capabilities=(Capability.FILESYSTEM_WRITE,)
                )
            ]
        )
    )

    workflow = store.get_workflow("wf.demo")
    assert workflow.status is WorkflowStatus.AWAITING_APPROVAL
    assert store.get_task("task.a").status is TaskStatus.AWAITING_APPROVAL
    approvals = store.list_approvals(task_id="task.a")
    assert len(approvals) == 1
    assert approvals[0].capability is Capability.FILESYSTEM_WRITE
    assert approvals[0].status is ApprovalStatus.PENDING

    report = _run(orchestrator, "wf.demo")
    assert report.status is WorkflowStatus.AWAITING_APPROVAL
    assert report.executed == ()
    assert store.get_task("task.a").status is TaskStatus.AWAITING_APPROVAL


def test_approval_unlocks_execution(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition(
            [
                _task_definition(
                    "task.a", capabilities=(Capability.FILESYSTEM_WRITE,)
                )
            ]
        )
    )
    approval = store.list_approvals(task_id="task.a")[0]

    decided = orchestrator.decide_approval(
        approval.approval_id, approved=True, decided_by="human", comment="ok"
    )
    assert decided.status is ApprovalStatus.APPROVED
    assert store.get_task("task.a").status is TaskStatus.READY

    report = _run(orchestrator, "wf.demo")
    assert report.status is WorkflowStatus.COMPLETED
    assert store.get_task("task.a").status is TaskStatus.COMPLETED
    # No duplicate approval is created on reconciliation.
    assert len(store.list_approvals(task_id="task.a")) == 1


def test_denied_approval_blocks_and_fails_workflow(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition(
            [
                _task_definition(
                    "task.a", capabilities=(Capability.SHELL_EXECUTE,)
                )
            ]
        )
    )
    approval = store.list_approvals(task_id="task.a")[0]

    orchestrator.decide_approval(
        approval.approval_id, approved=False, decided_by="human", comment="no"
    )

    assert store.get_task("task.a").status is TaskStatus.BLOCKED
    assert store.get_workflow("wf.demo").status is WorkflowStatus.FAILED

    with pytest.raises(StorageError, match="Only pending"):
        orchestrator.decide_approval(
            approval.approval_id, approved=True, decided_by="human"
        )


def test_dependencies_execute_in_order(store) -> None:
    executor = RecordingExecutor()
    orchestrator = Orchestrator(
        store, executor=executor, clock=StepClock(), id_factory=SequentialIds()
    )
    orchestrator.create_workflow(
        _definition(
            [
                _task_definition("task.b", depends_on=("task.a",)),
                _task_definition("task.a"),
            ]
        )
    )

    report = _run(orchestrator, "wf.demo")

    assert report.status is WorkflowStatus.COMPLETED
    assert [task_id for task_id, _ in executor.calls] == ["task.a", "task.b"]
    assert [attempt for _, attempt in executor.calls] == [1, 1]


def test_failed_dependency_blocks_downstream(store) -> None:
    orchestrator = Orchestrator(
        store, executor=FlakyExecutor(99), clock=StepClock(), id_factory=SequentialIds()
    )
    orchestrator.create_workflow(
        _definition(
            [
                _task_definition("task.a", max_attempts=1),
                _task_definition("task.b", depends_on=("task.a",)),
            ]
        )
    )

    report = _run(orchestrator, "wf.demo")

    assert store.get_task("task.a").status is TaskStatus.FAILED
    assert store.get_task("task.b").status is TaskStatus.BLOCKED
    assert "task.b" in report.blocked
    assert report.status is WorkflowStatus.FAILED


def test_retryable_failure_retries_until_success(store) -> None:
    executor = FlakyExecutor(2)
    orchestrator = Orchestrator(
        store, executor=executor, clock=StepClock(), id_factory=SequentialIds()
    )
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))

    report = _run(orchestrator, "wf.demo")

    assert report.status is WorkflowStatus.COMPLETED
    assert executor.calls == 3
    record = store.get_task("task.a")
    assert record.status is TaskStatus.COMPLETED
    assert record.task.attempt == 3
    assert [item.attempt for item in store.list_results("task.a")] == [1, 2, 3]
    retries = [
        event
        for event in store.list_events("wf.demo")
        if event.event_type is EventType.TASK_RETRIED
    ]
    assert len(retries) == 2


def test_retry_budget_is_bounded(store) -> None:
    executor = FlakyExecutor(99)
    orchestrator = Orchestrator(
        store, executor=executor, clock=StepClock(), id_factory=SequentialIds()
    )
    orchestrator.create_workflow(
        _definition([_task_definition("task.a", max_attempts=2)])
    )

    report = _run(orchestrator, "wf.demo")

    assert report.status is WorkflowStatus.FAILED
    assert executor.calls == 2
    record = store.get_task("task.a")
    assert record.status is TaskStatus.FAILED
    assert record.task.attempt == 2
    assert len(store.list_results("task.a")) == 2


def test_non_retryable_failure_fails_immediately(store) -> None:
    executor = FlakyExecutor(1, retryable=False)
    orchestrator = Orchestrator(
        store, executor=executor, clock=StepClock(), id_factory=SequentialIds()
    )
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))

    _run(orchestrator, "wf.demo")

    assert executor.calls == 1
    assert store.get_task("task.a").status is TaskStatus.FAILED


def test_failed_validation_fails_task(store) -> None:
    executor = ValidatingExecutor(
        [("pytest", ValidationStatus.FAILED), ("lint", ValidationStatus.PASSED)]
    )
    orchestrator = Orchestrator(
        store, executor=executor, clock=StepClock(), id_factory=SequentialIds()
    )
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))

    _run(orchestrator, "wf.demo")

    assert store.get_task("task.a").status is TaskStatus.FAILED
    assert store.get_task("task.a").task.metadata["last_error"]["code"] == (
        "validation_failed"
    )


def test_required_validation_must_be_reported(store) -> None:
    orchestrator = Orchestrator(
        store, executor=DryRunExecutor(), clock=StepClock(), id_factory=SequentialIds()
    )
    orchestrator.create_workflow(
        _definition([_task_definition("task.a", require_validation=True)])
    )

    _run(orchestrator, "wf.demo")

    record = store.get_task("task.a")
    assert record.status is TaskStatus.FAILED
    assert "required validation" in record.task.metadata["last_error"]["message"]


def test_required_validation_accepts_passing_outcomes(store) -> None:
    executor = ValidatingExecutor([("pytest", ValidationStatus.PASSED)])
    orchestrator = Orchestrator(
        store, executor=executor, clock=StepClock(), id_factory=SequentialIds()
    )
    orchestrator.create_workflow(
        _definition([_task_definition("task.a", require_validation=True)])
    )

    _run(orchestrator, "wf.demo")

    assert store.get_task("task.a").status is TaskStatus.COMPLETED


def test_contract_violation_is_rejected(store) -> None:
    orchestrator = Orchestrator(
        store,
        executor=ContractViolatingExecutor(),
        clock=StepClock(),
        id_factory=SequentialIds(),
    )
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))

    _run(orchestrator, "wf.demo")

    record = store.get_task("task.a")
    assert record.status is TaskStatus.FAILED
    assert record.task.metadata["last_error"]["code"] == "contract_violation"
    stored = store.get_result("task.a", 1)
    assert stored.error is not None
    assert stored.error.code == "contract_violation"


def test_executor_exception_is_recorded(store) -> None:
    orchestrator = Orchestrator(
        store,
        executor=RaisingExecutor(),
        clock=StepClock(),
        id_factory=SequentialIds(),
    )
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))

    _run(orchestrator, "wf.demo")

    record = store.get_task("task.a")
    assert record.status is TaskStatus.FAILED
    assert record.task.metadata["last_error"]["code"] == "executor_error"
    assert store.get_result("task.a", 1).status is ResultStatus.FAILED


def test_fail_fast_cancels_remaining_tasks(store) -> None:
    orchestrator = Orchestrator(
        store, executor=FlakyExecutor(99), clock=StepClock(), id_factory=SequentialIds()
    )
    orchestrator.create_workflow(
        _definition(
            [
                _task_definition("task.a", max_attempts=1),
                _task_definition("task.b", depends_on=("task.a",)),
            ],
            fail_fast=True,
        )
    )

    report = _run(orchestrator, "wf.demo")

    assert store.get_task("task.a").status is TaskStatus.FAILED
    assert store.get_task("task.b").status is TaskStatus.CANCELLED
    assert report.status is WorkflowStatus.FAILED


def test_review_gate_requires_a_human(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition([_task_definition("task.a", requires_review=True)])
    )

    report = _run(orchestrator, "wf.demo")

    assert report.status is WorkflowStatus.RUNNING
    assert store.get_task("task.a").status is TaskStatus.REVIEWING
    assert report.waiting == ("task.a",)

    task = orchestrator.submit_review(
        "task.a", approved=True, reviewer="human", comment="looks good"
    )
    assert task.status is TaskStatus.COMPLETED
    assert store.get_workflow("wf.demo").status is WorkflowStatus.COMPLETED


def test_review_rejection_fails_task(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition([_task_definition("task.a", requires_review=True)])
    )
    _run(orchestrator, "wf.demo")

    task = orchestrator.submit_review(
        "task.a", approved=False, reviewer="human", comment="not acceptable"
    )

    assert task.status is TaskStatus.FAILED
    assert store.get_workflow("wf.demo").status is WorkflowStatus.FAILED
    with pytest.raises(StateTransitionError):
        orchestrator.submit_review("task.a", approved=True, reviewer="human")


def test_worktree_task_waits_for_merge(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition([_task_definition("task.a", isolation="worktree")])
    )

    report = _run(orchestrator, "wf.demo")

    assert report.status is WorkflowStatus.RUNNING
    assert store.get_task("task.a").status is TaskStatus.AWAITING_MERGE

    task = orchestrator.submit_merge(
        "task.a", merged=True, actor="human", comment="merged"
    )
    assert task.status is TaskStatus.COMPLETED
    assert store.get_workflow("wf.demo").status is WorkflowStatus.COMPLETED


def test_merge_rejection_fails_task(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition([_task_definition("task.a", isolation="worktree")])
    )
    _run(orchestrator, "wf.demo")

    task = orchestrator.submit_merge(
        "task.a", merged=False, actor="human", comment="conflict"
    )

    assert task.status is TaskStatus.FAILED
    with pytest.raises(StateTransitionError):
        orchestrator.submit_merge("task.a", merged=True, actor="human")


def test_cancellation_during_executor_ignores_late_result(store) -> None:
    orchestrator = Orchestrator(
        store,
        executor=CancellingExecutor(None),
        clock=StepClock(),
        id_factory=SequentialIds(),
    )
    orchestrator.executor.orchestrator = orchestrator
    orchestrator.create_workflow(
        _definition([_task_definition("task.a")])
    )

    report = _run(orchestrator, "wf.demo")

    assert report.status is WorkflowStatus.CANCELLED
    assert store.get_task("task.a").status is TaskStatus.CANCELLED
    assert store.list_results("task.a") == ()


def test_interrupted_execution_is_recoverable_without_duplicate_results(store) -> None:
    orchestrator = Orchestrator(
        store,
        executor=InterruptingExecutor(),
        clock=StepClock(),
        id_factory=SequentialIds(),
    )
    orchestrator.create_workflow(
        _definition([_task_definition("task.a", max_attempts=2)])
    )

    with pytest.raises(asyncio.CancelledError):
        _run(orchestrator, "wf.demo")

    interrupted = store.get_task("task.a")
    assert interrupted.status is TaskStatus.RUNNING
    assert interrupted.task.attempt == 1
    assert store.get_workflow("wf.demo").status is WorkflowStatus.RUNNING
    assert store.list_results("task.a") == ()

    recovery = orchestrator.recover_workflow("wf.demo")

    assert recovery.requeued == ("task.a",)
    assert recovery.status is WorkflowStatus.RUNNING
    assert store.get_task("task.a").status is TaskStatus.READY

    executor = RecordingExecutor()
    orchestrator.executor = executor
    report = _run(orchestrator, "wf.demo")

    assert report.status is WorkflowStatus.COMPLETED
    assert executor.calls == [("task.a", 2)]
    assert [result.attempt for result in store.list_results("task.a")] == [2]


def test_cancellation_stops_the_workflow(orchestrator, store) -> None:
    orchestrator.create_workflow(
        _definition([_task_definition("task.a"), _task_definition("task.b")])
    )

    status = orchestrator.cancel_workflow("wf.demo", reason="user request")

    assert status is WorkflowStatus.CANCELLED
    assert store.get_workflow("wf.demo").status is WorkflowStatus.CANCELLED
    assert store.get_task("task.a").status is TaskStatus.CANCELLED
    assert store.get_task("task.b").status is TaskStatus.CANCELLED

    report = _run(orchestrator, "wf.demo")
    assert report.executed == ()
    assert report.status is WorkflowStatus.CANCELLED
    assert orchestrator.cancel_workflow("wf.demo", reason="again") is (
        WorkflowStatus.CANCELLED
    )


def test_max_steps_is_enforced(orchestrator) -> None:
    orchestrator.create_workflow(
        _definition([_task_definition("task.a"), _task_definition("task.b")])
    )

    with pytest.raises(ExecutionError, match="maximum scheduler steps"):
        _run(orchestrator, "wf.demo", max_steps=1)


def test_naive_clock_is_rejected(store) -> None:
    orchestrator = Orchestrator(
        store, executor=DryRunExecutor(), clock=lambda: datetime(2026, 1, 1)
    )
    with pytest.raises(ExecutionError, match="aware datetime"):
        orchestrator.create_workflow(_definition([_task_definition("task.a")]))


def test_duplicate_workflow_is_rejected(orchestrator) -> None:
    definition = _definition([_task_definition("task.a")])
    orchestrator.create_workflow(definition)
    with pytest.raises(StorageError, match="already exists"):
        orchestrator.create_workflow(definition)


def test_reports_are_serializable(orchestrator) -> None:
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))
    report = _run(orchestrator, "wf.demo")
    payload = report.to_dict()
    assert payload["workflow_id"] == "wf.demo"
    assert payload["status"] == "completed"
    assert payload["executed"] == ["task.a"]


class FixedStatusExecutor:
    name = "fixed-status"

    def __init__(self, status: ResultStatus, summary: str = "Fixed status.") -> None:
        self.status = status
        self.summary = summary

    async def execute(self, task, workflow):
        return ResultEnvelope.model_validate(
            {
                "task_id": task.task_id,
                "attempt": task.attempt,
                "status": self.status.value,
                "summary": self.summary,
                "started_at": NOW.isoformat(),
                "finished_at": (NOW + timedelta(seconds=1)).isoformat(),
            }
        )


class WrongAttemptExecutor:
    name = "wrong-attempt"

    async def execute(self, task, workflow):
        result = _success(task)
        return result.model_copy(update={"attempt": task.attempt + 1})


def test_executor_blocked_status_blocks_task(store) -> None:
    orchestrator = Orchestrator(
        store,
        executor=FixedStatusExecutor(ResultStatus.BLOCKED, "Missing credentials."),
        clock=StepClock(),
        id_factory=SequentialIds(),
    )
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))

    _run(orchestrator, "wf.demo")

    record = store.get_task("task.a")
    assert record.status is TaskStatus.BLOCKED
    assert record.task.metadata["last_error"]["code"] == "executor_blocked"
    assert store.get_workflow("wf.demo").status is WorkflowStatus.FAILED


def test_executor_cancelled_status_cancels_task(store) -> None:
    orchestrator = Orchestrator(
        store,
        executor=FixedStatusExecutor(ResultStatus.CANCELLED, "Stopped by executor."),
        clock=StepClock(),
        id_factory=SequentialIds(),
    )
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))

    _run(orchestrator, "wf.demo")

    assert store.get_task("task.a").status is TaskStatus.CANCELLED
    assert store.get_workflow("wf.demo").status is WorkflowStatus.CANCELLED


def test_result_for_another_attempt_is_rejected(store) -> None:
    orchestrator = Orchestrator(
        store,
        executor=WrongAttemptExecutor(),
        clock=StepClock(),
        id_factory=SequentialIds(),
    )
    orchestrator.create_workflow(_definition([_task_definition("task.a")]))

    _run(orchestrator, "wf.demo")

    record = store.get_task("task.a")
    assert record.status is TaskStatus.FAILED
    assert record.task.metadata["last_error"]["code"] == "contract_violation"


def test_required_validation_rejects_skipped_outcome(store) -> None:
    executor = ValidatingExecutor([("pytest", ValidationStatus.SKIPPED)])
    orchestrator = Orchestrator(
        store, executor=executor, clock=StepClock(), id_factory=SequentialIds()
    )
    orchestrator.create_workflow(
        _definition([_task_definition("task.a", require_validation=True)])
    )

    _run(orchestrator, "wf.demo")

    record = store.get_task("task.a")
    assert record.status is TaskStatus.FAILED
    assert "required validation was skipped" in record.task.metadata["last_error"]["message"]


def test_exhausted_attempt_budget_before_execution_fails_task(store) -> None:
    definition = _definition([_task_definition("task.a")])
    store.insert_workflow(definition, status=WorkflowStatus.RUNNING, created_at=NOW)
    store.insert_task(
        TaskEnvelope.model_validate(
            {
                "task_id": "task.a",
                "workflow_id": "wf.demo",
                "title": "task.a",
                "description": "Already out of budget.",
                "role": "coder",
                "status": TaskStatus.READY.value,
                "attempt": 3,
                "max_attempts": 3,
                "created_at": NOW.isoformat(),
                "updated_at": NOW.isoformat(),
            }
        )
    )
    orchestrator = Orchestrator(
        store, executor=DryRunExecutor(), clock=StepClock(), id_factory=SequentialIds()
    )

    _run(orchestrator, "wf.demo")

    record = store.get_task("task.a")
    assert record.status is TaskStatus.FAILED
    assert record.task.metadata["last_error"]["code"] == "attempts_exhausted"
    assert store.list_results("task.a") == ()


def test_stalled_workflow_raises(store) -> None:
    definition = _definition([_task_definition("task.a")])
    store.insert_workflow(definition, status=WorkflowStatus.RUNNING, created_at=NOW)
    store.insert_task(
        TaskEnvelope.model_validate(
            {
                "task_id": "task.a",
                "workflow_id": "wf.demo",
                "title": "task.a",
                "description": "Draft task cannot run.",
                "role": "coder",
                "status": TaskStatus.DRAFT.value,
                "created_at": NOW.isoformat(),
                "updated_at": NOW.isoformat(),
            }
        )
    )
    orchestrator = Orchestrator(
        store, executor=DryRunExecutor(), clock=StepClock(), id_factory=SequentialIds()
    )

    with pytest.raises(ExecutionError, match="stalled"):
        _run(orchestrator, "wf.demo")


def test_ready_task_gains_an_approval_requirement(store) -> None:
    definition = _definition([_task_definition("task.a")])
    store.insert_workflow(definition, status=WorkflowStatus.DRAFT, created_at=NOW)
    store.insert_task(
        TaskEnvelope.model_validate(
            {
                "task_id": "task.a",
                "workflow_id": "wf.demo",
                "title": "task.a",
                "description": "Write access appears later.",
                "role": "coder",
                "status": TaskStatus.READY.value,
                "capabilities": [Capability.FILESYSTEM_WRITE.value],
                "created_at": NOW.isoformat(),
                "updated_at": NOW.isoformat(),
            }
        )
    )
    orchestrator = Orchestrator(
        store, executor=DryRunExecutor(), clock=StepClock(), id_factory=SequentialIds()
    )

    report = _run(orchestrator, "wf.demo")

    assert report.executed == ()
    assert store.get_task("task.a").status is TaskStatus.AWAITING_APPROVAL
    assert store.get_workflow("wf.demo").status is WorkflowStatus.AWAITING_APPROVAL
    assert len(store.list_approvals(task_id="task.a")) == 1


def test_expired_approval_blocks_the_task(store) -> None:
    definition = _definition([_task_definition("task.a")])
    store.insert_workflow(definition, status=WorkflowStatus.RUNNING, created_at=NOW)
    store.insert_task(
        TaskEnvelope.model_validate(
            {
                "task_id": "task.a",
                "workflow_id": "wf.demo",
                "title": "task.a",
                "description": "Approval has expired.",
                "role": "coder",
                "status": TaskStatus.READY.value,
                "capabilities": [Capability.FILESYSTEM_WRITE.value],
                "created_at": NOW.isoformat(),
                "updated_at": NOW.isoformat(),
            }
        )
    )
    expired_at = NOW - timedelta(seconds=1)
    approval = ApprovalRequest.model_validate(
        {
            "approval_id": "apr.expired",
            "workflow_id": "wf.demo",
            "task_id": "task.a",
            "kind": "capability",
            "status": "pending",
            "requested_by": "factory.policy",
            "reason": "Needs approval.",
            "capability": Capability.FILESYSTEM_WRITE.value,
            "created_at": (NOW - timedelta(minutes=1)).isoformat(),
            "expires_at": expired_at.isoformat(),
        }
    )
    store.insert_approval(approval)
    orchestrator = Orchestrator(
        store, executor=DryRunExecutor(), clock=StepClock(), id_factory=SequentialIds()
    )

    _run(orchestrator, "wf.demo")

    assert store.get_approval("apr.expired").status is ApprovalStatus.EXPIRED
    assert store.get_task("task.a").status is TaskStatus.BLOCKED
    assert store.get_workflow("wf.demo").status is WorkflowStatus.FAILED
    assert any(
        event.event_type is EventType.APPROVAL_DECIDED
        and event.payload["approval_id"] == "apr.expired"
        for event in store.list_events("wf.demo")
    )
