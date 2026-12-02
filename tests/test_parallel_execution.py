"""Orchestrator parallel-execution safety tests."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from factory.domain.orchestrator import Orchestrator
from factory.domain.policy import ApprovalPolicy
from factory.schemas.enums import Capability, ResultStatus, WorkflowStatus
from factory.schemas.result import ResultEnvelope
from factory.schemas.workflow import WorkflowDefinition
from factory.storage import Database, FactoryStore

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


class ConcurrencyProbe:
    name = "probe"

    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0

    async def execute(self, task, workflow):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0.05)
        self.active -= 1
        now = datetime.now(timezone.utc)
        return ResultEnvelope.model_validate(
            {
                "task_id": task.task_id,
                "attempt": task.attempt,
                "status": ResultStatus.SUCCEEDED.value,
                "summary": f"Completed {task.task_id}.",
                "started_at": now.isoformat(),
                "finished_at": now.isoformat(),
            }
        )


def _store(tmp_path) -> FactoryStore:
    store = FactoryStore(Database(tmp_path / "factory.db"))
    store.initialize()
    return store


def _workflow(*, isolation: str, max_parallel: int = 2) -> WorkflowDefinition:
    return WorkflowDefinition.model_validate(
        {
            "workflow_id": "wf.parallel",
            "name": "Parallel workflow",
            "description": "Two independent tasks.",
            "max_parallel": max_parallel,
            "tasks": [
                {
                    "task_id": "task.a",
                    "title": "First task",
                    "role": "coder",
                    "description": "Do the first thing.",
                    "isolation": isolation,
                },
                {
                    "task_id": "task.b",
                    "title": "Second task",
                    "role": "coder",
                    "description": "Do the second thing.",
                    "isolation": isolation,
                },
            ],
        }
    )


def _orchestrator(store, executor) -> Orchestrator:
    return Orchestrator(
        store,
        executor=executor,
        policy=ApprovalPolicy(auto_approved=frozenset(Capability)),
    )


def test_worktree_tasks_run_concurrently(tmp_path) -> None:
    store = _store(tmp_path)
    probe = ConcurrencyProbe()
    orchestrator = _orchestrator(store, probe)
    orchestrator.create_workflow(_workflow(isolation="worktree"))

    report = asyncio.run(orchestrator.run_workflow("wf.parallel"))

    assert report.status is WorkflowStatus.RUNNING
    assert report.executed == ("task.a", "task.b")
    assert probe.max_active == 2
    assert store.get_task("task.a").status.value == "awaiting_merge"
    assert store.get_task("task.b").status.value == "awaiting_merge"

    orchestrator.submit_merge(
        "task.a", merged=True, actor="human", comment="approved"
    )
    orchestrator.submit_merge(
        "task.b", merged=True, actor="human", comment="approved"
    )
    final = asyncio.run(orchestrator.run_workflow("wf.parallel"))
    assert final.status is WorkflowStatus.COMPLETED


def test_shared_tasks_stay_sequential(tmp_path) -> None:
    store = _store(tmp_path)
    probe = ConcurrencyProbe()
    orchestrator = _orchestrator(store, probe)
    orchestrator.create_workflow(_workflow(isolation="shared"))

    report = asyncio.run(orchestrator.run_workflow("wf.parallel"))

    assert report.status is WorkflowStatus.COMPLETED
    assert report.executed == ("task.a", "task.b")
    assert probe.max_active == 1
