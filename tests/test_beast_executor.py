"""BEAST-backed executor tests using a fake applier and mock model."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from factory.agents.runtime import AgentRuntime
from factory.config import ModelPolicy, ModelRoleConfig
from factory.errors import ModelUnavailableError
from factory.integrations.beast.executor import ApplyOutcome, BeastExecutor
from factory.models.client import MockModelClient, ModelClient
from factory.models.router import ModelRouter
from factory.schemas.enums import ResultStatus
from factory.schemas.handoff import HandoffEnvelope
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import WorkflowDefinition
from factory.workspace.manager import WorkspaceManager

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def _policy() -> ModelPolicy:
    return ModelPolicy(
        default_policy="local_first",
        roles={
            "default": ModelRoleConfig(
                role="default", provider="ollama", model="default:1b"
            ),
            "coder": ModelRoleConfig(
                role="coder", provider="ollama", model="coder:8b"
            ),
        },
    )


def _task(
    *,
    capabilities: tuple[str, ...] = ("filesystem.read", "filesystem.write"),
    isolation: str = "shared",
    metadata: dict | None = None,
) -> TaskEnvelope:
    return TaskEnvelope.model_validate(
        {
            "task_id": "task.a",
            "workflow_id": "wf.test",
            "title": "Implement the parser",
            "description": "Add a strict parser.",
            "role": "coder",
            "status": "ready",
            "capabilities": list(capabilities),
            "workspace": {"workspace_id": "ws-a", "isolation": isolation},
            "attempt": 1,
            "created_at": NOW.isoformat(),
            "updated_at": NOW.isoformat(),
            "metadata": metadata or {},
        }
    )


def _workflow() -> WorkflowDefinition:
    return WorkflowDefinition.model_validate(
        {
            "workflow_id": "wf.test",
            "name": "Test workflow",
            "description": "A workflow for executor tests.",
            "tasks": [
                {
                    "task_id": "task.a",
                    "title": "Implement the parser",
                    "role": "coder",
                    "description": "Add a strict parser.",
                }
            ],
        }
    )


class FakeApplier:
    def __init__(self, failures: tuple[str, ...] = ()) -> None:
        self.failures = failures
        self.calls: list[tuple[tuple, object]] = []

    async def apply(self, actions, workspace):
        self.calls.append((tuple(actions), workspace))
        return ApplyOutcome(
            changed_files=tuple(action.path for action in actions),
            failures=self.failures,
        )


class FailingClient(ModelClient):
    name = "failing"

    async def complete(self, model, messages, *, timeout=300.0):
        raise ModelUnavailableError("no local model", context={"model": model})


def _runtime(text: str, client: ModelClient | None = None) -> tuple[AgentRuntime, object]:
    selected = client or MockModelClient({"coder:8b": text})
    return AgentRuntime(ModelRouter(_policy(), selected)), selected


def _executor(runtime, applier, tmp_path, **kwargs) -> BeastExecutor:
    return BeastExecutor(
        runtime,
        tmp_path,
        applier=applier,
        **kwargs,
    )


def test_successful_write_proposal(tmp_path) -> None:
    applier = FakeApplier()
    runtime, client = _runtime(
        '{"summary": "Wrote the parser.", "actions": [{"op": "write", '
        '"path": "src/parser.py", "content": "x = 1\\n"}]}'
    )
    result = asyncio.run(
        _executor(runtime, applier, tmp_path).execute(_task(), _workflow())
    )

    assert result.status is ResultStatus.SUCCEEDED
    assert result.summary == "Wrote the parser."
    assert result.changed_files == ("src/parser.py",)
    assert result.metadata["executor"] == "beast"
    assert result.metadata["backend"] == "beast-tools"
    assert result.metadata["dry_run"] is False
    assert result.metadata["fallback_agent"] is True
    assert len(applier.calls) == 1
    assert applier.calls[0][1] == tmp_path.resolve()
    assert len(client.calls) == 1


def test_write_without_capability_fails_closed(tmp_path) -> None:
    applier = FakeApplier()
    runtime, _ = _runtime(
        '{"summary": "Wrote it.", "actions": [{"op": "write", '
        '"path": "src/parser.py", "content": "x"}]}'
    )
    result = asyncio.run(
        _executor(runtime, applier, tmp_path).execute(
            _task(capabilities=("filesystem.read",)), _workflow()
        )
    )

    assert result.status is ResultStatus.FAILED
    assert result.error is not None
    assert result.error.code == "capability_not_declared"
    assert applier.calls == []


def test_invalid_proposal_is_recorded_as_failure(tmp_path) -> None:
    applier = FakeApplier()
    runtime, _ = _runtime("I changed the file successfully.")
    result = asyncio.run(
        _executor(runtime, applier, tmp_path).execute(_task(), _workflow())
    )

    assert result.status is ResultStatus.FAILED
    assert result.error is not None
    assert result.error.code == "proposal_invalid"
    assert applier.calls == []


def test_unavailable_model_is_recorded_as_failure(tmp_path) -> None:
    applier = FakeApplier()
    runtime, _ = _runtime("", client=FailingClient())
    result = asyncio.run(
        _executor(runtime, applier, tmp_path).execute(_task(), _workflow())
    )

    assert result.status is ResultStatus.FAILED
    assert result.error is not None
    assert result.error.code == "model_unavailable"
    assert result.error.retryable is False
    assert applier.calls == []


def test_applier_failure_is_recorded_as_failure(tmp_path) -> None:
    applier = FakeApplier(failures=("write src/parser.py: permission denied",))
    runtime, _ = _runtime(
        '{"summary": "Wrote it.", "actions": [{"op": "write", '
        '"path": "src/parser.py", "content": "x"}]}'
    )
    result = asyncio.run(
        _executor(runtime, applier, tmp_path).execute(_task(), _workflow())
    )

    assert result.status is ResultStatus.FAILED
    assert result.error is not None
    assert result.error.code == "apply_failed"
    assert result.error.details["failures"] == [
        "write src/parser.py: permission denied"
    ]


def test_handoffs_are_passed_to_the_prompt(tmp_path) -> None:
    applier = FakeApplier()
    runtime, client = _runtime('{"summary": "Done.", "actions": []}')
    handoff = HandoffEnvelope.model_validate(
        {
            "handoff_id": "handoff-1",
            "workflow_id": "wf.test",
            "from_task_id": "task.z",
            "to_task_ids": ["task.a"],
            "from_role": "planner",
            "to_roles": ["coder"],
            "summary": "The plan is ready.",
            "context": {"changed_files": ["docs/plan.md"]},
            "created_at": NOW.isoformat(),
        }
    )
    executor = _executor(
        runtime,
        applier,
        tmp_path,
        handoff_provider=lambda task: (handoff,),
    )
    result = asyncio.run(executor.execute(_task(), _workflow()))

    assert result.status is ResultStatus.SUCCEEDED
    assert result.metadata["handoffs"] == ["handoff-1"]
    messages = client.calls[0][1]
    assert "The plan is ready." in messages[1]["content"]
    assert "docs/plan.md" in messages[1]["content"]


def test_workspace_error_is_recorded_as_failure(tmp_path) -> None:
    applier = FakeApplier()
    runtime, _ = _runtime('{"summary": "Done.", "actions": []}')
    target = tmp_path / "target"
    target.mkdir()
    manager = WorkspaceManager(tmp_path / "workspaces", target_root=target)
    executor = _executor(
        runtime, applier, target, workspace_manager=manager
    )

    result = asyncio.run(
        executor.execute(
            _task(capabilities=("filesystem.write",), isolation="worktree"),
            _workflow(),
        )
    )

    assert result.status is ResultStatus.FAILED
    assert result.error is not None
    assert result.error.code == "workspace_error"
    assert applier.calls == []
