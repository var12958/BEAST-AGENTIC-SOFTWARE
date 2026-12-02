"""Approval and command-policy tests for the real BEAST autonomous adapter."""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from factory.domain.orchestrator import Orchestrator
from factory.schemas.approval import ApprovalRequest
from factory.schemas.enums import (
    ApprovalKind,
    ApprovalStatus,
    Capability,
    EventType,
)
from factory.schemas.workflow import TaskDefinition, WorkflowDefinition
from factory.storage import Database, FactoryStore
from factory.integrations.beast.autonomous import (
    BeastAutonomousExecutor,
    PersistedApprovalGate,
    _ApprovedValidationRunner,
    _beast_autonomy_limits,
    _factory_planner_prompt,
    _project_test_contract,
)
from factory.integrations.beast.contracts import load_beast_modules

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def _workflow() -> WorkflowDefinition:
    return WorkflowDefinition(
        workflow_id="wf.real",
        name="Real execution",
        description="A gated BEAST task.",
        tasks=(
            TaskDefinition(
                task_id="task.code",
                title="Implement feature",
                role="coder",
                description="Implement and test the requested feature.",
                capabilities=(
                    Capability.FILESYSTEM_READ,
                    Capability.FILESYSTEM_WRITE,
                    Capability.TESTS_EXECUTE,
                ),
                require_validation=True,
            ),
        ),
    )


def _store(tmp_path) -> tuple[FactoryStore, Orchestrator]:
    store = FactoryStore(Database(tmp_path / "factory.db"))
    store.initialize()
    orchestrator = Orchestrator(store)
    orchestrator.create_workflow(_workflow(), now=NOW)
    return store, orchestrator


def _request(permission: str, *, tool: str, target: str) -> SimpleNamespace:
    return SimpleNamespace(
        permission=SimpleNamespace(value=permission),
        tool=tool,
        target=target,
    )


def test_persisted_gate_rejects_unapproved_write_and_command(tmp_path) -> None:
    store, _ = _store(tmp_path)
    task = store.get_task("task.code").task
    gate = PersistedApprovalGate(store)

    write = _request("write", tool="write_file", target="src/app.py")
    command = _request(
        "execute", tool="run_command", target="python -m pytest -q"
    )

    assert asyncio.run(gate.approve(task, write)) is False
    assert asyncio.run(gate.approve(task, command)) is False
    assert [
        event.payload["approved"]
        for event in store.list_events("wf.real")
        if event.event_type is EventType.LOG
    ] == [False, False]


def test_persisted_gate_requires_human_capability_and_exact_command_approval(
    tmp_path,
) -> None:
    store, orchestrator = _store(tmp_path)
    task = store.get_task("task.code").task
    capability_approvals = store.list_approvals(task_id=task.task_id)
    for approval in capability_approvals:
        orchestrator.decide_approval(
            approval.approval_id,
            approved=True,
            decided_by="human:operator",
            now=NOW,
        )

    command = "python -m pytest -q"
    command_request = ApprovalRequest(
        approval_id="approval.pytest",
        workflow_id=task.workflow_id,
        task_id=task.task_id,
        kind=ApprovalKind.COMMAND,
        status=ApprovalStatus.PENDING,
        requested_by="factory.policy",
        reason="Approve this exact validation command.",
        capability=Capability.TESTS_EXECUTE,
        command=command,
        created_at=NOW,
    )
    store.insert_approval(command_request)
    store.append_event(
        workflow_id=task.workflow_id,
        task_id=task.task_id,
        event_type=EventType.APPROVAL_REQUESTED,
        timestamp=NOW,
        payload={"approval_id": command_request.approval_id, "kind": "command"},
    )
    orchestrator.decide_approval(
        command_request.approval_id,
        approved=True,
        decided_by="human:operator",
        now=NOW,
    )

    gate = PersistedApprovalGate(store)
    write = _request("write", tool="write_file", target="src/app.py")
    approved_command = _request("execute", tool="run_command", target=command)
    different_command = _request(
        "execute", tool="run_command", target="python -c pass"
    )

    assert asyncio.run(gate.approve(task, write)) is True
    assert asyncio.run(gate.approve(task, approved_command)) is True
    assert asyncio.run(gate.approve(task, different_command)) is False


def test_persisted_gate_rejects_agent_attributed_approval(tmp_path) -> None:
    store, _ = _store(tmp_path)
    task = store.get_task("task.code").task
    request = ApprovalRequest(
        approval_id="approval.agent",
        workflow_id=task.workflow_id,
        task_id=task.task_id,
        kind=ApprovalKind.CAPABILITY,
        status=ApprovalStatus.APPROVED,
        requested_by="factory.policy",
        reason="Malformed self-approval probe.",
        capability=Capability.FILESYSTEM_WRITE,
        created_at=NOW,
        decided_at=NOW,
        decided_by="agent.coder",
    )
    store.insert_approval(request)

    allowed = asyncio.run(
        PersistedApprovalGate(store).approve(
            task,
            _request("write", tool="write_file", target="src/app.py"),
        )
    )

    assert allowed is False


def test_validation_runner_only_executes_an_exactly_approved_allowlisted_command(
    tmp_path,
) -> None:
    modules = load_beast_modules(Path(__file__).resolve().parents[2] / "BEAST")

    class Approver:
        def __init__(self, approved: bool) -> None:
            self.approved = approved
            self.requests = []

        async def approve(self, request) -> bool:
            self.requests.append(request)
            return self.approved

    command = "python -m pytest -q"
    unknown_approver = Approver(True)
    runner = _ApprovedValidationRunner(
        workspace=tmp_path,
        approver=unknown_approver,
        approval_request_type=lambda **values: SimpleNamespace(**values),
        permission_execute="execute",
        command_outcome_type=modules["beast.core.validation"].CommandOutcome,
        commands={command: (sys.executable, "-c", "print('validation-ok')")},
    )

    unknown = asyncio.run(
        runner.run(SimpleNamespace(command="Remove-Item -Recurse C:\\"), timeout=5)
    )
    assert unknown.rejected is True
    assert unknown_approver.requests == []

    denied_approver = Approver(False)
    runner.approver = denied_approver
    denied = asyncio.run(
        runner.run(SimpleNamespace(command=command), timeout=5)
    )
    assert denied.rejected is True
    assert denied_approver.requests[0].target == command

    approved_approver = Approver(True)
    runner.approver = approved_approver
    passed = asyncio.run(
        runner.run(SimpleNamespace(command=command), timeout=5)
    )
    assert passed.exit_code == 0
    assert "validation-ok" in passed.output
    assert passed.rejected is False


def test_beast_contract_loader_includes_runtime_event_module() -> None:
    source = Path(__file__).resolve().parents[2] / "BEAST"
    modules = load_beast_modules(source)
    events = modules["beast.core.events"]

    assert all(
        hasattr(events, name)
        for name in (
            "TextDelta",
            "RunFinished",
            "PlanStarted",
            "PlanReady",
            "TaskStarted",
            "ToolStarted",
            "ToolFinished",
            "ValidationFinished",
            "DebugAttempt",
        )
    )


def test_project_contract_follows_existing_test_imports(tmp_path) -> None:
    (tmp_path / "models").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "models" / "current_api.py").write_text(
        "class Widget:\n    pass\n", encoding="utf-8"
    )
    (tmp_path / "tests" / "test_api.py").write_text(
        "from models.current_api import Widget\n\n"
        "def test_widget_contract():\n"
        "    assert Widget\n",
        encoding="utf-8",
    )

    context = _project_test_contract(tmp_path)

    assert "models/current_api.py" in context
    assert "tests/test_api.py imports Widget" in context
    assert "Existing test functions that must be preserved" in context
    assert "tests/test_api.py: test_widget_contract" in context
    assert "instead of creating a parallel implementation" in context
    assert "additive, not permission to replace" in context
    assert "valid `def test_...(...):` functions" in context
    assert "do not rewrite or duplicate tests" in context
    assert "complete requested API" in context


def test_factory_planner_prompt_keeps_existing_tests_and_compact_plan() -> None:
    prompt = _factory_planner_prompt("BEAST planner instructions")

    assert prompt.startswith("BEAST planner instructions")
    assert "Prefer at most three cohesive tasks" in prompt
    assert "do not create, rewrite, or replace tests" in prompt
    assert "existing tests already cover" in prompt


def test_beast_run_and_internal_task_timeouts_are_bounded_separately() -> None:
    limits = _beast_autonomy_limits(
        lambda **values: SimpleNamespace(**values),
        timeout_seconds=1_800,
    )

    assert limits.max_run_seconds == 1_800
    assert limits.max_tasks == 4
    assert limits.task_timeout_seconds == 600
    assert limits.command_timeout_seconds == 120

    short_limits = _beast_autonomy_limits(
        lambda **values: SimpleNamespace(**values),
        timeout_seconds=90,
    )
    assert short_limits.max_run_seconds == 90
    assert short_limits.task_timeout_seconds == 90
    assert short_limits.command_timeout_seconds == 90


def test_activity_persists_plan_and_redacted_tool_failure(tmp_path) -> None:
    store, _ = _store(tmp_path)
    task = store.get_task("task.code").task
    beast = Path(__file__).resolve().parents[2] / "BEAST"
    modules = load_beast_modules(beast)
    events = modules["beast.core.events"]
    planner = modules["beast.core.planner"]
    task_manager = modules["beast.core.task_manager"]
    tool_result = modules["beast.tools.base"].ToolResult

    planned_task = task_manager.Task(
        id="t1",
        title="Implement through imported module",
        description="Use the module imported by the tests.",
    )
    plan = planner.Plan(
        goal="Implement the requested API.",
        tasks=(
            planner.PlannedTask(
                id="t1",
                title=planned_task.title,
                description=planned_task.description,
            ),
        ),
    )
    plan_event = events.PlanReady(plan=plan, tasks=(planned_task,))
    failed_tool_event = events.ToolFinished(
        name="edit_file",
        result=tool_result.failure(
            "Could not find that text in task_board.py.",
            content="old_text was not found in task_board.py. password=hunter2",
        ),
    )
    failed_task = planned_task.transition(
        task_manager.TaskStatus.FAILED,
        detail="Edit failed because its old_text did not match.",
    )
    failed_task_event = events.TaskFailed(
        task=failed_task,
        progress=task_manager.TaskProgress.initial(1),
        detail=failed_task.detail,
    )
    executor = object.__new__(BeastAutonomousExecutor)
    executor.store = store
    for event in (plan_event, failed_tool_event, failed_task_event):
        executor._record_activity(task, event, modules)

    payloads = [
        event.payload
        for event in store.list_events(task.workflow_id)
        if event.event_type is EventType.LOG
    ]
    persisted_plan = next(
        payload for payload in payloads if payload["kind"] == "beast.plan_ready"
    )
    failed_tool = next(
        payload
        for payload in payloads
        if payload["kind"] == "beast.tool_finished"
    )
    persisted_failure = next(
        payload for payload in payloads if payload["kind"] == "beast.task_failed"
    )

    assert persisted_plan["tasks"][0]["description"] == planned_task.description
    assert persisted_plan["tasks"][0]["status"] == "PENDING"
    assert failed_tool["ok"] is False
    assert "old_text was not found in task_board.py" in failed_tool["observation"]
    assert "hunter2" not in failed_tool["observation"]
    assert "<redacted>" in failed_tool["observation"]
    assert "old_text did not match" in persisted_failure["failure"]
