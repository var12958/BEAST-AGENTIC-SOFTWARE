"""Versioned envelope and schema tests."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from factory.errors import SchemaValidationError
from factory.schemas import (
    SCHEMA_MODELS,
    ApprovalRequest,
    ResultEnvelope,
    TaskEnvelope,
    WorkflowDefinition,
    json_schema,
    validate_document,
)
from factory.schemas.events import ExecutionEvent
from factory.schemas.result import ErrorInfo, ValidationOutcome
from tests.conftest import PROJECT_ROOT

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def _task(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "task_id": "task.one",
        "workflow_id": "workflow.one",
        "title": "Implement one thing",
        "description": "Do the work.",
        "role": "coder",
        "created_at": NOW,
        "updated_at": NOW,
    }
    payload.update(overrides)
    return payload


def test_valid_task_envelope_round_trips() -> None:
    task = TaskEnvelope.model_validate(_task())

    assert task.status.value == "draft"
    assert task.max_attempts == 3


def test_task_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        TaskEnvelope.model_validate(_task(surprise=True))


def test_task_rejects_updated_at_before_created_at() -> None:
    with pytest.raises(ValidationError, match="updated_at"):
        TaskEnvelope.model_validate(
            _task(updated_at=NOW - timedelta(minutes=1))
        )


def test_task_rejects_attempt_above_max() -> None:
    with pytest.raises(ValidationError, match="attempt"):
        TaskEnvelope.model_validate(_task(attempt=4, max_attempts=3))


def test_result_failed_requires_error() -> None:
    with pytest.raises(ValidationError, match="failed result"):
        ResultEnvelope.model_validate(
            {
                "task_id": "task.one",
                "attempt": 1,
                "status": "failed",
                "summary": "It failed.",
                "started_at": NOW,
                "finished_at": NOW,
            }
        )


def test_result_rejects_path_escape() -> None:
    with pytest.raises(ValidationError, match="escape"):
        ResultEnvelope.model_validate(
            {
                "task_id": "task.one",
                "attempt": 1,
                "status": "succeeded",
                "summary": "Done.",
                "changed_files": ["../secrets.txt"],
                "started_at": NOW,
                "finished_at": NOW,
            }
        )


def test_valid_result_with_validation_outcome() -> None:
    result = ResultEnvelope.model_validate(
        {
            "task_id": "task.one",
            "attempt": 1,
            "status": "succeeded",
            "summary": "Done.",
            "changed_files": ["src/app.py"],
            "validations": [
                ValidationOutcome(
                    name="pytest", status="passed", exit_code=0, duration_seconds=1.5
                )
            ],
            "started_at": NOW,
            "finished_at": NOW + timedelta(seconds=2),
        }
    )

    assert result.validations[0].name == "pytest"


def test_failed_result_with_error_is_valid() -> None:
    result = ResultEnvelope.model_validate(
        {
            "task_id": "task.one",
            "attempt": 1,
            "status": "failed",
            "summary": "Failed.",
            "error": ErrorInfo(code="tool_error", message="broken"),
            "started_at": NOW,
            "finished_at": NOW,
        }
    )
    assert result.error is not None


def test_workflow_topological_order() -> None:
    workflow = WorkflowDefinition.model_validate(
        {
            "workflow_id": "workflow.one",
            "name": "One",
            "description": "Test workflow.",
            "tasks": [
                {
                    "task_id": "a",
                    "title": "A",
                    "role": "planner",
                    "description": "A.",
                },
                {
                    "task_id": "b",
                    "title": "B",
                    "role": "coder",
                    "description": "B.",
                    "depends_on": ["a"],
                },
                {
                    "task_id": "c",
                    "title": "C",
                    "role": "reviewer",
                    "description": "C.",
                    "depends_on": ["a", "b"],
                },
            ],
        }
    )

    assert workflow.topological_order() == ("a", "b", "c")


def test_workflow_tasks_validate_and_preserve_ecc_skills() -> None:
    workflow = WorkflowDefinition.model_validate(
        {
            "workflow_id": "workflow.skills",
            "name": "ECC skill assignment",
            "description": "Skills are selected per task.",
            "tasks": [
                {
                    "task_id": "implement",
                    "title": "Implement",
                    "role": "coder",
                    "description": "Implement a feature.",
                    "skills": ["tdd-workflow", "python-testing"],
                }
            ],
        }
    )
    assert workflow.tasks[0].skills == ("tdd-workflow", "python-testing")

    with pytest.raises(ValidationError, match="skills must not contain duplicates"):
        WorkflowDefinition.model_validate(
            {
                "workflow_id": "workflow.skills",
                "name": "Duplicate skills",
                "description": "A duplicate skill must be rejected.",
                "tasks": [
                    {
                        "task_id": "implement",
                        "title": "Implement",
                        "role": "coder",
                        "description": "Implement a feature.",
                        "skills": ["tdd-workflow", "tdd-workflow"],
                    }
                ],
            }
        )


def test_workflow_cycle_is_rejected() -> None:
    with pytest.raises(ValidationError, match="cycle"):
        WorkflowDefinition.model_validate(
            {
                "workflow_id": "workflow.one",
                "name": "Cycle",
                "description": "Cycle.",
                "tasks": [
                    {
                        "task_id": "a",
                        "title": "A",
                        "role": "coder",
                        "description": "A.",
                        "depends_on": ["b"],
                    },
                    {
                        "task_id": "b",
                        "title": "B",
                        "role": "coder",
                        "description": "B.",
                        "depends_on": ["a"],
                    },
                ],
            }
        )


def test_workflow_unknown_dependency_is_rejected() -> None:
    with pytest.raises(ValidationError, match="unknown dependencies"):
        WorkflowDefinition.model_validate(
            {
                "workflow_id": "workflow.one",
                "name": "Missing",
                "description": "Missing.",
                "tasks": [
                    {
                        "task_id": "a",
                        "title": "A",
                        "role": "coder",
                        "description": "A.",
                        "depends_on": ["missing"],
                    }
                ],
            }
        )


def test_workflow_duplicate_ids_are_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicate task ids"):
        WorkflowDefinition.model_validate(
            {
                "workflow_id": "workflow.one",
                "name": "Duplicate",
                "description": "Duplicate.",
                "tasks": [
                    {"task_id": "a", "title": "A", "role": "coder", "description": "A."},
                    {"task_id": "a", "title": "A2", "role": "coder", "description": "A2."},
                ],
            }
        )


def test_pending_approval_cannot_carry_a_decision() -> None:
    with pytest.raises(ValidationError, match="pending approvals"):
        ApprovalRequest.model_validate(
            {
                "approval_id": "approval.one",
                "workflow_id": "workflow.one",
                "task_id": "task.one",
                "kind": "capability",
                "requested_by": "orchestrator",
                "reason": "Needs write access.",
                "capability": "filesystem.write",
                "created_at": NOW,
                "decided_at": NOW,
                "decided_by": "user",
            }
        )


def test_capability_approval_requires_a_capability() -> None:
    with pytest.raises(ValidationError, match="name a capability"):
        ApprovalRequest.model_validate(
            {
                "approval_id": "approval.one",
                "workflow_id": "workflow.one",
                "task_id": "task.one",
                "kind": "capability",
                "requested_by": "orchestrator",
                "reason": "Needs access.",
                "created_at": NOW,
            }
        )


def test_command_approval_requires_a_command() -> None:
    with pytest.raises(ValidationError, match="include the command"):
        ApprovalRequest.model_validate(
            {
                "approval_id": "approval.one",
                "workflow_id": "workflow.one",
                "task_id": "task.one",
                "kind": "command",
                "requested_by": "orchestrator",
                "reason": "Run tests.",
                "created_at": NOW,
            }
        )


def test_execution_event_rejects_negative_sequence() -> None:
    with pytest.raises(ValidationError):
        ExecutionEvent.model_validate(
            {
                "event_id": "event.one",
                "workflow_id": "workflow.one",
                "sequence": -1,
                "event_type": "workflow.created",
                "timestamp": NOW,
            }
        )


def test_validate_document_sanitizes_errors() -> None:
    with pytest.raises(SchemaValidationError) as caught:
        validate_document(
            "task-envelope",
            _task(updated_at="not-a-date", token="sk-abcdefghijklmnop"),
        )
    rendered = json.dumps(caught.value.context)
    assert "sk-abcdefghijklmnop" not in rendered


def test_validate_document_rejects_unknown_kind() -> None:
    with pytest.raises(SchemaValidationError, match="Unknown schema kind"):
        validate_document("no-such-kind", {})


def test_checked_in_schema_files_match_models() -> None:
    schema_dir = PROJECT_ROOT / "schemas"
    for kind in SCHEMA_MODELS:
        path = schema_dir / f"{kind}.schema.json"
        expected = json.dumps(
            json_schema(kind), indent=2, sort_keys=True, ensure_ascii=False
        ) + "\n"
        assert path.read_text(encoding="utf-8") == expected
