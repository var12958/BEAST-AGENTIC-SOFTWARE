"""Task execution boundary.

Phase 2 ships a clearly labelled dry-run executor. A BEAST-backed executor is a
later phase; it must satisfy the same protocol and must not bypass approvals.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol

from factory.schemas.result import ResultEnvelope
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import WorkflowDefinition


class TaskExecutor(Protocol):
    async def execute(
        self, task: TaskEnvelope, workflow: WorkflowDefinition
    ) -> ResultEnvelope: ...


class DryRunExecutor:
    """Deterministic no-op executor used to exercise the control plane safely."""

    name = "dry-run"

    async def execute(
        self, task: TaskEnvelope, workflow: WorkflowDefinition
    ) -> ResultEnvelope:
        now = datetime.now(timezone.utc)
        return ResultEnvelope.model_validate(
            {
                "task_id": task.task_id,
                "attempt": task.attempt,
                "status": "succeeded",
                "summary": "Dry run: no repository changes were made.",
                "started_at": now.isoformat(),
                "finished_at": now.isoformat(),
                "metadata": {
                    "dry_run": True,
                    "executor": self.name,
                    "workflow_id": workflow.workflow_id,
                },
            }
        )


__all__ = ["DryRunExecutor", "TaskExecutor"]
