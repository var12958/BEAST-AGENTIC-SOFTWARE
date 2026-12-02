"""Terminal dashboard tests for the live ECC agent registry."""

from __future__ import annotations

from factory.config import load_config
from factory.ecc.models import ComponentKind
from factory.ecc.registry import EccRegistry
from factory.schemas.enums import TaskStatus
from factory.schemas.task import TaskEnvelope
from factory.ui.agent_registry import AgentRegistryDashboard
from tests.conftest import REAL_ECC


def test_dashboard_renders_every_registered_agent_and_statuses() -> None:
    registry = EccRegistry.discover(REAL_ECC, verify=True)
    policy = load_config().model_policy

    dashboard = AgentRegistryDashboard(registry, policy)
    output = dashboard.render_text()
    groups = dashboard.snapshot()["groups"]

    assert len(registry.by_kind(ComponentKind.AGENT)) == 25
    assert "Registered: 25" in output
    assert "Available: 24" in output
    assert "Degraded: 1" in output
    assert "! docs-lookup" in output
    assert "!! DEGRADED" in output
    assert "Default configured model: qwen3:8b" in output
    assert "No tasks are currently recorded as running or validating." in output
    assert "Development and implementation" in groups
    assert any(
        agent["name"] == "build-error-resolver"
        for agent in groups["Development and implementation"]
    )
    for agent in registry.by_kind(ComponentKind.AGENT):
        assert agent.name in output


def test_dashboard_separates_active_task_from_registry(
    factory_project,
) -> None:
    registry = EccRegistry.discover(REAL_ECC, verify=True)
    policy = load_config(factory_project).model_policy
    task = TaskEnvelope.model_validate(
        {
            "task_id": "task.active",
            "workflow_id": "workflow.active",
            "title": "Implement the feature",
            "description": "Implement the requested feature.",
            "role": "coder",
            "status": TaskStatus.RUNNING.value,
            "created_at": "2026-11-30T12:00:00+00:00",
            "updated_at": "2026-11-30T12:00:00+00:00",
        }
    )

    dashboard = AgentRegistryDashboard(
        registry,
        policy,
        active_tasks=(task,),
    )
    snapshot = dashboard.snapshot()
    output = dashboard.render_text()

    assert snapshot["registered_agents"] == 25
    assert snapshot["active_executions"][0]["agent"] == "tdd-guide"
    assert snapshot["active_executions"][0]["status"] == "running"
    assert "ACTIVE EXECUTIONS" in output
    assert "tdd-guide" in output
    assert "task.active" in output
