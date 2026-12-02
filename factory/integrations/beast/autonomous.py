"""Factory adapter for BEAST's bounded autonomous coding engine."""

from __future__ import annotations

import asyncio
import ast
import json
import logging
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Sequence

from factory.config import ModelPolicy
from factory.ecc.agents import AgentCatalog
from factory.errors import (
    ComponentNotFoundError,
    ExecutionError,
    ModelUnavailableError,
    WorkspaceError,
)
from factory.integrations.beast.contracts import load_beast_modules, verify_contracts
from factory.schemas.approval import ApprovalRequest
from factory.schemas.enums import (
    ApprovalKind,
    ApprovalStatus,
    Capability,
    EventType,
    ResultStatus,
    ValidationStatus,
)
from factory.schemas.handoff import HandoffEnvelope
from factory.schemas.result import ErrorInfo, ResultEnvelope, ValidationOutcome
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import WorkflowDefinition
from factory.security.policy import SecretRedactor
from factory.sdlc.validation import ValidationRunner
from factory.storage.store import FactoryStore
from factory.workspace.manager import WorkspaceLease, WorkspaceManager

logger = logging.getLogger(__name__)

ApprovalGate = Callable[[TaskEnvelope, Any], Awaitable[bool]]
HandoffProvider = Callable[[TaskEnvelope], Sequence[HandoffEnvelope]]
_BEAST_TASK_TIMEOUT_SECONDS = 600.0


class PersistedApprovalGate:
    """Grant BEAST tools only capabilities explicitly approved in the store.

    Shell execution is limited to exact, separately approved validation
    commands. BEAST's model-facing tool registry does not expose a shell tool.
    """

    def __init__(self, store: FactoryStore) -> None:
        self.store = store
        self._redactor = SecretRedactor()

    async def approve(self, task: TaskEnvelope, request: Any) -> bool:
        if request.permission.value == "read":
            return True

        approvals = self.store.list_approvals(
            workflow_id=task.workflow_id,
            task_id=task.task_id,
            status=ApprovalStatus.APPROVED,
        )
        if request.permission.value == "write":
            required = Capability.FILESYSTEM_WRITE
            command_approval = None
        elif request.permission.value == "execute":
            required = Capability.TESTS_EXECUTE
            command_approval = next(
                (
                    item
                    for item in approvals
                    if item.kind is ApprovalKind.COMMAND
                    and item.command == request.target
                    and item.capability is required
                    and _is_human_decision(item)
                ),
                None,
            )
        else:
            return self._record(task, request, approved=False, actor=None)

        capability_approval = next(
            (
                item
                for item in approvals
                if item.capability is required
                and item.kind is ApprovalKind.CAPABILITY
                and _is_human_decision(item)
            ),
            None,
        )
        approved = capability_approval is not None
        actor = capability_approval.decided_by if capability_approval else None
        if request.permission.value == "execute":
            approved = approved and command_approval is not None
            if command_approval is not None:
                actor = command_approval.decided_by
        return self._record(task, request, approved=approved, actor=actor)

    def _record(
        self,
        task: TaskEnvelope,
        request: Any,
        *,
        approved: bool,
        actor: str | None,
    ) -> bool:
        target = self._redactor.redact(str(request.target)).strip()
        self.store.append_event(
            workflow_id=task.workflow_id,
            task_id=task.task_id,
            event_type=EventType.LOG,
            timestamp=datetime.now(timezone.utc),
            payload={
                "kind": "agent_action_approval",
                "tool": str(request.tool),
                "target": target[:500],
                "approved": approved,
                "approved_by": actor,
            },
        )
        return approved


class _ApprovedValidationRunner:
    def __init__(
        self,
        *,
        workspace: Path,
        approver: Any,
        approval_request_type: type[Any],
        permission_execute: Any,
        command_outcome_type: type[Any],
        commands: Mapping[str, tuple[str, ...]],
    ) -> None:
        self.workspace = workspace
        self.approver = approver
        self.approval_request_type = approval_request_type
        self.permission_execute = permission_execute
        self.command_outcome_type = command_outcome_type
        self.commands = dict(commands)

    async def run(self, command: Any, *, timeout: float) -> Any:
        command_line = str(command.command)
        argv = self.commands.get(command_line)
        if argv is None:
            return self.command_outcome_type(
                exit_code=None,
                output="Validation command is not allowlisted.",
                rejected=True,
                timed_out=False,
            )

        request = self.approval_request_type(
            tool="run_command",
            permission=self.permission_execute,
            target=command_line,
            action="Run an allowlisted validation command",
            detail=f"Working directory: {self.workspace}",
        )
        if await self.approver.approve(request) is not True:
            return self.command_outcome_type(
                exit_code=None,
                output="The validation command was not approved.",
                rejected=True,
                timed_out=False,
            )

        result = await ValidationRunner(timeout_seconds=timeout).run(
            argv, cwd=self.workspace
        )
        return self.command_outcome_type(
            exit_code=result.exit_code,
            output=(result.stdout + result.stderr)[:8_000],
            rejected=False,
            timed_out=result.timed_out,
        )


class BeastAutonomousExecutor:
    """Run tasks through BEAST's real AutonomousRunner and persist its activity."""

    name = "beast-autonomous"

    def __init__(
        self,
        store: FactoryStore,
        *,
        workspace_root: Path | str,
        model_candidates: Sequence[str] = (),
        approval_gate: ApprovalGate,
        model_policy: ModelPolicy | None = None,
        allow_cloud: bool = False,
        catalog: AgentCatalog | None = None,
        validation_commands: Mapping[str, tuple[str, ...]] | None = None,
        base_url: str | None = None,
        workspace_manager: WorkspaceManager | None = None,
        handoff_provider: HandoffProvider | None = None,
    ) -> None:
        self.store = store
        self.workspace_root = Path(workspace_root).expanduser().resolve()
        self.model_candidates = tuple(model_candidates)
        self.model_policy = model_policy
        self.allow_cloud = allow_cloud
        self.approval_gate = approval_gate
        self.catalog = catalog
        self.validation_commands = dict(validation_commands or {})
        self.base_url = base_url
        self.workspace_manager = workspace_manager
        self.handoff_provider = handoff_provider
        if not self.model_candidates and self.model_policy is None:
            raise ValueError("A model policy or at least one model candidate is required.")
        if not allow_cloud and any(
            model.strip().lower().endswith(":cloud")
            for model in self.model_candidates
        ):
            raise ValueError("Cloud model candidates require explicit opt-in.")
        if not self.workspace_root.is_dir():
            raise WorkspaceError(
                "The BEAST workspace does not exist.",
                context={"workspace": str(self.workspace_root)},
            )
        verify_contracts().assert_ok()
        self._modules: dict[str, Any] | None = None

    async def execute(
        self, task: TaskEnvelope, workflow: WorkflowDefinition
    ) -> ResultEnvelope:
        started = datetime.now(timezone.utc)
        client = None
        owned_client = False
        try:
            handoffs = (
                tuple(self.handoff_provider(task))
                if self.handoff_provider is not None
                else ()
            )
        except Exception as exc:
            return _failure(
                task,
                started,
                code="handoff_error",
                message="Dependency handoffs could not be read.",
                details={"error_type": type(exc).__name__},
            )
        try:
            modules = self._load()
            client_type = modules["beast.ollama.client"].OllamaClient
            client = client_type(
                base_url=self.base_url,
                timeout=max(30.0, task.timeout_seconds),
            )
            owned_client = True
            lease = self._lease(task, workflow)
            model, supports_tools = await self._select_model(client, task)
            result = await self._run(
                task,
                workflow,
                modules,
                client,
                model,
                supports_tools,
                started,
                lease.path,
                lease.isolated,
                handoffs,
            )
            return result
        except asyncio.CancelledError:
            raise
        except (ExecutionError, WorkspaceError, ModelUnavailableError) as exc:
            return _failure(
                task,
                started,
                code=exc.code,
                message=exc.message,
                details=exc.context,
            )
        except Exception as exc:
            logger.exception("BEAST autonomous execution failed for %s", task.task_id)
            return _failure(
                task,
                started,
                code="beast_autonomous_error",
                message="BEAST's autonomous engine failed before completing the task.",
                details={
                    "error_type": type(exc).__name__,
                    "error": _safe_activity_text(str(exc), limit=2_000),
                },
            )
        finally:
            if owned_client and client is not None:
                await client.close()

    async def _run(
        self,
        task: TaskEnvelope,
        workflow: WorkflowDefinition,
        modules: dict[str, Any],
        client: Any,
        model: str,
        supports_tools: bool | None,
        started: datetime,
        workspace_path: Path,
        workspace_isolated: bool,
        handoffs: Sequence[HandoffEnvelope],
    ) -> ResultEnvelope:
        workspace_type = modules["beast.workspace.manager"].Workspace
        permission = modules["beast.tools.base"].Permission
        context_type = modules["beast.tools.base"].ToolContext
        registry_type = modules["beast.tools.registry"].ToolRegistry
        tool_types = modules["beast.tools.registry"].BUILTIN_TOOLS
        task_approver = _TaskApprover(task, self.approval_gate)
        workspace = workspace_type(workspace_path)
        limits = _beast_autonomy_limits(
            modules["beast.core.autonomy"].AutonomyLimits,
            timeout_seconds=task.timeout_seconds,
        )
        allowed_types = tuple(
            tool_type
            for tool_type in tool_types
            if tool_type.name != "run_command"
            and (
                tool_type.permission is not permission.WRITE
                or Capability.FILESYSTEM_WRITE in task.capabilities
            )
        )

        with tempfile.TemporaryDirectory(prefix="asf-beast-run-") as backup_dir:
            tracker = modules["beast.core.changes"].ChangeTracker(
                workspace_path, backup_dir=Path(backup_dir)
            )
            tool_context = context_type(
                workspace=workspace,
                approver=task_approver,
                command_timeout=limits.command_timeout_seconds,
                changes=tracker,
            )
            registry = registry_type(
                tool_type(tool_context) for tool_type in allowed_types
            )
            role_context, agent_name, skills = self._agent_context(task)
            system_prompt = (
                modules["beast.core.autonomy"].AUTONOMOUS_SYSTEM
                + "\n\nFactory-selected ECC agent:\n"
                + role_context
            )

            def agent_factory() -> Any:
                return modules["beast.core.agent"].Agent(
                    client,
                    model,
                    system_prompt=system_prompt,
                    tools=registry,
                    max_iterations=limits.max_agent_iterations,
                )

            planner_module = modules["beast.core.planner"]
            planner = planner_module.TaskPlanner(
                client,
                model,
                max_tasks=limits.max_tasks,
                system_prompt=_factory_planner_prompt(
                    planner_module.PLANNER_SYSTEM
                ),
            )
            command_runner = _ApprovedValidationRunner(
                workspace=workspace_path,
                approver=task_approver,
                approval_request_type=modules["beast.tools.base"].ApprovalRequest,
                permission_execute=permission.EXECUTE,
                command_outcome_type=modules["beast.core.validation"].CommandOutcome,
                commands=(
                    self.validation_commands
                    if Capability.TESTS_EXECUTE in task.capabilities
                    else {}
                ),
            )
            runner = modules["beast.core.autonomy"].AutonomousRunner(
                client,
                model,
                workspace=workspace,
                approver=task_approver,
                tracker=tracker,
                limits=limits,
                planner=planner,
                command_runner=command_runner,
                agent_factory=agent_factory,
                supports_tools=supports_tools,
            )
            final_summary = None
            text: list[str] = []
            event_count = 0
            validation_outcomes: list[ValidationOutcome] = []
            project_context = _project_test_contract(workspace_path)
            request = task.description
            if project_context:
                request = f"{request}\n\n{project_context}"
            handoff_context = _handoff_context(handoffs)
            if handoff_context:
                request = f"{request}\n\n{handoff_context}"
            async for event in runner.run(
                request,
                context=(
                    f"Factory workflow: {workflow.name} ({workflow.workflow_id})\n"
                    f"Factory task: {task.title} ({task.task_id})\n"
                    f"{role_context}\n"
                    f"{handoff_context}\n"
                    f"{project_context}"
                ),
            ):
                event_count += 1
                if isinstance(event, modules["beast.core.events"].TextDelta):
                    text.append(event.text)
                elif isinstance(event, modules["beast.core.events"].RunFinished):
                    final_summary = event.summary
                elif isinstance(event, modules["beast.core.events"].ValidationFinished):
                    report = event.report
                    validation_outcomes.append(
                        ValidationOutcome(
                            name=f"beast-validation-{len(validation_outcomes) + 1}",
                            status=(
                                ValidationStatus.FAILED
                                if report.has_failures
                                else ValidationStatus.PASSED
                                if report.verified
                                else ValidationStatus.SKIPPED
                            ),
                            output=(
                                report.failure_evidence(max_chars=4_000)
                                if report.has_failures
                                else report.status_text
                            ),
                        )
                    )
                self._record_activity(task, event, modules)

            if final_summary is None:
                raise ExecutionError(
                    "BEAST ended without emitting its final run summary.",
                    context={"task_id": task.task_id},
                )
            report = final_summary.changes
            changed_files = tuple(
                dict.fromkeys(change.path for change in report.active_files)
            )
            commands_run = tuple(item.command for item in report.commands)
            verified = final_summary.verified_tasks > 0
            validations = tuple(validation_outcomes)
            metadata = {
                "executor": self.name,
                "backend": "BEAST AutonomousRunner",
                "dry_run": False,
                "model": model,
                "provider": (
                    "ollama-cloud"
                    if model.strip().lower().endswith(":cloud")
                    else "ollama-local"
                ),
                "ecc_agent": agent_name,
                "ecc_skills": list(skills),
                "beast_verdict": final_summary.verdict,
                "beast_tasks": len(final_summary.tasks),
                "beast_completed_tasks": len(final_summary.completed_tasks),
                "beast_verified_tasks": final_summary.verified_tasks,
                "debug_attempts": final_summary.debug_attempts,
                "plan_revisions": final_summary.revisions,
                "validation_runs": final_summary.validation_runs,
                "agent_events": event_count,
                "agent_output": SecretRedactor().redact("".join(text))[:12_000],
                "workspace": str(workspace_path),
                "workspace_isolated": workspace_isolated,
                "tool_allowlist": list(registry.names),
            }
            succeeded = (
                final_summary.verdict == "completed"
                and not final_summary.failed_tasks
            )
            values: dict[str, Any] = {
                "task_id": task.task_id,
                "attempt": task.attempt,
                "status": (
                    ResultStatus.SUCCEEDED.value
                    if succeeded
                    else ResultStatus.FAILED.value
                ),
                "summary": (
                    final_summary.render()
                    if succeeded
                    else f"BEAST {final_summary.verdict}: {final_summary.render()}"
                )[:500],
                "changed_files": list(changed_files),
                "commands_run": list(commands_run),
                "validations": [item.model_dump(mode="json") for item in validations],
                "started_at": started.isoformat(),
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "metadata": metadata,
            }
            if not succeeded:
                values["error"] = ErrorInfo(
                    code="beast_run_incomplete",
                    message="BEAST's autonomous run did not complete successfully.",
                    details={
                        "verdict": final_summary.verdict,
                        "failed_tasks": [
                            _beast_task_checkpoint(item)
                            for item in final_summary.failed_tasks
                        ],
                        "completed_tasks": [
                            _beast_task_checkpoint(item)
                            for item in final_summary.completed_tasks
                        ],
                        "stopped_reason": _safe_activity_text(
                            final_summary.stopped_reason, limit=1_000
                        ),
                        "validation_runs": final_summary.validation_runs,
                    },
                ).model_dump(mode="json")
            return ResultEnvelope.model_validate(values)

    async def _select_model(
        self, client: Any, task: TaskEnvelope
    ) -> tuple[str, bool | None]:
        try:
            available = await client.list_models()
        except Exception as exc:
            raise ModelUnavailableError(
                "The configured local Ollama service could not list its models.",
                context={"error_type": type(exc).__name__},
                cause=exc,
            ) from exc
        by_name = {item.name: item for item in available}
        if self.model_policy is not None:
            role = self.model_policy.for_role(task.model_role or task.role)
            candidates = (role.model, *role.fallbacks)
            allow_cloud = role.allow_cloud
        else:
            candidates = self.model_candidates
            allow_cloud = self.allow_cloud
        for candidate in candidates:
            model = by_name.get(candidate)
            if (
                model is not None
                and (allow_cloud or not model.is_cloud)
                and model.supports_tools is not False
            ):
                return candidate, model.supports_tools
        raise ModelUnavailableError(
            "No configured model with tool support is available.",
            context={"role": task.model_role or task.role, "candidates": list(candidates)},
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

    def _agent_context(self, task: TaskEnvelope) -> tuple[str, str, tuple[str, ...]]:
        if self.catalog is None:
            return (
                f"Role: {task.role}\nTask: {task.description}\n"
                "Use only the tools provided for this task.",
                task.role,
                (),
            )
        try:
            agent = self.catalog.resolve(task.model_role or task.role)
        except ComponentNotFoundError:
            return (
                f"Role: {task.role}\nTask: {task.description}\n"
                "Use only the tools provided for this task.",
                task.role,
                (),
            )
        requested = task.metadata.get("skills")
        requested_skills = (
            tuple(item for item in requested if isinstance(item, str))
            if isinstance(requested, list)
            else ()
        )
        skills = self.catalog.select_skills(agent, requested_skills, limit=3)
        parts = [
            f"Agent: {agent.name} ({agent.role})",
            f"Instructions:\n{agent.instructions[:12_000]}",
        ]
        if skills:
            parts.append(
                "Selected ECC skills:\n"
                + "\n\n".join(
                    f"## {skill.name}\n{skill.instructions[:4_000]}"
                    for skill in skills
                )
            )
        if Capability.FILESYSTEM_WRITE not in task.capabilities:
            parts.append(
                "This task is read-only. Do not request or attempt file changes."
            )
        return "\n\n".join(parts), agent.name, tuple(skill.name for skill in skills)

    def _record_activity(
        self, task: TaskEnvelope, event: Any, modules: Mapping[str, Any]
    ) -> None:
        events = modules["beast.core.events"]
        payload: dict[str, Any] | None = None
        if isinstance(event, events.PlanStarted):
            payload = {"kind": "beast.plan_started", "model": event.model}
        elif isinstance(event, events.PlanReady):
            payload = {
                "kind": "beast.plan_ready",
                "goal": _safe_activity_text(event.plan.goal, limit=1_000),
                "revision": event.plan.revision,
                "notes": _safe_activity_text(event.plan.notes, limit=1_000),
                "warnings": [
                    _safe_activity_text(item, limit=500)
                    for item in event.plan.warnings
                ],
                "tasks": [
                    _beast_task_checkpoint(item) for item in event.tasks
                ],
                "dependencies": {
                    item.id: list(item.depends_on) for item in event.tasks
                },
            }
        elif isinstance(event, events.PlanRevised):
            payload = {
                "kind": "beast.plan_revised",
                "reason": _safe_activity_text(event.reason, limit=1_000),
                "revision": event.revision,
                "goal": _safe_activity_text(event.plan.goal, limit=1_000),
                "tasks": [
                    _beast_task_checkpoint(item) for item in event.tasks
                ],
                "dependencies": {
                    item.id: list(item.depends_on) for item in event.tasks
                },
            }
        elif isinstance(event, events.TaskStarted):
            payload = {
                "kind": "beast.task_started",
                **_beast_task_checkpoint(event.task),
            }
        elif isinstance(event, events.TaskCompleted):
            payload = {
                "kind": "beast.task_completed",
                **_beast_task_checkpoint(event.task),
            }
        elif isinstance(event, events.TaskFailed):
            payload = {
                "kind": "beast.task_failed",
                **_beast_task_checkpoint(event.task),
                "failure": _safe_activity_text(event.detail, limit=2_000),
            }
        elif isinstance(event, events.TaskBlocked):
            payload = {
                "kind": "beast.task_blocked",
                **_beast_task_checkpoint(event.task),
                "reason": _safe_activity_text(event.reason, limit=1_000),
            }
        elif isinstance(event, events.TaskRetryScheduled):
            payload = {
                "kind": "beast.task_retry_scheduled",
                **_beast_task_checkpoint(event.task),
                "attempt": event.attempt,
                "max_attempts": event.max_attempts,
            }
        elif isinstance(event, events.ToolStarted):
            arguments = event.arguments if isinstance(event.arguments, dict) else {}
            payload = {
                "kind": "beast.tool_started",
                "tool": event.name,
                "permission": event.permission.value,
                "path": _safe_activity_text(
                    str(arguments.get("path", "")), limit=500
                ),
            }
        elif isinstance(event, events.ToolFinished):
            result = event.result
            payload = {
                "kind": "beast.tool_finished",
                "tool": event.name,
                "ok": result.ok,
                "rejected": result.rejected,
                "summary": _safe_activity_text(result.summary, limit=1_000),
                "observation": _safe_activity_text(
                    result.content or result.summary, limit=3_000
                ),
                "exit_code": result.exit_code,
                "timed_out": result.timed_out,
            }
        elif isinstance(event, events.ValidationStarted):
            payload = {
                "kind": "beast.validation_started",
                "task_id": event.task_id,
                "files": list(event.files),
            }
        elif isinstance(event, events.ValidationFinished):
            payload = {
                "kind": "beast.validation_finished",
                "status": _safe_activity_text(
                    event.report.status_text, limit=200
                ),
                "commands_run": event.report.commands_run,
                "failures": len(event.report.command_failures)
                + len(event.report.syntax_failures),
                "evidence": _safe_activity_text(
                    event.report.failure_evidence(max_chars=3_000)
                    if event.report.has_failures
                    else event.report.status_text,
                    limit=3_000,
                ),
            }
        elif isinstance(event, events.DebugAttempt):
            payload = {
                "kind": "beast.debug_attempt",
                "attempt": event.attempt,
                "max_attempts": event.max_attempts,
                "failure_signature": _safe_activity_text(
                    event.signature, limit=500
                ),
                "evidence": _safe_activity_text(event.evidence, limit=3_000),
            }
        elif isinstance(event, events.RunFinished):
            payload = {
                "kind": "beast.run_finished",
                "verdict": event.summary.verdict,
                "completed": event.summary.progress.completed,
                "total": event.summary.progress.total,
                "failed_tasks": [
                    _beast_task_checkpoint(item)
                    for item in event.summary.failed_tasks
                ],
                "stopped_reason": _safe_activity_text(
                    event.summary.stopped_reason, limit=1_000
                ),
                "validation_runs": event.summary.validation_runs,
                "debug_attempts": event.summary.debug_attempts,
            }
        if payload is not None:
            self.store.append_event(
                workflow_id=task.workflow_id,
                task_id=task.task_id,
                event_type=EventType.LOG,
                timestamp=datetime.now(timezone.utc),
                payload=payload,
            )

    def _load(self) -> dict[str, Any]:
        if self._modules is None:
            self._modules = load_beast_modules()
        return self._modules


def _project_test_contract(workspace: Path) -> str:
    """Derive existing Python entry-point expectations from project tests."""
    roots = (workspace, workspace / "tests")
    test_files: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        candidates = (
            root.glob("test_*.py")
            if root == workspace
            else root.rglob("test_*.py")
        )
        test_files.update(
            path
            for path in candidates
            if not any(
                part
                in {".git", ".pytest_cache", "__pycache__", ".venv", "venv"}
                for part in path.parts
            )
        )

    modules: dict[str, set[str]] = {}
    existing_tests: dict[str, set[str]] = {}
    for test_file in sorted(test_files)[:500]:
        try:
            tree = ast.parse(test_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                relative_test = test_file.relative_to(workspace).as_posix()
                existing_tests.setdefault(relative_test, set()).add(node.name)
            if isinstance(node, ast.Import):
                imports = ((alias.name, alias.name) for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imports = ((node.module, alias.name) for alias in node.names)
            else:
                continue
            for module_name, imported_name in imports:
                module_path = workspace.joinpath(*module_name.split("."))
                source_file = module_path.with_suffix(".py")
                package_file = module_path / "__init__.py"
                if source_file.is_file():
                    relative = source_file.relative_to(workspace).as_posix()
                elif package_file.is_file():
                    relative = package_file.relative_to(workspace).as_posix()
                else:
                    continue
                test_reference = (
                    f"{test_file.relative_to(workspace).as_posix()} "
                    f"imports {imported_name}"
                )
                modules.setdefault(relative, set()).add(test_reference)

    if not modules:
        return ""
    entries = [
        f"- {source}: {', '.join(sorted(references)[:8])}"
        for source, references in sorted(modules.items())[:20]
    ]
    test_entries = [
        f"- {path}: {', '.join(sorted(names)[:30])}"
        for path, names in sorted(existing_tests.items())[:20]
    ]
    return (
        "Repository contract discovered from existing Python tests:\n"
        + "\n".join(entries)
        + (
            "\nExisting test functions that must be preserved:\n"
            + "\n".join(test_entries)
            if test_entries
            else ""
        )
        + "\nTreat these imported modules and tests as existing project entry "
        "points. Implement through the referenced module instead of creating "
        "a parallel implementation. Preserve every existing test file and "
        "test function listed above; a request to add test coverage is "
        "additive, not permission to replace, remove, or rename existing "
        "tests. Add new Python tests as valid `def test_...(...):` functions. "
        "Treat existing tests as acceptance criteria; do not rewrite or "
        "duplicate tests that already exercise the requested behavior. Prefer "
        "a small number of cohesive implementation tasks, update the complete "
        "requested API, and inspect the edited module for duplicate definitions "
        "before finishing."
    )


def _handoff_context(handoffs: Sequence[HandoffEnvelope]) -> str:
    if not handoffs:
        return ""
    records = [
        {
            "from_role": item.from_role,
            "summary": item.summary,
            "context": item.context,
        }
        for item in handoffs
    ]
    return "Factory dependency handoffs:\n" + json.dumps(
        records, ensure_ascii=True, sort_keys=True
    )


def _factory_planner_prompt(planner_system: str) -> str:
    return (
        planner_system
        + "\n\nFactory integration constraints:\n"
        + "- Prefer at most three cohesive tasks for a focused Factory task.\n"
        + "- Treat existing tests as acceptance criteria; do not create, "
        "rewrite, or replace tests unless the task explicitly asks for it.\n"
        + "- If adding tests is requested, preserve every existing test file "
        "and test function; add valid `def test_...(...):` functions only.\n"
        + "- Do not split implementation into separate test-writing tasks when "
        "existing tests already cover the requested behavior.\n"
        + "- Implement through the existing module named by project context, "
        "then rely on the runtime's approved validation."
    )


def _beast_autonomy_limits(
    limits_type: Callable[..., Any], *, timeout_seconds: float
) -> Any:
    return limits_type(
        max_tasks=4,
        max_agent_iterations=8,
        max_debug_attempts=2,
        max_task_attempts=1,
        max_plan_revisions=1,
        max_run_seconds=timeout_seconds,
        task_timeout_seconds=min(_BEAST_TASK_TIMEOUT_SECONDS, timeout_seconds),
        command_timeout_seconds=min(120.0, timeout_seconds),
    )


def _beast_task_checkpoint(task: Any) -> dict[str, Any]:
    return {
        "task_id": _safe_activity_text(task.id, limit=100),
        "title": _safe_activity_text(task.title, limit=300),
        "description": _safe_activity_text(task.description, limit=2_000),
        "depends_on": list(task.depends_on),
        "status": str(task.status),
        "attempts": task.attempts,
        "max_attempts": task.max_attempts,
        "detail": _safe_activity_text(task.detail, limit=2_000),
        "verified": task.verified,
    }


def _safe_activity_text(value: str, *, limit: int) -> str:
    return SecretRedactor().redact(str(value))[:limit]


class _TaskApprover:
    def __init__(self, task: TaskEnvelope, gate: ApprovalGate) -> None:
        self.task = task
        self.gate = gate

    async def approve(self, request: Any) -> bool:
        if request.permission.value == "write" and Capability.FILESYSTEM_WRITE not in self.task.capabilities:
            return False
        if request.permission.value == "execute" and Capability.TESTS_EXECUTE not in self.task.capabilities:
            return False
        return await self.gate(self.task, request) is True


def _is_human_decision(approval: ApprovalRequest) -> bool:
    actor = (approval.decided_by or "").strip().lower()
    return bool(actor) and actor != approval.requested_by.lower() and not actor.startswith("agent.")


def _failure(
    task: TaskEnvelope,
    started: datetime,
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> ResultEnvelope:
    return ResultEnvelope.model_validate(
        {
            "task_id": task.task_id,
            "attempt": max(1, task.attempt),
            "status": ResultStatus.FAILED.value,
            "summary": message[:500],
            "error": ErrorInfo(
                code=code,
                message=message[:500],
                details=details or {},
            ).model_dump(mode="json"),
            "started_at": started.isoformat(),
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "metadata": {
                "executor": BeastAutonomousExecutor.name,
                "backend": "BEAST AutonomousRunner",
                "dry_run": False,
            },
        }
    )


__all__ = ["BeastAutonomousExecutor", "PersistedApprovalGate"]
