"""SQLite persistence tests: schema, constraints, store, append-only events."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from factory.errors import StorageError
from factory.schemas.approval import ApprovalRequest
from factory.schemas.enums import (
    ApprovalKind,
    ApprovalStatus,
    Capability,
    EventType,
    ResultStatus,
    TaskStatus,
    WorkflowStatus,
)
from factory.schemas.events import ExecutionEvent
from factory.schemas.result import ResultEnvelope
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import WorkflowDefinition
from factory.storage import Database, FactoryStore, utcnow
from factory.storage.schema import SCHEMA_VERSION

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _definition(workflow_id: str = "wf.one") -> WorkflowDefinition:
    return WorkflowDefinition.model_validate(
        {
            "workflow_id": workflow_id,
            "name": "Demo workflow",
            "description": "A deterministic workflow.",
            "tasks": [
                {
                    "task_id": "task.a",
                    "title": "First task",
                    "role": "coder",
                    "description": "Do the first thing.",
                },
                {
                    "task_id": "task.b",
                    "title": "Second task",
                    "role": "reviewer",
                    "description": "Do the second thing.",
                    "depends_on": ["task.a"],
                },
            ],
        }
    )


def _task(
    task_id: str = "task.a",
    workflow_id: str = "wf.one",
    status: TaskStatus = TaskStatus.READY,
    attempt: int = 0,
) -> TaskEnvelope:
    return TaskEnvelope.model_validate(
        {
            "task_id": task_id,
            "workflow_id": workflow_id,
            "title": task_id,
            "description": "Task description.",
            "role": "coder",
            "status": status.value,
            "attempt": attempt,
            "created_at": NOW.isoformat(),
            "updated_at": NOW.isoformat(),
        }
    )


def _result(task_id: str = "task.a", attempt: int = 1) -> ResultEnvelope:
    return ResultEnvelope.model_validate(
        {
            "task_id": task_id,
            "attempt": attempt,
            "status": ResultStatus.SUCCEEDED.value,
            "summary": "Done.",
            "started_at": NOW.isoformat(),
            "finished_at": (NOW + timedelta(seconds=1)).isoformat(),
        }
    )


def _approval(
    approval_id: str = "apr.one", status: ApprovalStatus = ApprovalStatus.PENDING
) -> ApprovalRequest:
    data = {
        "approval_id": approval_id,
        "workflow_id": "wf.one",
        "task_id": "task.a",
        "kind": ApprovalKind.CAPABILITY.value,
        "status": status.value,
        "requested_by": "factory.policy",
        "reason": "Needs approval.",
        "capability": Capability.FILESYSTEM_WRITE.value,
        "created_at": NOW.isoformat(),
    }
    if status is ApprovalStatus.APPROVED:
        data["decided_at"] = NOW.isoformat()
        data["decided_by"] = "reviewer"
    return ApprovalRequest.model_validate(data)


@pytest.fixture
def store(tmp_path):
    database = Database(tmp_path / "state" / "factory.db")
    database.initialize()
    return FactoryStore(database)


def test_initialize_creates_schema_and_version(tmp_path) -> None:
    path = tmp_path / "state" / "factory.db"
    database = Database(path)
    database.initialize()

    assert path.exists()
    with database.connect() as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "schema_meta",
            "workflows",
            "tasks",
            "results",
            "approvals",
            "events",
        } <= tables
        triggers = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            )
        }
        assert {"events_append_only_update", "events_append_only_delete"} <= triggers
        version = connection.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        assert version["value"] == str(SCHEMA_VERSION)

    # Idempotent: a second initialize must not fail or duplicate metadata.
    database.initialize()
    with database.connect() as connection:
        count = connection.execute(
            "SELECT COUNT(*) AS n FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        assert count["n"] == 1


@pytest.mark.parametrize("version", ["0", "999"])
def test_incompatible_schema_version_is_rejected(tmp_path, version: str) -> None:
    path = tmp_path / "factory.db"
    database = Database(path)
    database.initialize()
    with database.connect() as connection:
        connection.execute(
            "UPDATE schema_meta SET value = ? WHERE key = 'schema_version'", (version,)
        )

    with pytest.raises(StorageError, match="schema"):
        Database(path).initialize()


def test_non_integer_schema_version_is_rejected(tmp_path) -> None:
    path = tmp_path / "factory.db"
    Database(path).initialize()
    with Database(path).connect() as connection:
        connection.execute(
            "UPDATE schema_meta SET value = 'not-a-number' WHERE key = 'schema_version'"
        )

    with pytest.raises(StorageError, match="not an integer"):
        Database(path).initialize()


def test_workflow_round_trip_and_duplicate_rejection(store) -> None:
    definition = _definition()
    record = store.insert_workflow(
        definition, status=WorkflowStatus.DRAFT, created_at=NOW
    )

    assert record.workflow_id == "wf.one"
    loaded = store.get_workflow("wf.one")
    assert loaded.definition == definition
    assert loaded.status is WorkflowStatus.DRAFT
    assert loaded.created_at == NOW
    assert [item.workflow_id for item in store.list_workflows()] == ["wf.one"]

    with pytest.raises(StorageError, match="already exists"):
        store.insert_workflow(definition, status=WorkflowStatus.DRAFT, created_at=NOW)


def test_missing_workflow_raises(store) -> None:
    with pytest.raises(StorageError, match="not found"):
        store.get_workflow("wf.missing")


def test_workflow_status_update_is_compare_and_set(store) -> None:
    store.insert_workflow(
        _definition(), status=WorkflowStatus.DRAFT, created_at=NOW
    )
    updated = store.update_workflow_status(
        "wf.one",
        WorkflowStatus.RUNNING,
        updated_at=NOW + timedelta(seconds=1),
        expected_status=WorkflowStatus.DRAFT,
    )
    assert updated.status is WorkflowStatus.RUNNING

    with pytest.raises(StorageError, match="exactly one row"):
        store.update_workflow_status(
            "wf.one",
            WorkflowStatus.COMPLETED,
            updated_at=NOW + timedelta(seconds=2),
            expected_status=WorkflowStatus.DRAFT,
        )


def test_task_round_trip_and_optimistic_versioning(store) -> None:
    store.insert_workflow(_definition(), status=WorkflowStatus.RUNNING, created_at=NOW)
    task = _task()
    record = store.insert_task(task)
    assert record.version == 1

    loaded = store.get_task("task.a")
    assert loaded.task == task
    assert loaded.version == 1
    assert [item.task_id for item in store.list_tasks("wf.one")] == ["task.a"]

    moved = TaskEnvelope.model_validate(
        {
            **task.model_dump(mode="json"),
            "status": TaskStatus.RUNNING.value,
            "attempt": 1,
            "updated_at": (NOW + timedelta(seconds=1)).isoformat(),
        }
    )
    updated = store.update_task(moved, expected_version=1)
    assert updated.version == 2
    assert store.get_task("task.a").status is TaskStatus.RUNNING

    with pytest.raises(StorageError, match="conflicted"):
        store.update_task(moved, expected_version=1)


def test_task_requires_existing_workflow(store) -> None:
    with pytest.raises(StorageError, match="workflow is missing"):
        store.insert_task(_task())


def test_duplicate_task_is_rejected(store) -> None:
    store.insert_workflow(_definition(), status=WorkflowStatus.DRAFT, created_at=NOW)
    store.insert_task(_task())
    with pytest.raises(StorageError, match="may already exist"):
        store.insert_task(_task())


def test_transaction_rolls_back_on_error(store) -> None:
    with pytest.raises(RuntimeError):
        with store.transaction() as connection:
            store.insert_workflow(
                _definition(), status=WorkflowStatus.DRAFT, created_at=NOW,
                connection=connection,
            )
            raise RuntimeError("boom")

    with pytest.raises(StorageError, match="not found"):
        store.get_workflow("wf.one")


def test_results_are_unique_per_task_attempt(store) -> None:
    store.insert_workflow(_definition(), status=WorkflowStatus.RUNNING, created_at=NOW)
    store.insert_task(_task())
    result = _result()

    store.save_result(result, workflow_id="wf.one", created_at=NOW)
    assert store.get_result("task.a", 1) == result
    assert store.list_results("task.a") == (result,)

    with pytest.raises(StorageError, match="already exists"):
        store.save_result(result, workflow_id="wf.one", created_at=NOW)

    second = _result(attempt=2)
    store.save_result(second, workflow_id="wf.one", created_at=NOW)
    assert [item.attempt for item in store.list_results("task.a")] == [1, 2]


def test_missing_result_raises(store) -> None:
    with pytest.raises(StorageError, match="Result was not found"):
        store.get_result("task.a", 1)


def test_approval_lifecycle(store) -> None:
    store.insert_workflow(_definition(), status=WorkflowStatus.AWAITING_APPROVAL, created_at=NOW)
    store.insert_task(_task(status=TaskStatus.AWAITING_APPROVAL))
    pending = _approval()
    store.insert_approval(pending)

    assert store.get_approval("apr.one") == pending
    assert store.list_approvals(workflow_id="wf.one") == (pending,)
    assert store.list_approvals(task_id="task.a", status=ApprovalStatus.PENDING) == (
        pending,
    )
    assert store.list_approvals(status=ApprovalStatus.APPROVED) == ()

    decided = store.decide_approval(
        "apr.one",
        status=ApprovalStatus.APPROVED,
        decided_by="human",
        decided_at=NOW + timedelta(seconds=1),
    )
    assert decided.status is ApprovalStatus.APPROVED
    assert decided.decided_by == "human"
    assert store.get_approval("apr.one").status is ApprovalStatus.APPROVED

    with pytest.raises(StorageError, match="Only pending"):
        store.decide_approval(
            "apr.one",
            status=ApprovalStatus.DENIED,
            decided_by="human",
            decided_at=NOW + timedelta(seconds=2),
        )


def test_only_approve_or_deny_can_be_decided(store) -> None:
    with pytest.raises(StorageError, match="approvals and denials"):
        store.decide_approval(
            "apr.one",
            status=ApprovalStatus.EXPIRED,
            decided_by="human",
            decided_at=NOW,
        )


def test_expire_is_idempotent_and_terminal(store) -> None:
    store.insert_workflow(_definition(), status=WorkflowStatus.RUNNING, created_at=NOW)
    store.insert_task(_task(status=TaskStatus.AWAITING_APPROVAL))
    store.insert_approval(_approval())

    expired = store.expire_approval("apr.one", expired_at=NOW + timedelta(seconds=1))
    assert expired.status is ApprovalStatus.EXPIRED
    again = store.expire_approval("apr.one", expired_at=NOW + timedelta(seconds=2))
    assert again.status is ApprovalStatus.EXPIRED
    assert again.decided_at == expired.decided_at


def test_missing_approval_raises(store) -> None:
    with pytest.raises(StorageError, match="not found"):
        store.get_approval("apr.missing")


def test_events_are_sequenced_and_filterable(store) -> None:
    store.insert_workflow(_definition(), status=WorkflowStatus.RUNNING, created_at=NOW)
    store.insert_task(_task())

    first = store.append_event(
        workflow_id="wf.one",
        event_type=EventType.WORKFLOW_CREATED,
        timestamp=NOW,
        payload={"n": 1},
    )
    second = store.append_event(
        workflow_id="wf.one",
        event_type=EventType.TASK_CREATED,
        timestamp=NOW,
        task_id="task.a",
        payload={"n": 2},
    )
    assert (first.sequence, second.sequence) == (1, 2)
    assert [item.event_id for item in store.list_events("wf.one")] == [
        first.event_id,
        second.event_id,
    ]
    assert [item.sequence for item in store.list_events("wf.one", after_sequence=1)] == [2]


def test_events_require_existing_workflow(store) -> None:
    with pytest.raises(StorageError, match="could not be appended"):
        store.append_event(
            workflow_id="wf.missing",
            event_type=EventType.LOG,
            timestamp=NOW,
        )


def test_events_are_append_only(store) -> None:
    store.insert_workflow(_definition(), status=WorkflowStatus.RUNNING, created_at=NOW)
    event = store.append_event(
        workflow_id="wf.one", event_type=EventType.LOG, timestamp=NOW
    )

    with store.db.connect() as connection:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE events SET payload_json = '{}' WHERE event_id = ?",
                (event.event_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "DELETE FROM events WHERE event_id = ?", (event.event_id,)
            )
        remaining = connection.execute("SELECT COUNT(*) AS n FROM events").fetchone()
        assert remaining["n"] == 1


def test_event_round_trip(store) -> None:
    store.insert_workflow(_definition(), status=WorkflowStatus.RUNNING, created_at=NOW)
    store.insert_task(_task())
    event = store.append_event(
        workflow_id="wf.one",
        event_type=EventType.TASK_STATE_CHANGED,
        timestamp=NOW,
        task_id="task.a",
        payload={"status": "running", "nested": {"ok": True}},
    )
    loaded = store.list_events("wf.one")[0]
    assert isinstance(loaded, ExecutionEvent)
    assert loaded == event


def test_foreign_keys_are_enabled(store) -> None:
    with store.db.connect() as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_utcnow_is_timezone_aware() -> None:
    value = utcnow()
    assert value.tzinfo is not None
    assert value.utcoffset() is not None
