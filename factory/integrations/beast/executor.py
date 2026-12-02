"""A BEAST-backed task executor.

The executor is the Phase 3 boundary between the durable control plane and a
real local model. It resolves an ECC agent, asks the configured local model for
one JSON proposal, and applies the proposed file writes/edits through BEAST's
own tool registry inside an isolated workspace.

It does not run shell commands, install dependencies, commit, push, or merge.
Those remain human-gated capabilities for later phases. The approver handed to
BEAST only says yes to file writes/edits, and only after the orchestrator has
already granted ``filesystem.write`` for the task.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence

from factory.agents.prompt import FileAction
from factory.agents.runtime import AgentRuntime
from factory.errors import (
    FactoryError,
    ModelUnavailableError,
    SchemaValidationError,
    WorkspaceError,
)
from factory.integrations.beast.contracts import load_beast_modules
from factory.schemas.enums import Capability, ResultStatus
from factory.schemas.handoff import HandoffEnvelope
from factory.schemas.result import ErrorInfo, ResultEnvelope
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import WorkflowDefinition
from factory.workspace.manager import WorkspaceLease, WorkspaceManager


@dataclass(frozen=True, slots=True)
class ApplyOutcome:
    changed_files: tuple[str, ...] = ()
    failures: tuple[str, ...] = ()


class WorkspaceApplier(Protocol):
    async def apply(
        self, actions: Sequence[FileAction], workspace: Path
    ) -> ApplyOutcome: ...


class BeastToolApplier:
    """Apply file actions through BEAST's verified tool registry."""

    def __init__(self, beast_source: Path | str) -> None:
        self.beast_source = Path(beast_source).resolve()
        self._modules: dict[str, Any] | None = None

    def _load(self) -> dict[str, Any]:
        if self._modules is None:
            self._modules = load_beast_modules(self.beast_source)
        return self._modules

    async def apply(
        self, actions: Sequence[FileAction], workspace: Path
    ) -> ApplyOutcome:
        modules = self._load()
        workspace_type = modules["beast.workspace.manager"].Workspace
        context_type = modules["beast.tools.base"].ToolContext
        registry_type = modules["beast.tools.registry"].ToolRegistry

        context = context_type(
            workspace=workspace_type(Path(workspace)),
            approver=_TaskScopedApprover(),
        )
        registry = registry_type.default(context)

        changed: list[str] = []
        failures: list[str] = []
        for action in actions:
            if action.op == "write":
                tool = registry.get("write_file")
                arguments: dict[str, Any] = {
                    "path": action.path,
                    "content": action.content or "",
                }
            else:
                tool = registry.get("edit_file")
                arguments = {
                    "path": action.path,
                    "old_text": action.old_text or "",
                    "new_text": action.new_text or "",
                }
            if tool is None:
                failures.append(f"{action.op} {action.path}: tool is unavailable")
                continue
            try:
                result = await tool.run(arguments)
            except Exception as exc:  # a tool bug must not abort other actions
                failures.append(
                    f"{action.op} {action.path}: {type(exc).__name__}: {exc}"
                )
                continue
            if result.ok:
                if action.path not in changed:
                    changed.append(action.path)
            else:
                failures.append(f"{action.op} {action.path}: {result.summary}")
        return ApplyOutcome(
            changed_files=tuple(changed), failures=tuple(failures)
        )


@dataclass(frozen=True, slots=True)
class _TaskScopedApprover:
    """Approve BEAST file writes that the orchestrator already authorized.

    This object is constructed only by :class:`BeastToolApplier`, which is only
    invoked after the task holds an approved ``filesystem.write`` capability.
    The executor never registers BEAST's command tool, so this approver cannot
    authorize shell execution.
    """

    async def approve(self, request: Any) -> bool:
        return True


class BeastExecutor:
    """Sequential task executor backed by a local model and BEAST tools."""

    name = "beast"

    def __init__(
        self,
        runtime: AgentRuntime,
        workspace_root: Path | str,
        *,
        beast_source: Path | str | None = None,
        applier: WorkspaceApplier | None = None,
        workspace_manager: WorkspaceManager | None = None,
        handoff_provider: Callable[[TaskEnvelope], Sequence[HandoffEnvelope]]
        | None = None,
    ) -> None:
        self.runtime = runtime
        self.workspace_root = Path(workspace_root).expanduser().resolve()
        if applier is None:
            if beast_source is None:
                raise ValueError(
                    "BeastExecutor needs a beast_source or an explicit applier."
                )
            applier = BeastToolApplier(beast_source)
        self.applier = applier
        self.workspace_manager = workspace_manager
        self.handoff_provider = handoff_provider

    async def execute(
        self, task: TaskEnvelope, workflow: WorkflowDefinition
    ) -> ResultEnvelope:
        started = _now()
        handoffs: tuple[HandoffEnvelope, ...] = ()
        if self.handoff_provider is not None:
            try:
                handoffs = tuple(self.handoff_provider(task))
            except Exception as exc:
                return _failure(
                    task,
                    started,
                    code="handoff_error",
                    message="Dependency handoffs could not be read.",
                    details={"error_type": type(exc).__name__},
                )

        try:
            run = await self.runtime.propose(task, workflow, handoffs=handoffs)
        except ModelUnavailableError as exc:
            return _failure(
                task,
                started,
                code="model_unavailable",
                message="No configured local model could answer for this role.",
                details=exc.to_dict(),
            )
        except SchemaValidationError as exc:
            return _failure(
                task,
                started,
                code="proposal_invalid",
                message="The model did not return a valid execution proposal.",
                details=exc.context,
            )
        except FactoryError as exc:
            return _failure(
                task,
                started,
                code=exc.code,
                message=exc.message,
                details=exc.context,
            )
        except Exception as exc:
            return _failure(
                task,
                started,
                code="executor_error",
                message="The agent runtime raised an exception.",
                details={"error_type": type(exc).__name__},
            )

        proposal = run.proposal
        if proposal.actions and Capability.FILESYSTEM_WRITE not in task.capabilities:
            return _failure(
                task,
                started,
                code="capability_not_declared",
                message=(
                    "The model proposed file changes but the task did not declare "
                    "the filesystem.write capability."
                ),
                details={"actions": len(proposal.actions)},
            )

        try:
            lease = self._lease(task, workflow)
        except WorkspaceError as exc:
            return _failure(
                task,
                started,
                code="workspace_error",
                message=exc.message,
                details=exc.context,
            )

        try:
            outcome = await self.applier.apply(proposal.actions, lease.path)
        except Exception as exc:
            return _failure(
                task,
                started,
                code="apply_error",
                message="The workspace applier raised an exception.",
                details={"error_type": type(exc).__name__},
            )

        if outcome.failures:
            return _failure(
                task,
                started,
                code="apply_failed",
                message="One or more file actions failed and were not applied.",
                details={"failures": list(outcome.failures)},
            )

        return ResultEnvelope.model_validate(
            {
                "task_id": task.task_id,
                "attempt": task.attempt,
                "status": ResultStatus.SUCCEEDED.value,
                "summary": proposal.summary[:500],
                "changed_files": list(outcome.changed_files),
                "commands_run": [],
                "validations": [],
                "artifacts": [],
                "started_at": started.isoformat(),
                "finished_at": _now().isoformat(),
                "metadata": {
                    "executor": self.name,
                    "backend": "beast-tools",
                    "dry_run": False,
                    "agent": run.agent.name,
                    "fallback_agent": run.used_fallback_agent,
                    "skills": list(run.skills),
                    "model": run.usage.model,
                    "provider": run.usage.provider,
                    "fallback_model": run.usage.fallback_used,
                    "attempts": list(run.usage.attempts),
                    "actions": len(proposal.actions),
                    "handoffs": [item.handoff_id for item in handoffs],
                    "workspace": str(lease.path),
                    "isolated": lease.isolated,
                },
            }
        )

    def _lease(
        self, task: TaskEnvelope, workflow: WorkflowDefinition
    ) -> WorkspaceLease:
        if self.workspace_manager is not None:
            return self.workspace_manager.prepare(task, workflow)
        return WorkspaceLease(
            task_id=task.task_id,
            path=self.workspace_root,
            isolated=False,
        )


def _failure(
    task: TaskEnvelope,
    started: datetime,
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    retryable: bool = False,
) -> ResultEnvelope:
    return ResultEnvelope.model_validate(
        {
            "task_id": task.task_id,
            "attempt": task.attempt,
            "status": ResultStatus.FAILED.value,
            "summary": message[:500],
            "error": ErrorInfo(
                code=code,
                message=message[:500],
                retryable=retryable,
                details=details or {},
            ).model_dump(mode="json"),
            "started_at": started.isoformat(),
            "finished_at": _now().isoformat(),
            "metadata": {
                "executor": BeastExecutor.name,
                "backend": "beast-tools",
                "dry_run": False,
            },
        }
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


__all__ = [
    "ApplyOutcome",
    "BeastExecutor",
    "BeastToolApplier",
    "WorkspaceApplier",
]
