"""Read-only dashboard projections over the real persisted factory state."""

from __future__ import annotations

from typing import Any

from factory.schemas.enums import ApprovalStatus, WorkflowStatus
from factory.storage.store import FactoryStore

_VISIBLE_LOG_KINDS = frozenset(
    {
        "agent_action_approval",
        "beast.debug_attempt",
        "beast.plan_ready",
        "beast.plan_started",
        "beast.run_finished",
        "beast.task_started",
        "beast.tool_finished",
        "beast.tool_started",
        "beast.validation_finished",
    }
)


class FactoryDashboard:
    def __init__(self, store: FactoryStore) -> None:
        self.store = store

    def snapshot(self) -> dict[str, Any]:
        workflows = self.store.list_workflows()
        pending = self.store.list_approvals(status=ApprovalStatus.PENDING)
        by_status = {status.value: 0 for status in WorkflowStatus}
        active_workflows = []
        recent = []
        audit_events = []
        for workflow in workflows:
            by_status[workflow.status.value] += 1
            tasks = [record.to_dict() for record in self.store.list_tasks(workflow.workflow_id)]
            item = {**workflow.to_dict(), "tasks": tasks}
            recent.append(item)
            for event in self.store.list_events(workflow.workflow_id):
                kind = event.payload.get("kind")
                audit_events.append(
                    {
                        "workflow_id": event.workflow_id,
                        "task_id": event.task_id,
                        "sequence": event.sequence,
                        "event_type": event.event_type.value,
                        "timestamp": event.timestamp.isoformat(),
                        "kind": (
                            kind
                            if event.event_type.value == "log"
                            and isinstance(kind, str)
                            and kind in _VISIBLE_LOG_KINDS
                            else None
                        ),
                    }
                )
            if workflow.status in {
                WorkflowStatus.DRAFT,
                WorkflowStatus.AWAITING_APPROVAL,
                WorkflowStatus.RUNNING,
            }:
                active_workflows.append(item)
        return {
            "workflows": {
                "total": len(workflows),
                "by_status": by_status,
                "active": active_workflows,
                "recent": sorted(
                    recent,
                    key=lambda item: item["updated_at"],
                    reverse=True,
                )[:20],
            },
            "approvals": {
                "pending": [
                    approval.model_dump(mode="json") for approval in pending
                ],
                "pending_count": len(pending),
            },
            "audit": {
                "event_count": len(audit_events),
                "recent": sorted(
                    audit_events,
                    key=lambda item: (item["timestamp"], item["sequence"]),
                    reverse=True,
                )[:50],
            },
        }

    def render_text(self) -> str:
        snapshot = self.snapshot()
        lines = [
            "Agentic Software Factory",
            f"Workflows: {snapshot['workflows']['total']} "
            f"(active: {len(snapshot['workflows']['active'])})",
            f"Pending approvals: {snapshot['approvals']['pending_count']}",
            f"Audit events: {snapshot['audit']['event_count']}",
        ]
        for event in snapshot["audit"]["recent"][:10]:
            label = event["kind"] or event["event_type"]
            lines.append(
                f"  [{event['sequence']}] {label} "
                f"({event['workflow_id']})"
            )
        for item in snapshot["workflows"]["recent"]:
            lines.append(
                f"- {item['workflow_id']}: {item['status']} "
                f"(tasks: {item['task_count']})"
            )
        return "\n".join(lines)


__all__ = ["FactoryDashboard"]
