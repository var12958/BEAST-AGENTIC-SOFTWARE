"""Durable workflow orchestration.

The orchestrator is the only component allowed to move persisted work through
the task state machine. It is deliberately sequential in Phase 2: one task at a
time, with no worktree or model execution yet. All externally visible effects
are persisted before the next scheduling decision is made.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from factory.agents.handoff import build_handoff, read_handoffs
from factory.domain.executor import DryRunExecutor, TaskExecutor
from factory.domain.policy import ApprovalPolicy
from factory.domain.scheduler import (
    BlockedTask,
    has_human_gate,
    has_pending_approval,
    plan,
    workflow_outcome,
)
from factory.domain.transitions import (
    ensure_workflow_transition,
    transition_task,
)
from factory.errors import ExecutionError, StateTransitionError
from factory.logging import get_logger
from factory.schemas.approval import ApprovalRequest
from factory.schemas.enums import (
    ApprovalStatus,
    EventType,
    IsolationMode,
    ResultStatus,
    TaskStatus,
    ValidationStatus,
    WorkflowStatus,
)
from factory.schemas.handoff import HandoffEnvelope
from factory.schemas.result import ErrorInfo, ResultEnvelope
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import TaskDefinition, WorkflowDefinition
from factory.storage.store import FactoryStore, TaskRecord, WorkflowRecord

logger = get_logger("orchestrator")

Clock = Callable[[], datetime]
IdFactory = Callable[[str], str]


@dataclass(frozen=True, slots=True)
class RunReport:
    workflow_id: str
    status: WorkflowStatus
    executed: tuple[str, ...]
    blocked: tuple[str, ...]
    waiting: tuple[str, ...]
    steps: int
    events: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "status": self.status.value,
            "executed": list(self.executed),
            "blocked": list(self.blocked),
            "waiting": list(self.waiting),
            "steps": self.steps,
            "events": self.events,
        }


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    workflow_id: str
    requeued: tuple[str, ...]
    failed: tuple[str, ...]
    events: int
    status: WorkflowStatus

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "requeued": list(self.requeued),
            "failed": list(self.failed),
            "events": self.events,
            "status": self.status.value,
        }


class Orchestrator:
    def __init__(
        self,
        store: FactoryStore,
        executor: TaskExecutor | None = None,
        *,
        policy: ApprovalPolicy | None = None,
        clock: Clock | None = None,
        id_factory: IdFactory | None = None,
    ) -> None:
        self.store = store
        self.executor: TaskExecutor = executor or DryRunExecutor()
        self.policy = policy or ApprovalPolicy()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._id_factory = id_factory or (lambda prefix: f"{prefix}-{uuid.uuid4().hex}")

    # -------------------------------------------------------------- creation
    def create_workflow(
        self,
        definition: WorkflowDefinition,
        *,
        now: datetime | None = None,
    ) -> WorkflowRecord:
        timestamp = now or self._now()
        tasks = [
            self._task_from_definition(definition, item, timestamp)
            for item in definition.tasks
        ]
        needs_approval = any(self.policy.requires_approval(task) for task in tasks)
        workflow_status = (
            WorkflowStatus.AWAITING_APPROVAL if needs_approval else WorkflowStatus.DRAFT
        )

        with self.store.transaction() as connection:
            self.store.insert_workflow(
                definition,
                status=workflow_status,
                created_at=timestamp,
                connection=connection,
            )
            self.store.append_event(
                workflow_id=definition.workflow_id,
                event_type=EventType.WORKFLOW_CREATED,
                timestamp=timestamp,
                payload={
                    "name": definition.name,
                    "task_count": len(tasks),
                    "status": workflow_status.value,
                },
                connection=connection,
            )
            for task in tasks:
                self.store.insert_task(task, connection=connection)
                self.store.append_event(
                    workflow_id=definition.workflow_id,
                    task_id=task.task_id,
                    event_type=EventType.TASK_CREATED,
                    timestamp=timestamp,
                    payload={
                        "role": task.role,
                        "status": task.status.value,
                        "capabilities": [item.value for item in task.capabilities],
                    },
                    connection=connection,
                )
                self._ensure_approvals(
                    task, (), timestamp=timestamp, connection=connection
                )
        return self.store.get_workflow(definition.workflow_id)

    def _task_from_definition(
        self,
        workflow: WorkflowDefinition,
        definition: TaskDefinition,
        now: datetime,
    ) -> TaskEnvelope:
        metadata: dict[str, Any] = {}
        if definition.requires_review:
            metadata["requires_review"] = True
        if definition.require_validation:
            metadata["require_validation"] = True
        if definition.skills:
            metadata["skills"] = list(definition.skills)
        workspace = None
        if definition.isolation is not IsolationMode.SHARED:
            workspace = {
                "workspace_id": f"ws-{definition.task_id}",
                "isolation": definition.isolation.value,
            }
        task = TaskEnvelope.model_validate(
            {
                "task_id": definition.task_id,
                "workflow_id": workflow.workflow_id,
                "title": definition.title,
                "description": definition.description,
                "role": definition.role,
                "status": TaskStatus.DRAFT.value,
                "depends_on": list(definition.depends_on),
                "capabilities": [item.value for item in definition.capabilities],
                "model_role": definition.model_role,
                "workspace": workspace,
                "max_attempts": definition.max_attempts,
                "attempt": 0,
                "timeout_seconds": definition.timeout_seconds,
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "metadata": metadata,
            }
        )
        target = (
            TaskStatus.AWAITING_APPROVAL
            if self.policy.requires_approval(task)
            else TaskStatus.READY
        )
        return transition_task(task, target, now=now)

    # --------------------------------------------------------------- execution
    async def run_workflow(
        self, workflow_id: str, *, max_steps: int = 10_000
    ) -> RunReport:
        workflow = self.store.get_workflow(workflow_id)
        initial_events = len(self.store.list_events(workflow_id))
        executed: list[str] = []
        blocked: list[str] = []
        steps = 0

        while steps < max_steps:
            steps += 1
            workflow = self.store.get_workflow(workflow_id)
            if _workflow_terminal(workflow.status):
                break

            records = self.store.list_tasks(workflow_id)
            if self._reconcile(workflow, records):
                continue

            workflow = self.store.get_workflow(workflow_id)
            if _workflow_terminal(workflow.status):
                break
            if workflow.status is not WorkflowStatus.RUNNING:
                break

            records = self.store.list_tasks(workflow_id)
            if workflow.definition.fail_fast and _has_terminal_failure(records):
                self._cancel_remaining(
                    records, reason="fail_fast after a terminal task failure"
                )
                self.finalize_workflow(workflow_id)
                break

            schedule = plan(
                [record.task for record in records],
                max_parallel=workflow.definition.max_parallel,
                order=workflow.definition.topological_order(),
            )
            if schedule.blocked:
                for item in schedule.blocked:
                    record = self.store.get_task(item.task_id)
                    if _task_terminal(record.status):
                        continue
                    self._transition_task(
                        record,
                        TaskStatus.BLOCKED,
                        EventType.TASK_STATE_CHANGED,
                        {"reason": item.reason},
                        metadata={"last_error": {"code": "dependency_failed", "message": item.reason}},
                    )
                    blocked.append(item.task_id)
                continue

            if schedule.ready:
                ready_records = []
                for task_id in schedule.ready:
                    record = self.store.get_task(task_id)
                    if record.status is TaskStatus.READY:
                        ready_records.append(record)
                if len(ready_records) > 1 and all(
                    _isolated_for_parallel(record.task) for record in ready_records
                ):
                    # Only worktree-isolated tasks may share a scheduling round.
                    # Shared-workspace tasks stay sequential to avoid two writers
                    # touching the same files at once.
                    await asyncio.gather(
                        *(
                            self._execute_task(record, workflow)
                            for record in ready_records
                        )
                    )
                else:
                    for record in ready_records:
                        await self._execute_task(record, workflow)
                executed.extend(record.task_id for record in ready_records)
                continue

            if has_human_gate(records) or has_pending_approval(records):
                break

            outcome = workflow_outcome(records)
            if outcome is not None:
                self.finalize_workflow(workflow_id)
                break

            raise ExecutionError(
                "Workflow is stalled with no runnable or waiting task.",
                context={
                    "workflow_id": workflow_id,
                    "statuses": {record.task_id: record.status.value for record in records},
                },
            )
        else:
            raise ExecutionError(
                "Workflow exceeded the maximum scheduler steps.",
                context={"workflow_id": workflow_id, "max_steps": max_steps},
            )

        final = self.store.get_workflow(workflow_id)
        final_events = len(self.store.list_events(workflow_id))
        return RunReport(
            workflow_id=workflow_id,
            status=final.status,
            executed=tuple(executed),
            blocked=tuple(blocked),
            waiting=tuple(
                record.task_id
                for record in self.store.list_tasks(workflow_id)
                if not _task_terminal(record.status)
            ),
            steps=steps,
            events=final_events - initial_events,
        )

    async def _execute_task(
        self, record: TaskRecord, workflow: WorkflowRecord
    ) -> None:
        started = self._now()
        attempt = record.task.attempt + 1
        if attempt > record.task.max_attempts:
            self._transition_task(
                record,
                TaskStatus.FAILED,
                EventType.TASK_FAILED,
                {"reason": "attempt budget exhausted"},
                metadata={
                    "last_error": {
                        "code": "attempts_exhausted",
                        "message": "The task exhausted its retry budget before execution.",
                    }
                },
            )
            return

        running = TaskEnvelope.model_validate(
            {
                **record.task.model_dump(mode="json"),
                "status": TaskStatus.RUNNING.value,
                "attempt": attempt,
                "updated_at": started.isoformat(),
            }
        )
        with self.store.transaction() as connection:
            updated = self.store.update_task(
                running, expected_version=record.version, connection=connection
            )
            self.store.append_event(
                workflow_id=workflow.workflow_id,
                task_id=running.task_id,
                event_type=EventType.TASK_STARTED,
                timestamp=started,
                payload={
                    "attempt": attempt,
                    "executor": getattr(self.executor, "name", type(self.executor).__name__),
                },
                connection=connection,
            )
        record = updated

        try:
            result = await self.executor.execute(running, workflow.definition)
            violation = _result_violation(running, result)
            if violation is not None:
                logger.error(
                    "Executor result violated the task contract.",
                    extra={"task_id": running.task_id, "violation": violation},
                )
                result = _failure_result(
                    running,
                    ErrorInfo(
                        code="contract_violation",
                        message="The executor returned a result for another task or attempt.",
                        retryable=False,
                        details={"violation": violation},
                    ),
                    started=started,
                    finished=self._now(),
                )
        except Exception as exc:  # handled and recorded; never swallowed
            logger.error(
                "Executor raised an exception.",
                extra={"task_id": running.task_id, "error_type": type(exc).__name__},
            )
            result = _failure_result(
                running,
                ErrorInfo(
                    code="executor_error",
                    message="The task executor raised an exception.",
                    retryable=isinstance(exc, (TimeoutError, ConnectionError)),
                    details={"error_type": type(exc).__name__},
                ),
                started=started,
                finished=self._now(),
            )

        finished = self._now()
        current = self.store.get_task(running.task_id)
        if _task_terminal(current.status) or current.status is TaskStatus.CANCELLED:
            logger.info(
                "Ignoring executor result for a task cancelled during execution.",
                extra={"task_id": running.task_id},
            )
            return
        self.store.save_result(
            result, workflow_id=workflow.workflow_id, created_at=finished
        )
        self._apply_result(record, result)

    def _apply_result(self, record: TaskRecord, result: ResultEnvelope) -> None:
        task = record.task
        if result.status is ResultStatus.FAILED:
            error = result.error
            retryable = bool(error and error.retryable and task.attempt < task.max_attempts)
            error_payload = (
                error.model_dump(mode="json")
                if error is not None
                else {"code": "unknown_failure", "message": "The task failed."}
            )
            if retryable:
                self._transition_task(
                    record,
                    TaskStatus.READY,
                    EventType.TASK_RETRIED,
                    {"attempt": task.attempt, "error": error_payload},
                )
            else:
                self._transition_task(
                    record,
                    TaskStatus.FAILED,
                    EventType.TASK_FAILED,
                    {"attempt": task.attempt, "error": error_payload},
                    metadata={"last_error": error_payload},
                )
            return

        if result.status is ResultStatus.BLOCKED:
            self._transition_task(
                record,
                TaskStatus.BLOCKED,
                EventType.TASK_STATE_CHANGED,
                {"reason": result.summary},
                metadata={
                    "last_error": {
                        "code": "executor_blocked",
                        "message": result.summary,
                    }
                },
            )
            return

        if result.status is ResultStatus.CANCELLED:
            self._transition_task(
                record,
                TaskStatus.CANCELLED,
                EventType.TASK_STATE_CHANGED,
                {"reason": result.summary},
            )
            return

        failure = _validation_failure(task, result)
        validating = self._transition_task(
            record,
            TaskStatus.VALIDATING,
            EventType.VALIDATION_COMPLETED,
            {
                "status": "failed" if failure else "passed",
                "validations": [
                    {"name": item.name, "status": item.status.value}
                    for item in result.validations
                ],
            },
        )
        if failure is not None:
            self._transition_task(
                validating,
                TaskStatus.FAILED,
                EventType.TASK_FAILED,
                {"reason": failure},
                metadata={
                    "last_error": {
                        "code": "validation_failed",
                        "message": failure,
                    }
                },
            )
            return

        if bool(task.metadata.get("requires_review", False)):
            self._transition_task(
                validating,
                TaskStatus.REVIEWING,
                EventType.TASK_STATE_CHANGED,
                {"reason": "review required"},
            )
            return

        if (
            task.workspace is not None
            and task.workspace.isolation is IsolationMode.WORKTREE
        ):
            self._transition_task(
                validating,
                TaskStatus.AWAITING_MERGE,
                EventType.TASK_STATE_CHANGED,
                {"reason": "worktree merge required"},
            )
            return

        completed = self._transition_task(
            validating,
            TaskStatus.COMPLETED,
            EventType.TASK_COMPLETED,
            {"summary": result.summary},
            clear_error=True,
        )
        self._emit_handoffs(completed.task, result)

    # ---------------------------------------------------------- approvals/review
    def decide_approval(
        self,
        approval_id: str,
        *,
        approved: bool,
        decided_by: str,
        comment: str = "",
        now: datetime | None = None,
    ) -> ApprovalRequest:
        timestamp = now or self._now()
        current = self.store.get_approval(approval_id)
        with self.store.transaction() as connection:
            decided = self.store.decide_approval(
                approval_id,
                status=(
                    ApprovalStatus.APPROVED if approved else ApprovalStatus.DENIED
                ),
                decided_by=decided_by,
                decided_at=timestamp,
                connection=connection,
            )
            self.store.append_event(
                workflow_id=decided.workflow_id,
                task_id=decided.task_id,
                event_type=EventType.APPROVAL_DECIDED,
                timestamp=timestamp,
                payload={
                    "approval_id": approval_id,
                    "status": decided.status.value,
                    "capability": (
                        decided.capability.value if decided.capability else None
                    ),
                    "decided_by": decided_by,
                    "comment": comment,
                },
                connection=connection,
            )
        if current.status is ApprovalStatus.PENDING:
            self._sync_task_approval_state(decided.task_id, timestamp)
            self.finalize_workflow(decided.workflow_id, now=timestamp)
        return decided

    def submit_review(
        self,
        task_id: str,
        *,
        approved: bool,
        reviewer: str,
        comment: str = "",
        now: datetime | None = None,
    ) -> TaskEnvelope:
        timestamp = now or self._now()
        record = self.store.get_task(task_id)
        if record.status is not TaskStatus.REVIEWING:
            raise StateTransitionError(
                "Only a task in review can receive a review decision.",
                context={"task_id": task_id, "status": record.status.value},
            )
        if approved:
            target = (
                TaskStatus.AWAITING_MERGE
                if record.task.workspace is not None
                and record.task.workspace.isolation is IsolationMode.WORKTREE
                else TaskStatus.COMPLETED
            )
            metadata: dict[str, Any] = {}
            clear_error = True
        else:
            target = TaskStatus.FAILED
            metadata = {
                "last_error": {
                    "code": "review_rejected",
                    "message": comment or "Review rejected.",
                }
            }
            clear_error = False
        updated = self._transition_task(
            record,
            target,
            EventType.REVIEW_COMPLETED,
            {"approved": approved, "reviewer": reviewer, "comment": comment},
            metadata=metadata,
            clear_error=clear_error,
            now=timestamp,
        )
        self.finalize_workflow(record.task.workflow_id, now=timestamp)
        return updated.task

    def submit_merge(
        self,
        task_id: str,
        *,
        merged: bool,
        actor: str,
        comment: str = "",
        now: datetime | None = None,
    ) -> TaskEnvelope:
        timestamp = now or self._now()
        record = self.store.get_task(task_id)
        if record.status is not TaskStatus.AWAITING_MERGE:
            raise StateTransitionError(
                "Only a task awaiting merge can receive a merge decision.",
                context={"task_id": task_id, "status": record.status.value},
            )
        if merged:
            target = TaskStatus.COMPLETED
            metadata: dict[str, Any] = {}
            clear_error = True
        else:
            target = TaskStatus.FAILED
            metadata = {
                "last_error": {
                    "code": "merge_failed",
                    "message": comment or "Merge was not completed.",
                }
            }
            clear_error = False
        updated = self._transition_task(
            record,
            target,
            EventType.MERGE_COMPLETED,
            {"merged": merged, "actor": actor, "comment": comment},
            metadata=metadata,
            clear_error=clear_error,
            now=timestamp,
        )
        self.finalize_workflow(record.task.workflow_id, now=timestamp)
        return updated.task

    # --------------------------------------------------------------- recovery
    def recover_workflow(
        self, workflow_id: str, *, now: datetime | None = None
    ) -> RecoveryReport:
        timestamp = now or self._now()
        workflow = self.store.get_workflow(workflow_id)
        if _workflow_terminal(workflow.status):
            return RecoveryReport(
                workflow_id=workflow_id,
                requeued=(),
                failed=(),
                events=0,
                status=workflow.status,
            )
        initial_events = len(self.store.list_events(workflow_id))

        requeued: list[str] = []
        failed: list[str] = []
        for record in self.store.list_tasks(workflow_id):
            if record.status not in {TaskStatus.RUNNING, TaskStatus.VALIDATING}:
                continue
            if record.task.attempt < record.task.max_attempts:
                self._transition_task(
                    record,
                    TaskStatus.READY,
                    EventType.RECOVERY_PERFORMED,
                    {
                        "action": "requeued",
                        "previous_status": record.status.value,
                        "attempt": record.task.attempt,
                    },
                    now=timestamp,
                )
                requeued.append(record.task_id)
            else:
                self._transition_task(
                    record,
                    TaskStatus.FAILED,
                    EventType.RECOVERY_PERFORMED,
                    {
                        "action": "failed",
                        "previous_status": record.status.value,
                        "attempt": record.task.attempt,
                    },
                    metadata={
                        "last_error": {
                            "code": "interrupted",
                            "message": "Execution was interrupted and no retries remained.",
                        }
                    },
                    now=timestamp,
                )
                failed.append(record.task_id)

        if requeued or failed:
            with self.store.transaction() as connection:
                self.store.append_event(
                    workflow_id=workflow_id,
                    event_type=EventType.RECOVERY_PERFORMED,
                    timestamp=timestamp,
                    payload={
                        "requeued": requeued,
                        "failed": failed,
                    },
                    connection=connection,
                )
        while True:
            records = self.store.list_tasks(workflow_id)
            schedule = plan(
                [record.task for record in records],
                max_parallel=workflow.definition.max_parallel,
                order=workflow.definition.topological_order(),
            )
            blocked = [
                item
                for item in schedule.blocked
                if not _task_terminal(self.store.get_task(item.task_id).status)
            ]
            if not blocked:
                break
            for item in blocked:
                record = self.store.get_task(item.task_id)
                self._transition_task(
                    record,
                    TaskStatus.BLOCKED,
                    EventType.TASK_STATE_CHANGED,
                    {"reason": item.reason},
                    metadata={
                        "last_error": {
                            "code": "dependency_failed",
                            "message": item.reason,
                        }
                    },
                    now=timestamp,
                )
        self.finalize_workflow(workflow_id, now=timestamp)
        return RecoveryReport(
            workflow_id=workflow_id,
            requeued=tuple(requeued),
            failed=tuple(failed),
            events=len(self.store.list_events(workflow_id)) - initial_events,
            status=self.store.get_workflow(workflow_id).status,
        )

    def recover_all(self, *, now: datetime | None = None) -> tuple[RecoveryReport, ...]:
        reports = []
        for workflow in self.store.list_workflows():
            if not _workflow_terminal(workflow.status):
                reports.append(self.recover_workflow(workflow.workflow_id, now=now))
        return tuple(reports)

    def cancel_workflow(
        self, workflow_id: str, *, reason: str, now: datetime | None = None
    ) -> WorkflowStatus:
        timestamp = now or self._now()
        workflow = self.store.get_workflow(workflow_id)
        if _workflow_terminal(workflow.status):
            return workflow.status
        for record in self.store.list_tasks(workflow_id):
            if _task_terminal(record.status):
                continue
            self._transition_task(
                record,
                TaskStatus.CANCELLED,
                EventType.TASK_STATE_CHANGED,
                {"reason": f"workflow cancelled: {reason}"},
                now=timestamp,
            )
        with self.store.transaction() as connection:
            ensure_workflow_transition(workflow.status, WorkflowStatus.CANCELLED)
            self.store.update_workflow_status(
                workflow_id,
                WorkflowStatus.CANCELLED,
                updated_at=timestamp,
                expected_status=workflow.status,
                connection=connection,
            )
            self.store.append_event(
                workflow_id=workflow_id,
                event_type=EventType.WORKFLOW_CANCELLED,
                timestamp=timestamp,
                payload={"reason": reason},
                connection=connection,
            )
        return WorkflowStatus.CANCELLED

    def finalize_workflow(
        self, workflow_id: str, *, now: datetime | None = None
    ) -> WorkflowStatus | None:
        timestamp = now or self._now()
        workflow = self.store.get_workflow(workflow_id)
        if _workflow_terminal(workflow.status):
            return workflow.status
        records = self.store.list_tasks(workflow_id)
        if has_human_gate([record.task for record in records]) or has_pending_approval(
            [record.task for record in records]
        ):
            return None
        outcome = workflow_outcome([record.task for record in records])
        if outcome is None:
            return None
        ensure_workflow_transition(workflow.status, outcome)
        event_type = {
            WorkflowStatus.COMPLETED: EventType.WORKFLOW_COMPLETED,
            WorkflowStatus.FAILED: EventType.WORKFLOW_FAILED,
            WorkflowStatus.CANCELLED: EventType.WORKFLOW_CANCELLED,
        }[outcome]
        with self.store.transaction() as connection:
            self.store.update_workflow_status(
                workflow_id,
                outcome,
                updated_at=timestamp,
                expected_status=workflow.status,
                connection=connection,
            )
            self.store.append_event(
                workflow_id=workflow_id,
                event_type=event_type,
                timestamp=timestamp,
                payload={
                    "status": outcome.value,
                    "tasks": {
                        record.task_id: record.status.value for record in records
                    },
                },
                connection=connection,
            )
        return outcome

    # ------------------------------------------------------------- internals
    def _reconcile(
        self, workflow: WorkflowRecord, records: Sequence[TaskRecord]
    ) -> bool:
        timestamp = self._now()
        changed = False

        for record in records:
            if record.status not in {TaskStatus.AWAITING_APPROVAL, TaskStatus.READY}:
                continue
            if not self.policy.requires_approval(record.task):
                if record.status is TaskStatus.AWAITING_APPROVAL:
                    self._transition_task(
                        record,
                        TaskStatus.READY,
                        EventType.TASK_STATE_CHANGED,
                        {"reason": "no approval required"},
                        now=timestamp,
                    )
                    changed = True
                continue

            approvals = self.store.list_approvals(task_id=record.task_id)
            expired = self._expire_approvals(approvals, timestamp)
            if expired:
                approvals = self.store.list_approvals(task_id=record.task_id)
                changed = True

            created = self._ensure_approvals(
                record.task, approvals, timestamp=timestamp
            )
            if created:
                approvals = self.store.list_approvals(task_id=record.task_id)
                changed = True

            if self.policy.has_blocking_decision(record.task, approvals):
                if record.status is not TaskStatus.AWAITING_APPROVAL:
                    self._transition_task(
                        record,
                        TaskStatus.BLOCKED,
                        EventType.TASK_STATE_CHANGED,
                        {"reason": "approval denied or expired"},
                        metadata={
                            "last_error": {
                                "code": "approval_blocked",
                                "message": "A required capability approval was denied or expired.",
                            }
                        },
                        now=timestamp,
                    )
                    changed = True
                continue

            if self.policy.is_fully_approved(record.task, approvals):
                if record.status is TaskStatus.AWAITING_APPROVAL:
                    self._transition_task(
                        record,
                        TaskStatus.READY,
                        EventType.TASK_STATE_CHANGED,
                        {"reason": "capabilities approved"},
                        now=timestamp,
                    )
                    changed = True
            elif record.status is TaskStatus.READY:
                self._transition_task(
                    record,
                    TaskStatus.AWAITING_APPROVAL,
                    EventType.TASK_STATE_CHANGED,
                    {"reason": "capability approval pending"},
                    now=timestamp,
                )
                changed = True

        if changed:
            records = self.store.list_tasks(workflow.workflow_id)

        pending_approval = any(
            record.status is TaskStatus.AWAITING_APPROVAL for record in records
        )
        if workflow.status is WorkflowStatus.DRAFT:
            target = (
                WorkflowStatus.AWAITING_APPROVAL
                if pending_approval
                else WorkflowStatus.RUNNING
            )
            ensure_workflow_transition(workflow.status, target)
            self.store.update_workflow_status(
                workflow.workflow_id,
                target,
                updated_at=timestamp,
                expected_status=workflow.status,
            )
            if target is WorkflowStatus.RUNNING:
                self.store.append_event(
                    workflow_id=workflow.workflow_id,
                    event_type=EventType.WORKFLOW_STARTED,
                    timestamp=timestamp,
                )
            changed = True
        elif workflow.status is WorkflowStatus.AWAITING_APPROVAL and not pending_approval:
            ensure_workflow_transition(workflow.status, WorkflowStatus.RUNNING)
            self.store.update_workflow_status(
                workflow.workflow_id,
                WorkflowStatus.RUNNING,
                updated_at=timestamp,
                expected_status=workflow.status,
            )
            self.store.append_event(
                workflow_id=workflow.workflow_id,
                event_type=EventType.WORKFLOW_STARTED,
                timestamp=timestamp,
            )
            changed = True
        return changed

    def _ensure_approvals(
        self,
        task: TaskEnvelope,
        approvals: Sequence[ApprovalRequest],
        *,
        timestamp: datetime,
        connection: Any | None = None,
    ) -> tuple[ApprovalRequest, ...]:
        covered = {
            approval.capability
            for approval in approvals
            if approval.capability is not None
        }
        created: list[ApprovalRequest] = []
        for capability in self.policy.required_capabilities(task):
            if capability in covered:
                continue
            request = ApprovalRequest.model_validate(
                {
                    "approval_id": self._id_factory("apr"),
                    "workflow_id": task.workflow_id,
                    "task_id": task.task_id,
                    "kind": self.policy.approval_kind_for(capability).value,
                    "status": ApprovalStatus.PENDING.value,
                    "requested_by": "factory.policy",
                    "reason": f"Capability {capability.value} requires explicit approval.",
                    "capability": capability.value,
                    "created_at": timestamp.isoformat(),
                }
            )
            if connection is None:
                with self.store.transaction() as local:
                    self.store.insert_approval(request, connection=local)
                    self.store.append_event(
                        workflow_id=task.workflow_id,
                        task_id=task.task_id,
                        event_type=EventType.APPROVAL_REQUESTED,
                        timestamp=timestamp,
                        payload={
                            "approval_id": request.approval_id,
                            "capability": capability.value,
                            "kind": request.kind.value,
                        },
                        connection=local,
                    )
            else:
                self.store.insert_approval(request, connection=connection)
                self.store.append_event(
                    workflow_id=task.workflow_id,
                    task_id=task.task_id,
                    event_type=EventType.APPROVAL_REQUESTED,
                    timestamp=timestamp,
                    payload={
                        "approval_id": request.approval_id,
                        "capability": capability.value,
                        "kind": request.kind.value,
                    },
                    connection=connection,
                )
            created.append(request)
        return tuple(created)

    def _expire_approvals(
        self, approvals: Sequence[ApprovalRequest], now: datetime
    ) -> tuple[ApprovalRequest, ...]:
        expired: list[ApprovalRequest] = []
        for approval in approvals:
            if (
                approval.status is ApprovalStatus.PENDING
                and approval.expires_at is not None
                and approval.expires_at <= now
            ):
                updated = self.store.expire_approval(approval.approval_id, expired_at=now)
                if updated.status is ApprovalStatus.EXPIRED:
                    self.store.append_event(
                        workflow_id=updated.workflow_id,
                        task_id=updated.task_id,
                        event_type=EventType.APPROVAL_DECIDED,
                        timestamp=now,
                        payload={
                            "approval_id": updated.approval_id,
                            "status": updated.status.value,
                            "capability": (
                                updated.capability.value if updated.capability else None
                            ),
                        },
                    )
                    expired.append(updated)
        return tuple(expired)

    def _sync_task_approval_state(
        self, task_id: str, now: datetime
    ) -> TaskRecord | None:
        record = self.store.get_task(task_id)
        if record.status not in {TaskStatus.AWAITING_APPROVAL, TaskStatus.READY}:
            return None
        approvals = self.store.list_approvals(task_id=task_id)
        if self.policy.has_blocking_decision(record.task, approvals):
            return self._transition_task(
                record,
                TaskStatus.BLOCKED,
                EventType.TASK_STATE_CHANGED,
                {"reason": "approval denied or expired"},
                metadata={
                    "last_error": {
                        "code": "approval_blocked",
                        "message": "A required capability approval was denied or expired.",
                    }
                },
                now=now,
            )
        if self.policy.is_fully_approved(record.task, approvals):
            if record.status is TaskStatus.AWAITING_APPROVAL:
                return self._transition_task(
                    record,
                    TaskStatus.READY,
                    EventType.TASK_STATE_CHANGED,
                    {"reason": "capabilities approved"},
                    now=now,
                )
            return record
        return None

    def _transition_task(
        self,
        record: TaskRecord,
        target: TaskStatus,
        event_type: EventType,
        payload: Mapping[str, Any],
        *,
        metadata: Mapping[str, Any] | None = None,
        clear_error: bool = False,
        now: datetime | None = None,
    ) -> TaskRecord:
        timestamp = now or self._now()
        task = transition_task(record.task, target, now=timestamp)
        if metadata or clear_error:
            data = task.model_dump(mode="json")
            merged = dict(data.get("metadata", {}))
            if clear_error:
                merged.pop("last_error", None)
            if metadata:
                merged.update(metadata)
            data["metadata"] = merged
            task = TaskEnvelope.model_validate(data)
        with self.store.transaction() as connection:
            updated = self.store.update_task(
                task, expected_version=record.version, connection=connection
            )
            self.store.append_event(
                workflow_id=task.workflow_id,
                task_id=task.task_id,
                event_type=event_type,
                timestamp=timestamp,
                payload=dict(payload),
                connection=connection,
            )
        return updated

    def _emit_handoffs(self, task: TaskEnvelope, result: ResultEnvelope) -> None:
        """Record an immutable handoff for every direct dependent.

        A handoff is derived data. If it cannot be recorded the completed task
        stays completed, but the failure is logged rather than hidden.
        """
        try:
            dependents = [
                record.task
                for record in self.store.list_tasks(task.workflow_id)
                if task.task_id in record.task.depends_on
            ]
            if not dependents:
                return
            timestamp = self._now()
            handoff = build_handoff(
                handoff_id=self._id_factory("handoff"),
                from_task=task,
                to_tasks=dependents,
                result=result,
                created_at=timestamp,
            )
            self.store.append_event(
                workflow_id=task.workflow_id,
                task_id=task.task_id,
                event_type=EventType.HANDOFF_CREATED,
                timestamp=timestamp,
                payload={"handoff": handoff.model_dump(mode="json")},
            )
        except Exception as exc:  # derived data must not corrupt task state
            logger.error(
                "A handoff could not be recorded.",
                extra={
                    "task_id": task.task_id,
                    "error_type": type(exc).__name__,
                },
            )

    def handoffs_for(self, task_id: str) -> tuple[HandoffEnvelope, ...]:
        """Return persisted handoffs addressed to a task."""
        task = self.store.get_task(task_id).task
        return read_handoffs(self.store, task)

    def _cancel_remaining(
        self, records: Sequence[TaskRecord], *, reason: str
    ) -> None:
        for record in records:
            if _task_terminal(record.status):
                continue
            current = self.store.get_task(record.task_id)
            if _task_terminal(current.status):
                continue
            self._transition_task(
                current,
                TaskStatus.CANCELLED,
                EventType.TASK_STATE_CHANGED,
                {"reason": reason},
                metadata={"last_error": {"code": "fail_fast", "message": reason}},
            )

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ExecutionError("The orchestrator clock must return an aware datetime.")
        return value


def _task_terminal(status: TaskStatus) -> bool:
    return status in {
        TaskStatus.COMPLETED,
        TaskStatus.FAILED,
        TaskStatus.BLOCKED,
        TaskStatus.CANCELLED,
    }


def _workflow_terminal(status: WorkflowStatus) -> bool:
    return status in {
        WorkflowStatus.COMPLETED,
        WorkflowStatus.FAILED,
        WorkflowStatus.CANCELLED,
    }


def _isolated_for_parallel(task: TaskEnvelope) -> bool:
    """Only worktree-isolated tasks may execute in the same scheduling round."""
    return (
        task.workspace is not None
        and task.workspace.isolation is IsolationMode.WORKTREE
    )


def _has_terminal_failure(records: Sequence[TaskRecord]) -> bool:
    return any(
        record.status in {TaskStatus.FAILED, TaskStatus.BLOCKED}
        for record in records
    )


def _result_violation(task: TaskEnvelope, result: object) -> str | None:
    if not isinstance(result, ResultEnvelope):
        return f"executor returned {type(result).__name__}, not ResultEnvelope"
    if result.task_id != task.task_id:
        return f"task_id {result.task_id!r} != {task.task_id!r}"
    if result.attempt != task.attempt:
        return f"attempt {result.attempt} != {task.attempt}"
    return None


def _failure_result(
    task: TaskEnvelope,
    error: ErrorInfo,
    *,
    started: datetime,
    finished: datetime,
) -> ResultEnvelope:
    return ResultEnvelope.model_validate(
        {
            "task_id": task.task_id,
            "attempt": task.attempt,
            "status": ResultStatus.FAILED.value,
            "summary": error.message,
            "error": error.model_dump(mode="json"),
            "started_at": started.isoformat(),
            "finished_at": finished.isoformat(),
        }
    )


def _validation_failure(task: TaskEnvelope, result: ResultEnvelope) -> str | None:
    failed = [
        outcome.name
        for outcome in result.validations
        if outcome.status is ValidationStatus.FAILED
    ]
    if failed:
        return "validation failed: " + ", ".join(failed)
    if bool(task.metadata.get("require_validation", False)):
        if not result.validations:
            return "required validation was not reported"
        skipped = [
            outcome.name
            for outcome in result.validations
            if outcome.status is ValidationStatus.SKIPPED
        ]
        if skipped:
            return "required validation was skipped: " + ", ".join(skipped)
    return None


__all__ = ["Orchestrator", "RecoveryReport", "RunReport"]
