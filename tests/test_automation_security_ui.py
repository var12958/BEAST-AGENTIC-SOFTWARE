"""Phase 5–7 automation, governance, and persisted dashboard tests."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from factory.automation.commands import CommandRegistry
from factory.automation.hooks import HookRegistry
from factory.automation.memory import ProjectMemory
from factory.errors import PolicyError, StorageError
from factory.security.policy import CommandValidator, PathContainment, SecretRedactor
from factory.domain.orchestrator import Orchestrator
from factory.schemas.enums import Capability, EventType
from factory.schemas.workflow import TaskDefinition, WorkflowDefinition
from factory.storage import Database, FactoryStore
from factory.ui.dashboard import FactoryDashboard
from factory.evaluation import aggregate_metrics
import sys
from pathlib import Path


def test_project_memory_search_persistence_and_secret_refusal(tmp_path) -> None:
    memory = ProjectMemory(tmp_path)
    saved = memory.save(
        "architecture_decision",
        {"choice": "sqlite"},
        provenance="human",
        project_id="demo",
    )
    assert memory.search("sqlite", project_id="demo")[0]["key"] == "architecture_decision"
    assert saved["kind"] == "decision"
    with pytest.raises(StorageError):
        memory.save("api_token", "ghp_secret", provenance="agent")
    assert len(memory.list(project_id="demo")) == 1


def test_hook_and_command_dispatch(tmp_path) -> None:
    hooks = HookRegistry()
    fired = []

    def sync_hook(payload):
        fired.append(payload["event"])

    hooks.register("workflow.completed", "audit", sync_hook)
    asyncio.run(hooks.dispatch("workflow.completed", {"event": "done"}))
    assert fired == ["done"]

    commands = CommandRegistry()
    commands.register("verify", "Run verification", lambda: "verified")
    assert commands.execute("verify") == "verified"
    assert commands.list()[0].name == "verify"


def test_command_path_and_secret_governance(tmp_path) -> None:
    with pytest.raises(PolicyError, match="Destructive"):
        CommandValidator().validate(("git", "reset", "--hard"))
    assert CommandValidator().validate(("python", "-m", "pytest")) == (
        "python",
        "-m",
        "pytest",
    )
    containment = PathContainment(tmp_path)
    assert containment.resolve("src/app.py").is_relative_to(tmp_path)
    with pytest.raises(PolicyError, match="escapes"):
        containment.resolve("../outside.py")
    assert "<redacted>" in SecretRedactor().redact(
        "secret = hunter2"
    )


def test_dashboard_reads_persisted_state(tmp_path) -> None:
    store = FactoryStore(Database(tmp_path / "factory.db"))
    store.initialize()
    snapshot = FactoryDashboard(store).snapshot()
    assert snapshot["workflows"]["total"] == 0
    assert snapshot["approvals"]["pending_count"] == 0
    assert "Agentic Software Factory" in FactoryDashboard(store).render_text()


def test_dashboard_refreshes_persisted_approvals_and_agent_activity(tmp_path) -> None:
    store = FactoryStore(Database(tmp_path / "factory.db"))
    store.initialize()
    orchestrator = Orchestrator(store)
    orchestrator.create_workflow(
        WorkflowDefinition(
            workflow_id="wf.dashboard",
            name="Dashboard integration",
            description="Observe real persisted status and activity.",
            tasks=(
                TaskDefinition(
                    task_id="task.dashboard",
                    title="Change a project",
                    role="coder",
                    description="Write one project file.",
                    capabilities=(Capability.FILESYSTEM_WRITE,),
                ),
            ),
        )
    )
    dashboard = FactoryDashboard(store)
    pending = dashboard.snapshot()
    assert pending["approvals"]["pending_count"] == 1
    assert pending["workflows"]["active"][0]["status"] == "awaiting_approval"

    store.append_event(
        workflow_id="wf.dashboard",
        task_id="task.dashboard",
        event_type=EventType.LOG,
        timestamp=datetime.now(timezone.utc),
        payload={"kind": "beast.plan_ready", "secret": "token=do-not-show"},
    )
    approval = store.list_approvals(task_id="task.dashboard")[0]
    orchestrator.decide_approval(
        approval.approval_id,
        approved=True,
        decided_by="human:operator",
    )
    refreshed = dashboard.snapshot()

    assert refreshed["approvals"]["pending_count"] == 0
    assert any(
        event["kind"] == "beast.plan_ready"
        for event in refreshed["audit"]["recent"]
    )
    assert any(
        event["event_type"] == "approval.decided"
        for event in refreshed["audit"]["recent"]
    )
    assert "token=do-not-show" not in repr(refreshed)


def test_evaluation_metrics_separate_mock_results() -> None:
    metrics = aggregate_metrics(
        mode="deterministic_mock",
        task_statuses=("completed", "completed", "failed"),
        retried_tasks=1,
        validation_results=("passed", "failed"),
        review_findings=2,
        security_findings=1,
        duration_seconds=12.5,
    )
    assert metrics.completion_rate == 2 / 3
    assert metrics.mode == "deterministic_mock"
    assert metrics.failed_tasks == 1


def test_demo_task_manager_store(tmp_path) -> None:
    demo = tmp_path.parent / "demo-import"
    demo.mkdir(exist_ok=True)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "demo-task-manager"))
    try:
        from app import TaskStore

        store = TaskStore(tmp_path / "tasks.db")
        store.initialize()
        assert store.list() == []
        task = store.create("Ship release")
        assert task["completed"] is False
        assert store.complete(task["id"])
        assert store.list()[0]["completed"] is True
    finally:
        sys.path.pop(0)
