"""Phase 4 SDLC artifacts and real validation command tests."""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone

import pytest

from factory.sdlc.artifacts import (
    RequirementsArtifact,
    ReviewFinding,
    SecurityFinding,
)
from factory.sdlc.manager import SdlcManager
from factory.sdlc.validation import ValidationRunner
from factory.schemas.enums import EventType, WorkflowStatus
from factory.schemas.workflow import TaskDefinition, WorkflowDefinition
from factory.storage import Database, FactoryStore

NOW = datetime(2026, 11, 28, tzinfo=timezone.utc)


class StepClock:
    def __init__(self) -> None:
        self.current = NOW

    def __call__(self) -> datetime:
        value = self.current
        self.current += timedelta(seconds=1)
        return value


class SequentialIds:
    def __init__(self) -> None:
        self.count = 0

    def __call__(self, prefix: str) -> str:
        self.count += 1
        return f"{prefix}-{self.count}"


def _store(tmp_path) -> FactoryStore:
    store = FactoryStore(Database(tmp_path / "factory.db"))
    store.initialize()
    definition = WorkflowDefinition.model_validate(
        {
            "workflow_id": "wf.sdlc",
            "name": "SDLC",
            "description": "SDLC artifact test.",
            "tasks": [
                {
                    "task_id": "task.a",
                    "title": "Task",
                    "description": "One task.",
                    "role": "coder",
                }
            ],
        }
    )
    store.insert_workflow(definition, status=WorkflowStatus.DRAFT, created_at=NOW)
    return store


def test_requirements_persist_and_revision_decision(tmp_path) -> None:
    store = _store(tmp_path)
    manager = SdlcManager(
        store, clock=StepClock(), id_factory=SequentialIds()
    )
    record = manager.save_requirements(
        "wf.sdlc",
        description="Build a task app.",
        functional=("Create tasks.",),
        risks=("Scope growth.",),
        clarification_questions=("Which database?",),
        status="pending_approval",
    )
    assert record.kind == "requirements"
    assert store.get_artifact(record.artifact_id).payload["functional"] == [
        "Create tasks."
    ]

    updated = manager.approve_requirements(
        "wf.sdlc",
        artifact_id=record.artifact_id,
        approved=True,
        actor="human",
        comment="approved",
    )
    assert updated.status == "approved"
    assert any(
        event.event_type is EventType.REQUIREMENTS_APPROVED
        for event in store.list_events("wf.sdlc")
    )


def test_architecture_persist_and_gate(tmp_path) -> None:
    store = _store(tmp_path)
    manager = SdlcManager(store, clock=StepClock(), id_factory=SequentialIds())
    record = manager.save_architecture(
        "wf.sdlc",
        summary="Three-tier web application.",
        components=({"name": "api", "responsibility": "HTTP"},),
        security_considerations=("Authentication required.",),
        status="pending_approval",
    )
    updated = manager.approve_architecture(
        "wf.sdlc",
        artifact_id=record.artifact_id,
        approved=True,
        actor="architect",
    )
    assert updated.status == "approved"


def test_decomposition_rejects_cycle(tmp_path) -> None:
    store = _store(tmp_path)
    manager = SdlcManager(store, clock=StepClock(), id_factory=SequentialIds())
    a = TaskDefinition.model_validate(
        {
            "task_id": "task.a",
            "title": "A",
            "description": "Task A.",
            "role": "coder",
            "depends_on": ["task.b"],
        }
    )
    b = TaskDefinition.model_validate(
        {
            "task_id": "task.b",
            "title": "B",
            "description": "Task B.",
            "role": "coder",
            "depends_on": ["task.a"],
        }
    )
    with pytest.raises(ValueError, match="cycle"):
        manager.save_decomposition("wf.sdlc", tasks=(a, b))


def test_review_and_security_findings_are_persisted(tmp_path) -> None:
    store = _store(tmp_path)
    manager = SdlcManager(store, clock=StepClock(), id_factory=SequentialIds())
    review = ReviewFinding(
        finding_id="rev-1",
        severity="medium",
        category="maintainability",
        title="Add error handling",
        description="The handler needs a stable error path.",
    )
    security = SecurityFinding(
        finding_id="sec-1",
        severity="high",
        category="authorization",
        title="Missing authorization",
        description="The endpoint does not verify ownership.",
        cwe="CWE-862",
    )
    assert len(manager.save_review_findings("wf.sdlc", (review,))) == 1
    assert len(manager.save_security_findings("wf.sdlc", (security,))) == 1
    assert len(store.list_artifacts("wf.sdlc", kind="review")) == 1
    assert len(store.list_artifacts("wf.sdlc", kind="security")) == 1


def test_validation_runner_executes_real_command(tmp_path) -> None:
    result = asyncio.run(
        ValidationRunner(timeout_seconds=5).run(
            (sys.executable, "-c", "print('validation-ok')"),
            cwd=tmp_path,
        )
    )
    assert result.exit_code == 0
    assert result.stdout.strip() == "validation-ok"
    assert result.timed_out is False


def test_validation_runner_cancellation_stops_subprocess(tmp_path) -> None:
    started = tmp_path / "started"
    finished = tmp_path / "finished"
    code = (
        "import time; from pathlib import Path; "
        f"Path({str(started)!r}).touch(); time.sleep(0.5); "
        f"Path({str(finished)!r}).touch()"
    )

    async def cancel_after_start() -> None:
        task = asyncio.create_task(
            ValidationRunner(timeout_seconds=5).run(
                (sys.executable, "-c", code),
                cwd=tmp_path,
            )
        )
        deadline = asyncio.get_running_loop().time() + 5
        while not started.exists():
            if task.done():
                await task
            if asyncio.get_running_loop().time() >= deadline:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise AssertionError("The validation subprocess did not start.")
            await asyncio.sleep(0.01)

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.6)

    asyncio.run(cancel_after_start())
    assert not finished.exists()


def test_test_run_documentation_and_final_approval_are_persisted(tmp_path) -> None:
    store = _store(tmp_path)
    manager = SdlcManager(store, clock=StepClock(), id_factory=SequentialIds())

    test_result = asyncio.run(
        ValidationRunner(timeout_seconds=5).run(
            (sys.executable, "-c", "print('ok')"),
            cwd=tmp_path,
        )
    )
    test_record = manager.save_test_run("wf.sdlc", command_result=test_result)
    docs_record = manager.save_documentation(
        "wf.sdlc",
        summary="Factory documentation.",
        files=("README.md",),
        known_limitations=("No OS sandbox.",),
    )
    final_record = manager.record_final_approval(
        "wf.sdlc", approved=False, actor="human", comment="Needs review"
    )

    assert test_record.status == "passed"
    assert docs_record.status == "complete"
    assert final_record.status == "rejected"
