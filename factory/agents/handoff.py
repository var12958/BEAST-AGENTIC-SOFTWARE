"""Append-only handoffs between dependent tasks.

Handoffs are persisted as ``handoff.created`` events rather than a new table.
That keeps the Phase 2 schema and its migration guard untouched while giving a
downstream task an immutable, replayable view of what its dependencies produced.
"""

from __future__ import annotations

from datetime import datetime
from typing import Sequence

from factory.errors import SchemaValidationError
from factory.schemas.common import validate_payload
from factory.schemas.enums import EventType
from factory.schemas.handoff import HandoffEnvelope
from factory.schemas.result import ResultEnvelope
from factory.schemas.task import TaskEnvelope
from factory.storage.store import FactoryStore


def build_handoff(
    *,
    handoff_id: str,
    from_task: TaskEnvelope,
    to_tasks: Sequence[TaskEnvelope],
    result: ResultEnvelope,
    created_at: datetime,
) -> HandoffEnvelope:
    """Create one handoff from a completed task to its dependents."""
    if not to_tasks:
        raise ValueError("a handoff requires at least one dependent task")
    context: dict[str, object] = {
        "status": result.status.value,
        "changed_files": list(result.changed_files),
        "commands_run": list(result.commands_run),
        "validations": [
            {"name": item.name, "status": item.status.value}
            for item in result.validations
        ],
    }
    return HandoffEnvelope.model_validate(
        {
            "handoff_id": handoff_id,
            "workflow_id": from_task.workflow_id,
            "from_task_id": from_task.task_id,
            "to_task_ids": [task.task_id for task in to_tasks],
            "from_role": from_task.role,
            "to_roles": [task.role for task in to_tasks],
            "summary": result.summary,
            "context": context,
            "artifacts": [item.model_dump(mode="json") for item in result.artifacts],
            "created_at": created_at.isoformat(),
        }
    )


def read_handoffs(store: FactoryStore, task: TaskEnvelope) -> tuple[HandoffEnvelope, ...]:
    """Return every persisted handoff addressed to ``task``."""
    found: list[HandoffEnvelope] = []
    for event in store.list_events(task.workflow_id):
        if event.event_type is not EventType.HANDOFF_CREATED:
            continue
        payload = event.payload.get("handoff")
        if not isinstance(payload, dict):
            raise SchemaValidationError(
                "A handoff event does not contain a handoff envelope.",
                context={"event_id": event.event_id},
            )
        model = validate_payload("handoff-envelope", payload, HandoffEnvelope)
        assert isinstance(model, HandoffEnvelope)
        if task.task_id in model.to_task_ids:
            found.append(model)
    return tuple(found)


__all__ = ["build_handoff", "read_handoffs"]
