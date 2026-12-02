"""Append-only handoff tests."""

from __future__ import annotations

import asyncio

from factory.agents.handoff import build_handoff, read_handoffs
from factory.domain.orchestrator import Orchestrator
from factory.schemas.enums import EventType, WorkflowStatus
from factory.schemas.result import ResultEnvelope
from factory.schemas.workflow import WorkflowDefinition
from factory.storage import Database, FactoryStore


def _store(tmp_path) -> FactoryStore:
    store = FactoryStore(Database(tmp_path / "factory.db"))
    store.initialize()
    return store


def _workflow() -> WorkflowDefinition:
    return WorkflowDefinition.model_validate(
        {
            "workflow_id": "wf.handoff",
            "name": "Handoff workflow",
            "description": "A planner hands work to a coder.",
            "tasks": [
                {
                    "task_id": "task.plan",
                    "title": "Plan",
                    "role": "planner",
                    "description": "Write the plan.",
                },
                {
                    "task_id": "task.code",
                    "title": "Code",
                    "role": "coder",
                    "description": "Implement the plan.",
                    "depends_on": ["task.plan"],
                },
            ],
        }
    )


def test_completed_task_emits_a_handoff_for_its_dependent(tmp_path) -> None:
    store = _store(tmp_path)
    orchestrator = Orchestrator(store)
    orchestrator.create_workflow(_workflow())

    report = asyncio.run(orchestrator.run_workflow("wf.handoff"))

    assert report.status is WorkflowStatus.COMPLETED
    handoffs = orchestrator.handoffs_for("task.code")
    assert len(handoffs) == 1
    handoff = handoffs[0]
    assert handoff.from_task_id == "task.plan"
    assert handoff.to_task_ids == ("task.code",)
    assert handoff.from_role == "planner"
    assert handoff.to_roles == ("coder",)
    assert handoff.summary == "Dry run: no repository changes were made."
    assert handoff.context["changed_files"] == []

    assert orchestrator.handoffs_for("task.plan") == ()

    events = [
        event
        for event in store.list_events("wf.handoff")
        if event.event_type is EventType.HANDOFF_CREATED
    ]
    assert len(events) == 1
    assert events[0].task_id == "task.plan"
    assert events[0].payload["handoff"]["handoff_id"] == handoff.handoff_id


def test_read_handoffs_filters_by_target_task(tmp_path) -> None:
    store = _store(tmp_path)
    orchestrator = Orchestrator(store)
    orchestrator.create_workflow(_workflow())
    asyncio.run(orchestrator.run_workflow("wf.handoff"))

    code_task = store.get_task("task.code").task
    plan_task = store.get_task("task.plan").task

    assert len(read_handoffs(store, code_task)) == 1
    assert read_handoffs(store, plan_task) == ()


def test_build_handoff_rejects_no_dependents() -> None:
    import pytest

    from factory.schemas.task import TaskEnvelope
    from factory.schemas.result import ResultEnvelope

    now = "2026-11-28T12:00:00+00:00"
    task = TaskEnvelope.model_validate(
        {
            "task_id": "task.a",
            "workflow_id": "wf.test",
            "title": "A",
            "description": "A task.",
            "role": "coder",
            "created_at": now,
            "updated_at": now,
        }
    )
    result = ResultEnvelope.model_validate(
        {
            "task_id": "task.a",
            "attempt": 1,
            "status": "succeeded",
            "summary": "Done.",
            "started_at": now,
            "finished_at": now,
        }
    )
    from datetime import datetime

    with pytest.raises(ValueError):
        build_handoff(
            handoff_id="handoff-x",
            from_task=task,
            to_tasks=(),
            result=result,
            created_at=datetime.fromisoformat(now),
        )
