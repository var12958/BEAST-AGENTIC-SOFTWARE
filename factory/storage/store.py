"""Persistence facade for workflows, tasks, approvals, results, and events."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterator

from pydantic import ValidationError

from factory.errors import StorageError
from factory.schemas.approval import ApprovalRequest
from factory.schemas.enums import (
    ApprovalStatus,
    EventType,
    TaskStatus,
    WorkflowStatus,
)
from factory.schemas.events import ExecutionEvent
from factory.schemas.result import ResultEnvelope
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import WorkflowDefinition
from factory.storage.database import Database


@dataclass(frozen=True, slots=True)
class WorkflowRecord:
    workflow_id: str
    definition: WorkflowDefinition
    status: WorkflowStatus
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "name": self.definition.name,
            "status": self.status.value,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "task_count": len(self.definition.tasks),
        }


@dataclass(frozen=True, slots=True)
class TaskRecord:
    task: TaskEnvelope
    version: int

    @property
    def task_id(self) -> str:
        return self.task.task_id

    @property
    def status(self) -> TaskStatus:
        return self.task.status

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task.task_id,
            "workflow_id": self.task.workflow_id,
            "role": self.task.role,
            "status": self.task.status.value,
            "attempt": self.task.attempt,
            "max_attempts": self.task.max_attempts,
            "depends_on": list(self.task.depends_on),
            "version": self.version,
        }


@dataclass(frozen=True, slots=True)
class ArtifactRecord:
    artifact_id: str
    workflow_id: str
    task_id: str | None
    kind: str
    status: str
    revision: int
    created_at: datetime
    updated_at: datetime
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id,
            "workflow_id": self.workflow_id,
            "task_id": self.task_id,
            "kind": self.kind,
            "status": self.status,
            "revision": self.revision,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "payload": dict(self.payload),
        }


class FactoryStore:
    """Durable, append-only-audited factory state."""

    def __init__(self, database: Database | str | Any) -> None:
        self.db = database if isinstance(database, Database) else Database(database)

    def initialize(self) -> None:
        self.db.initialize()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.db.transaction() as connection:
            yield connection

    # ---------------------------------------------------------------- workflows
    def insert_workflow(
        self,
        definition: WorkflowDefinition,
        *,
        status: WorkflowStatus,
        created_at: datetime,
        updated_at: datetime | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> WorkflowRecord:
        record = WorkflowRecord(
            workflow_id=definition.workflow_id,
            definition=definition,
            status=status,
            created_at=created_at,
            updated_at=updated_at or created_at,
        )
        with self._write(connection) as conn:
            try:
                conn.execute(
                    "INSERT INTO workflows (workflow_id, name, description, status, "
                    "max_parallel, fail_fast, created_at, updated_at, definition_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        record.workflow_id,
                        definition.name,
                        definition.description,
                        record.status.value,
                        definition.max_parallel,
                        int(definition.fail_fast),
                        _iso(record.created_at),
                        _iso(record.updated_at),
                        _dump(definition.model_dump(mode="json")),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise StorageError(
                    "Workflow already exists.",
                    context={"workflow_id": record.workflow_id},
                    cause=exc,
                ) from exc
        return record

    def update_workflow_status(
        self,
        workflow_id: str,
        status: WorkflowStatus,
        *,
        updated_at: datetime,
        expected_status: WorkflowStatus | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> WorkflowRecord:
        with self._write(connection) as conn:
            sql = "UPDATE workflows SET status = ?, updated_at = ? WHERE workflow_id = ?"
            params: list[Any] = [status.value, _iso(updated_at), workflow_id]
            if expected_status is not None:
                sql += " AND status = ?"
                params.append(expected_status.value)
            cursor = conn.execute(sql, params)
            if cursor.rowcount != 1:
                raise StorageError(
                    "Workflow status update did not match exactly one row.",
                    context={
                        "workflow_id": workflow_id,
                        "expected_status": (
                            expected_status.value if expected_status is not None else None
                        ),
                    },
                )
            return self._get_workflow(workflow_id, conn)

    def get_workflow(
        self, workflow_id: str, *, connection: sqlite3.Connection | None = None
    ) -> WorkflowRecord:
        with self._read(connection) as conn:
            return self._get_workflow(workflow_id, conn)

    def list_workflows(self) -> tuple[WorkflowRecord, ...]:
        with self._read(None) as conn:
            rows = conn.execute(
                "SELECT * FROM workflows ORDER BY created_at, workflow_id"
            ).fetchall()
            return tuple(_workflow_from_row(row) for row in rows)

    def _get_workflow(
        self, workflow_id: str, conn: sqlite3.Connection
    ) -> WorkflowRecord:
        row = conn.execute(
            "SELECT * FROM workflows WHERE workflow_id = ?", (workflow_id,)
        ).fetchone()
        if row is None:
            raise StorageError(
                "Workflow was not found.", context={"workflow_id": workflow_id}
            )
        return _workflow_from_row(row)

    # -------------------------------------------------------------------- tasks
    def insert_task(
        self,
        task: TaskEnvelope,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> TaskRecord:
        with self._write(connection) as conn:
            return self._insert_task(task, conn)

    def _insert_task(self, task: TaskEnvelope, conn: sqlite3.Connection) -> TaskRecord:
        try:
            conn.execute(
                "INSERT INTO tasks (task_id, workflow_id, status, attempt, created_at, "
                "updated_at, payload_json, version) VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
                (
                    task.task_id,
                    task.workflow_id,
                    task.status.value,
                    task.attempt,
                    _iso(task.created_at),
                    _iso(task.updated_at),
                    _dump(task.model_dump(mode="json")),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise StorageError(
                "Task could not be inserted; it may already exist or its workflow is missing.",
                context={"task_id": task.task_id, "workflow_id": task.workflow_id},
                cause=exc,
            ) from exc
        return TaskRecord(task=task, version=1)

    def update_task(
        self,
        task: TaskEnvelope,
        *,
        expected_version: int,
        connection: sqlite3.Connection | None = None,
    ) -> TaskRecord:
        with self._write(connection) as conn:
            cursor = conn.execute(
                "UPDATE tasks SET status = ?, attempt = ?, updated_at = ?, "
                "payload_json = ?, version = version + 1 "
                "WHERE task_id = ? AND version = ?",
                (
                    task.status.value,
                    task.attempt,
                    _iso(task.updated_at),
                    _dump(task.model_dump(mode="json")),
                    task.task_id,
                    expected_version,
                ),
            )
            if cursor.rowcount != 1:
                raise StorageError(
                    "Task update conflicted with another writer.",
                    context={
                        "task_id": task.task_id,
                        "expected_version": expected_version,
                    },
                )
            row = conn.execute(
                "SELECT version FROM tasks WHERE task_id = ?", (task.task_id,)
            ).fetchone()
            assert row is not None
            return TaskRecord(task=task, version=int(row["version"]))

    def get_task(
        self, task_id: str, *, connection: sqlite3.Connection | None = None
    ) -> TaskRecord:
        with self._read(connection) as conn:
            return self._get_task(task_id, conn)

    def _get_task(self, task_id: str, conn: sqlite3.Connection) -> TaskRecord:
        row = conn.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        if row is None:
            raise StorageError("Task was not found.", context={"task_id": task_id})
        return _task_from_row(row)

    def list_tasks(
        self,
        workflow_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> tuple[TaskRecord, ...]:
        with self._read(connection) as conn:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE workflow_id = ? "
                "ORDER BY created_at, rowid",
                (workflow_id,),
            ).fetchall()
            return tuple(_task_from_row(row) for row in rows)

    # ------------------------------------------------------------------ results
    def save_result(
        self,
        result: ResultEnvelope,
        *,
        workflow_id: str,
        created_at: datetime,
        connection: sqlite3.Connection | None = None,
    ) -> None:
        with self._write(connection) as conn:
            try:
                conn.execute(
                    "INSERT INTO results (result_id, workflow_id, task_id, attempt, "
                    "status, created_at, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        f"res-{result.task_id}-{result.attempt}",
                        workflow_id,
                        result.task_id,
                        result.attempt,
                        result.status.value,
                        _iso(created_at),
                        _dump(result.model_dump(mode="json")),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise StorageError(
                    "A result for this task attempt already exists.",
                    context={"task_id": result.task_id, "attempt": result.attempt},
                    cause=exc,
                ) from exc

    def get_result(
        self,
        task_id: str,
        attempt: int,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> ResultEnvelope:
        with self._read(connection) as conn:
            row = conn.execute(
                "SELECT payload_json FROM results WHERE task_id = ? AND attempt = ?",
                (task_id, attempt),
            ).fetchone()
            if row is None:
                raise StorageError(
                    "Result was not found.",
                    context={"task_id": task_id, "attempt": attempt},
                )
            return _load_result(row["payload_json"], task_id, attempt)

    def list_results(
        self, task_id: str, *, connection: sqlite3.Connection | None = None
    ) -> tuple[ResultEnvelope, ...]:
        with self._read(connection) as conn:
            rows = conn.execute(
                "SELECT attempt, payload_json FROM results WHERE task_id = ? "
                "ORDER BY attempt",
                (task_id,),
            ).fetchall()
            return tuple(
                _load_result(row["payload_json"], task_id, int(row["attempt"]))
                for row in rows
            )

    # --------------------------------------------------------------- artifacts
    def save_artifact(
        self,
        *,
        artifact_id: str,
        workflow_id: str,
        kind: str,
        status: str,
        payload: dict[str, Any],
        created_at: datetime,
        task_id: str | None = None,
        revision: int = 1,
        connection: sqlite3.Connection | None = None,
    ) -> ArtifactRecord:
        if revision < 1:
            raise StorageError("Artifact revision must be at least 1.")
        record = ArtifactRecord(
            artifact_id=artifact_id,
            workflow_id=workflow_id,
            task_id=task_id,
            kind=kind,
            status=status,
            revision=revision,
            created_at=created_at,
            updated_at=created_at,
            payload=dict(payload),
        )
        with self._write(connection) as conn:
            try:
                conn.execute(
                    "INSERT INTO artifacts "
                    "(artifact_id, workflow_id, task_id, kind, status, revision, "
                    "created_at, updated_at, payload_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        record.artifact_id,
                        record.workflow_id,
                        record.task_id,
                        record.kind,
                        record.status,
                        record.revision,
                        _iso(record.created_at),
                        _iso(record.updated_at),
                        _dump(record.payload),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise StorageError(
                    "Artifact could not be saved.",
                    context={
                        "artifact_id": artifact_id,
                        "workflow_id": workflow_id,
                        "kind": kind,
                        "revision": revision,
                    },
                    cause=exc,
                ) from exc
        return record

    def get_artifact(
        self, artifact_id: str, *, connection: sqlite3.Connection | None = None
    ) -> ArtifactRecord:
        with self._read(connection) as conn:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,)
            ).fetchone()
            if row is None:
                raise StorageError(
                    "Artifact was not found.",
                    context={"artifact_id": artifact_id},
                )
            return _artifact_from_row(row)

    def update_artifact(
        self,
        artifact_id: str,
        *,
        status: str,
        payload: dict[str, Any],
        updated_at: datetime,
        connection: sqlite3.Connection | None = None,
    ) -> ArtifactRecord:
        with self._write(connection) as conn:
            cursor = conn.execute(
                "UPDATE artifacts SET status = ?, payload_json = ?, updated_at = ? "
                "WHERE artifact_id = ?",
                (status, _dump(payload), _iso(updated_at), artifact_id),
            )
            if cursor.rowcount != 1:
                raise StorageError(
                    "Artifact update did not match exactly one row.",
                    context={"artifact_id": artifact_id},
                )
            row = conn.execute(
                "SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,)
            ).fetchone()
            assert row is not None
            return _artifact_from_row(row)

    def list_artifacts(
        self,
        workflow_id: str,
        *,
        kind: str | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> tuple[ArtifactRecord, ...]:
        clauses = ["workflow_id = ?"]
        params: list[Any] = [workflow_id]
        if kind is not None:
            clauses.append("kind = ?")
            params.append(kind)
        with self._read(connection) as conn:
            rows = conn.execute(
                "SELECT * FROM artifacts WHERE " + " AND ".join(clauses)
                + " ORDER BY kind, revision, created_at",
                params,
            ).fetchall()
            return tuple(_artifact_from_row(row) for row in rows)

    # ---------------------------------------------------------------- approvals
    def insert_approval(
        self,
        request: ApprovalRequest,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> ApprovalRequest:
        with self._write(connection) as conn:
            try:
                conn.execute(
                    "INSERT INTO approvals (approval_id, workflow_id, task_id, kind, "
                    "status, created_at, expires_at, decided_at, decided_by, payload_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        request.approval_id,
                        request.workflow_id,
                        request.task_id,
                        request.kind.value,
                        request.status.value,
                        _iso(request.created_at),
                        _iso(request.expires_at) if request.expires_at else None,
                        _iso(request.decided_at) if request.decided_at else None,
                        request.decided_by,
                        _dump(request.model_dump(mode="json")),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise StorageError(
                    "Approval could not be inserted.",
                    context={"approval_id": request.approval_id},
                    cause=exc,
                ) from exc
        return request

    def get_approval(
        self, approval_id: str, *, connection: sqlite3.Connection | None = None
    ) -> ApprovalRequest:
        with self._read(connection) as conn:
            row = conn.execute(
                "SELECT payload_json FROM approvals WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
            if row is None:
                raise StorageError(
                    "Approval was not found.", context={"approval_id": approval_id}
                )
            return _load_approval(row["payload_json"], approval_id)

    def list_approvals(
        self,
        *,
        workflow_id: str | None = None,
        task_id: str | None = None,
        status: ApprovalStatus | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> tuple[ApprovalRequest, ...]:
        clauses: list[str] = []
        params: list[Any] = []
        if workflow_id is not None:
            clauses.append("workflow_id = ?")
            params.append(workflow_id)
        if task_id is not None:
            clauses.append("task_id = ?")
            params.append(task_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._read(connection) as conn:
            rows = conn.execute(
                "SELECT payload_json FROM approvals" + where + " ORDER BY created_at",
                params,
            ).fetchall()
            return tuple(
                _load_approval(row["payload_json"], "<stored>") for row in rows
            )

    def decide_approval(
        self,
        approval_id: str,
        *,
        status: ApprovalStatus,
        decided_by: str,
        decided_at: datetime,
        connection: sqlite3.Connection | None = None,
    ) -> ApprovalRequest:
        if status not in {ApprovalStatus.APPROVED, ApprovalStatus.DENIED}:
            raise StorageError(
                "Only approvals and denials can be decided explicitly.",
                context={"approval_id": approval_id, "status": status.value},
            )
        with self._write(connection) as conn:
            current = self._get_approval(approval_id, conn)
            if current.status is not ApprovalStatus.PENDING:
                raise StorageError(
                    "Only pending approvals can be decided.",
                    context={
                        "approval_id": approval_id,
                        "status": current.status.value,
                    },
                )
            decided = ApprovalRequest.model_validate(
                {
                    **current.model_dump(mode="json"),
                    "status": status.value,
                    "decided_by": decided_by,
                    "decided_at": _iso(decided_at),
                }
            )
            cursor = conn.execute(
                "UPDATE approvals SET status = ?, decided_at = ?, decided_by = ?, "
                "payload_json = ? WHERE approval_id = ? AND status = ?",
                (
                    decided.status.value,
                    _iso(decided_at),
                    decided_by,
                    _dump(decided.model_dump(mode="json")),
                    approval_id,
                    ApprovalStatus.PENDING.value,
                ),
            )
            if cursor.rowcount != 1:
                raise StorageError(
                    "Approval decision conflicted with another writer.",
                    context={"approval_id": approval_id},
                )
            return decided

    def expire_approval(
        self,
        approval_id: str,
        *,
        expired_at: datetime,
        connection: sqlite3.Connection | None = None,
    ) -> ApprovalRequest:
        with self._write(connection) as conn:
            current = self._get_approval(approval_id, conn)
            if current.status is not ApprovalStatus.PENDING:
                return current
            expired = ApprovalRequest.model_validate(
                {
                    **current.model_dump(mode="json"),
                    "status": ApprovalStatus.EXPIRED.value,
                    "decided_at": _iso(expired_at),
                }
            )
            conn.execute(
                "UPDATE approvals SET status = ?, decided_at = ?, payload_json = ? "
                "WHERE approval_id = ? AND status = ?",
                (
                    expired.status.value,
                    _iso(expired_at),
                    _dump(expired.model_dump(mode="json")),
                    approval_id,
                    ApprovalStatus.PENDING.value,
                ),
            )
            return expired

    def _get_approval(
        self, approval_id: str, conn: sqlite3.Connection
    ) -> ApprovalRequest:
        row = conn.execute(
            "SELECT payload_json FROM approvals WHERE approval_id = ?",
            (approval_id,),
        ).fetchone()
        if row is None:
            raise StorageError(
                "Approval was not found.", context={"approval_id": approval_id}
            )
        return _load_approval(row["payload_json"], approval_id)

    # ------------------------------------------------------------------- events
    def append_event(
        self,
        *,
        workflow_id: str,
        event_type: EventType,
        timestamp: datetime,
        task_id: str | None = None,
        payload: dict[str, Any] | None = None,
        event_id: str | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> ExecutionEvent:
        with self._write(connection) as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 AS next_sequence "
                "FROM events WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()
            sequence = int(row["next_sequence"])
            event = ExecutionEvent.model_validate(
                {
                    "event_id": event_id or f"evt-{uuid.uuid4().hex}",
                    "workflow_id": workflow_id,
                    "task_id": task_id,
                    "sequence": sequence,
                    "event_type": event_type,
                    "timestamp": _iso(timestamp),
                    "payload": payload or {},
                }
            )
            try:
                conn.execute(
                    "INSERT INTO events (event_id, workflow_id, task_id, sequence, "
                    "event_type, timestamp, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        event.event_id,
                        event.workflow_id,
                        event.task_id,
                        event.sequence,
                        event.event_type.value,
                        _iso(event.timestamp),
                        _dump(event.payload),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise StorageError(
                    "Event could not be appended.",
                    context={"workflow_id": workflow_id, "sequence": sequence},
                    cause=exc,
                ) from exc
            return event

    def list_events(
        self,
        workflow_id: str,
        *,
        after_sequence: int = -1,
        connection: sqlite3.Connection | None = None,
    ) -> tuple[ExecutionEvent, ...]:
        with self._read(connection) as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE workflow_id = ? AND sequence > ? "
                "ORDER BY sequence",
                (workflow_id, after_sequence),
            ).fetchall()
            return tuple(_event_from_row(row) for row in rows)

    # ------------------------------------------------------------------ helpers
    @contextmanager
    def _write(
        self, connection: sqlite3.Connection | None
    ) -> Iterator[sqlite3.Connection]:
        if connection is not None:
            yield connection
            return
        with self.db.transaction() as conn:
            yield conn

    @contextmanager
    def _read(
        self, connection: sqlite3.Connection | None
    ) -> Iterator[sqlite3.Connection]:
        if connection is not None:
            yield connection
            return
        with self.db.connect() as conn:
            yield conn


def _iso(value: datetime) -> str:
    return value.isoformat()


def _dump(payload: Any) -> str:
    try:
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise StorageError(
            "Payload is not JSON serializable.", cause=exc
        ) from exc


def _load_json(raw: str, what: str, identifier: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StorageError(
            f"Stored {what} is not valid JSON.",
            context={"identifier": identifier},
            cause=exc,
        ) from exc


def _workflow_from_row(row: sqlite3.Row) -> WorkflowRecord:
    definition = WorkflowDefinition.model_validate(
        _load_json(row["definition_json"], "workflow definition", row["workflow_id"])
    )
    try:
        status = WorkflowStatus(row["status"])
    except ValueError as exc:
        raise StorageError(
            "Stored workflow status is not recognized.",
            context={"workflow_id": row["workflow_id"], "status": row["status"]},
            cause=exc,
        ) from exc
    return WorkflowRecord(
        workflow_id=row["workflow_id"],
        definition=definition,
        status=status,
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _task_from_row(row: sqlite3.Row) -> TaskRecord:
    try:
        task = TaskEnvelope.model_validate_json(row["payload_json"])
    except ValidationError as exc:
        raise StorageError(
            "Stored task payload is invalid.",
            context={"task_id": row["task_id"]},
            cause=exc,
        ) from exc
    return TaskRecord(task=task, version=int(row["version"]))


def _load_result(raw: str, task_id: str, attempt: int) -> ResultEnvelope:
    try:
        return ResultEnvelope.model_validate_json(raw)
    except ValidationError as exc:
        raise StorageError(
            "Stored result payload is invalid.",
            context={"task_id": task_id, "attempt": attempt},
            cause=exc,
        ) from exc


def _load_approval(raw: str, approval_id: str) -> ApprovalRequest:
    try:
        return ApprovalRequest.model_validate_json(raw)
    except ValidationError as exc:
        raise StorageError(
            "Stored approval payload is invalid.",
            context={"approval_id": approval_id},
            cause=exc,
        ) from exc


def _event_from_row(row: sqlite3.Row) -> ExecutionEvent:
    payload = _load_json(row["payload_json"], "event payload", row["event_id"])
    return ExecutionEvent.model_validate(
        {
            "event_id": row["event_id"],
            "workflow_id": row["workflow_id"],
            "task_id": row["task_id"],
            "sequence": int(row["sequence"]),
            "event_type": row["event_type"],
            "timestamp": row["timestamp"],
            "payload": payload,
        }
    )


def _artifact_from_row(row: sqlite3.Row) -> ArtifactRecord:
    payload = _load_json(
        row["payload_json"], "artifact payload", row["artifact_id"]
    )
    if not isinstance(payload, dict):
        raise StorageError(
            "Stored artifact payload must be a JSON object.",
            context={"artifact_id": row["artifact_id"]},
        )
    return ArtifactRecord(
        artifact_id=row["artifact_id"],
        workflow_id=row["workflow_id"],
        task_id=row["task_id"],
        kind=row["kind"],
        status=row["status"],
        revision=int(row["revision"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
        payload=payload,
    )


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


__all__ = [
    "ArtifactRecord",
    "FactoryStore",
    "TaskRecord",
    "WorkflowRecord",
    "utcnow",
]
