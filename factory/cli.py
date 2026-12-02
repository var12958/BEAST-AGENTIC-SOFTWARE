"""Command-line interface for the Agentic Software Factory."""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import sys
from pathlib import Path
from typing import Any, Sequence

from factory import __version__
from factory.config import FactoryConfig, load_config
from factory.ecc.registry import EccRegistry
from factory.ecc.snapshot import verify_snapshot
from factory.errors import FactoryError, SchemaValidationError
from factory.integrations.beast.adapter import BeastAdapter
from factory.logging import configure_logging, get_logger
from factory.schemas import SCHEMA_MODELS, json_schema, validate_document
from factory.schemas.common import validate_payload
from factory.schemas.enums import ApprovalStatus
from factory.schemas.workflow import WorkflowDefinition

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = PROJECT_ROOT / "schemas"
logger = get_logger("cli")


def entrypoint() -> None:
    raise SystemExit(main())


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command is None:
        parser.print_help()
        return 2

    try:
        config = load_config(args.project_root)
    except FactoryError as exc:
        return _report_error(exc, as_json=getattr(args, "json", False))

    configure_logging(getattr(args, "log_level", None) or config.log_level)

    handlers = {
        "doctor": _cmd_doctor,
        "ecc": _cmd_ecc,
        "beast": _cmd_beast,
        "config": _cmd_config,
        "schemas": _cmd_schemas,
        "agents": _cmd_agents,
        "workflow": _cmd_workflow,
        "approvals": _cmd_approvals,
        "sdlc": _cmd_sdlc,
        "dashboard": _cmd_dashboard,
    }
    try:
        return handlers[args.command](args, config)
    except FactoryError as exc:
        return _report_error(exc, as_json=getattr(args, "json", False))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="asf",
        description="Autonomous multi-agent software development with an integrated BEAST engine.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="Factory project root (defaults to the installed project).",
    )
    parser.add_argument(
        "--log-level",
        default=None,
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Override the configured log level.",
    )
    subparsers = parser.add_subparsers(dest="command")

    doctor = subparsers.add_parser("doctor", help="Check configuration and integrations.")
    _add_json(doctor)
    doctor.set_defaults(handler="doctor")

    ecc = subparsers.add_parser("ecc", help="Inspect the vendored ECC snapshot.")
    ecc_sub = ecc.add_subparsers(dest="ecc_command", required=True)
    ecc_list = ecc_sub.add_parser("list", help="List components.")
    ecc_list.add_argument("--kind", choices=[kind.value for kind in _component_kinds()])
    ecc_list.add_argument("--json", action="store_true")
    ecc_show = ecc_sub.add_parser("show", help="Show one component.")
    ecc_show.add_argument("component_id")
    ecc_show.add_argument("--json", action="store_true")

    beast = subparsers.add_parser("beast", help="Use the integrated BEAST coding engine.")
    beast_sub = beast.add_subparsers(dest="beast_command", required=True)
    beast_inspect = beast_sub.add_parser("inspect", help="Verify contracts and tool health.")
    beast_inspect.add_argument("--json", action="store_true")
    beast_launch = beast_sub.add_parser("launch", help="Launch BEAST in a project workspace.")
    beast_launch.add_argument("--model")
    beast_launch.add_argument("--workspace", type=Path)
    beast_launch.add_argument("--ollama-url")
    beast_launch.add_argument("--list-models", action="store_true")
    beast_launch.add_argument("--project-summary", action="store_true")
    beast_launch.add_argument("--auto", help="Run a bounded autonomous coding request.")
    beast_launch.add_argument("--debug", action="store_true")

    config_parser = subparsers.add_parser("config", help="Validate configuration.")
    config_sub = config_parser.add_subparsers(dest="config_command", required=True)
    config_validate = config_sub.add_parser("validate", help="Load and print resolved config.")
    config_validate.add_argument("--json", action="store_true")

    schemas = subparsers.add_parser("schemas", help="Validate payloads against versioned schemas.")
    schemas_sub = schemas.add_subparsers(dest="schemas_command", required=True)
    schemas_list = schemas_sub.add_parser("list", help="List schema kinds.")
    schemas_list.add_argument("--json", action="store_true")
    schemas_check = schemas_sub.add_parser("check", help="Check schema files are current.")
    schemas_check.add_argument("--json", action="store_true")
    schemas_validate = schemas_sub.add_parser("validate", help="Validate a JSON payload file.")
    schemas_validate.add_argument("kind", choices=sorted(SCHEMA_MODELS))
    schemas_validate.add_argument("path", help="Path to a JSON file, or - for stdin.")
    schemas_validate.add_argument("--json", action="store_true")

    agents = subparsers.add_parser(
        "agents", help="Inspect the ECC agents and skills the factory can load."
    )
    agents_sub = agents.add_subparsers(dest="agents_command", required=True)
    agents_list = agents_sub.add_parser("list", help="List resolvable agents and skills.")
    agents_list.add_argument("--json", action="store_true")
    agents_show = agents_sub.add_parser("show", help="Show one resolved agent.")
    agents_show.add_argument("name", help="Agent name or workflow role.")
    agents_show.add_argument("--json", action="store_true")
    agents_dashboard = agents_sub.add_parser(
        "dashboard", help="Display the ECC agent registry and execution state."
    )
    agents_dashboard.add_argument("--json", action="store_true")

    workflow = subparsers.add_parser(
        "workflow", help="Create and drive persisted workflows (Phase 2 control plane)."
    )
    workflow_sub = workflow.add_subparsers(dest="workflow_command", required=True)

    wf_create = workflow_sub.add_parser("create", help="Create a workflow from a JSON definition.")
    wf_create.add_argument("path", help="Path to a workflow-definition JSON file.")
    wf_create.add_argument("--json", action="store_true")

    wf_list = workflow_sub.add_parser("list", help="List workflows.")
    wf_list.add_argument("--json", action="store_true")

    wf_show = workflow_sub.add_parser("show", help="Show a workflow, its tasks, and approvals.")
    wf_show.add_argument("workflow_id")
    wf_show.add_argument("--json", action="store_true")

    wf_run = workflow_sub.add_parser(
        "run", help="Run a workflow with the dry-run or BEAST autonomous executor."
    )
    wf_run.add_argument("workflow_id")
    wf_run.add_argument("--max-steps", type=int, default=10_000)
    wf_run.add_argument(
        "--executor",
        choices=("dry-run", "beast"),
        default="dry-run",
        help="dry-run changes nothing; beast runs the bounded BEAST engine.",
    )
    wf_run.add_argument(
        "--target",
        help="Target repository for the beast executor (required for --executor beast).",
    )
    wf_run.add_argument("--json", action="store_true")

    wf_cancel = workflow_sub.add_parser("cancel", help="Cancel a workflow and its open tasks.")
    wf_cancel.add_argument("workflow_id")
    wf_cancel.add_argument("--reason", default="user request")
    wf_cancel.add_argument("--json", action="store_true")

    wf_recover = workflow_sub.add_parser(
        "recover", help="Reconcile interrupted workflows after a crash."
    )
    wf_recover.add_argument("workflow_id", nargs="?")
    wf_recover.add_argument("--json", action="store_true")

    wf_review = workflow_sub.add_parser("review", help="Submit a human review decision.")
    wf_review.add_argument("task_id")
    _add_decision(wf_review)
    wf_review.add_argument("--by", required=True)
    wf_review.add_argument("--comment", default="")
    wf_review.add_argument("--json", action="store_true")

    wf_merge = workflow_sub.add_parser("merge", help="Submit a human merge decision.")
    wf_merge.add_argument("task_id")
    _add_merge_decision(wf_merge)
    wf_merge.add_argument("--by", required=True)
    wf_merge.add_argument("--comment", default="")
    wf_merge.add_argument("--json", action="store_true")

    sdlc = subparsers.add_parser(
        "sdlc", help="Create and approve complete-SDLC artifacts."
    )
    sdlc_sub = sdlc.add_subparsers(dest="sdlc_command", required=True)

    sdlc_req = sdlc_sub.add_parser("requirements", help="Persist requirements.")
    sdlc_req.add_argument("workflow_id")
    sdlc_req.add_argument("--description", required=True)
    sdlc_req.add_argument("--functional", action="append", default=[])
    sdlc_req.add_argument("--risk", action="append", default=[])
    sdlc_req.add_argument("--revision", type=int, default=1)
    sdlc_req.add_argument("--json", action="store_true")

    sdlc_arch = sdlc_sub.add_parser("architecture", help="Persist architecture.")
    sdlc_arch.add_argument("workflow_id")
    sdlc_arch.add_argument("--summary", required=True)
    sdlc_arch.add_argument("--revision", type=int, default=1)
    sdlc_arch.add_argument("--json", action="store_true")

    sdlc_validate = sdlc_sub.add_parser("validate", help="Run a real validation command.")
    sdlc_validate.add_argument("workflow_id")
    sdlc_validate.add_argument("--target", required=True)
    sdlc_validate.add_argument(
        "--command-json",
        required=True,
        help="JSON array containing the command and arguments.",
    )
    sdlc_validate.add_argument("--timeout", type=float, default=1800.0)
    sdlc_validate.add_argument("--json", action="store_true")

    dashboard = subparsers.add_parser(
        "dashboard", help="Display persisted workflow and approval state."
    )
    dashboard.add_argument("--json", action="store_true")

    approvals = subparsers.add_parser("approvals", help="Inspect and decide capability approvals.")
    approvals_sub = approvals.add_subparsers(dest="approvals_command", required=True)
    ap_list = approvals_sub.add_parser("list", help="List approval requests.")
    ap_list.add_argument("--workflow-id")
    ap_list.add_argument("--task-id")
    ap_list.add_argument("--status", choices=[item.value for item in ApprovalStatus])
    ap_list.add_argument("--json", action="store_true")
    ap_decide = approvals_sub.add_parser("decide", help="Approve or deny a request.")
    ap_decide.add_argument("approval_id")
    _add_decision(ap_decide)
    ap_decide.add_argument("--by", required=True)
    ap_decide.add_argument("--comment", default="")
    ap_decide.add_argument("--json", action="store_true")

    return parser


def _add_decision(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--approve", dest="approved", action="store_true")
    group.add_argument("--reject", dest="approved", action="store_false")


def _add_merge_decision(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--merged", dest="merged", action="store_true")
    group.add_argument("--rejected", dest="merged", action="store_false")


def _add_json(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")


def _component_kinds() -> list[Any]:
    from factory.ecc.models import ComponentKind

    return list(ComponentKind)


def _cmd_doctor(args: argparse.Namespace, config: FactoryConfig) -> int:
    checks: list[dict[str, Any]] = []

    checks.append(
        {
            "name": "python",
            "ok": sys.version_info >= (3, 11),
            "detail": platform.python_version(),
        }
    )

    snapshot = verify_snapshot(config.ecc_snapshot_dir)
    registry = EccRegistry.discover(config.ecc_snapshot_dir, snapshot=snapshot)
    summary = registry.summary()
    checks.append(
        {
            "name": "ecc_snapshot",
            "ok": True,
            "detail": {
                "commit": snapshot.commit,
                "files": len(snapshot.files),
                "components": summary.total,
                "status": dict(summary.by_status),
            },
        }
    )

    adapter = BeastAdapter.inspect()
    health = adapter.health()
    checks.append(
        {
            "name": "beast_contracts",
            "ok": health.ok,
            "detail": {
                "version": adapter.contracts.version,
                "commit": adapter.contracts.commit,
                "tools": [tool.name for tool in health.tools],
                "failures": [check.to_dict() for check in adapter.contracts.failures],
            },
        }
    )

    stale = _stale_schema_files()
    checks.append(
        {
            "name": "schemas",
            "ok": not stale,
            "detail": {"kinds": len(SCHEMA_MODELS), "stale": stale},
        }
    )

    cloud_roles = [
        role.role
        for role in config.model_policy.roles.values()
        if role.allow_cloud
    ]
    checks.append(
        {
            "name": "model_policy",
            "ok": True,
            "detail": {
                "policy": config.model_policy.default_policy,
                "roles": len(config.model_policy.roles),
                "cloud_opt_in": cloud_roles,
            },
        }
    )

    ok = all(check["ok"] for check in checks)
    if args.json:
        _print_json({"ok": ok, "checks": checks})
    else:
        print(f"Factory doctor: {'OK' if ok else 'FAILED'}")
        for check in checks:
            marker = "PASS" if check["ok"] else "FAIL"
            print(f"  [{marker}] {check['name']}: {json.dumps(check['detail'], sort_keys=True)}")
    return 0 if ok else 1


def _cmd_ecc(args: argparse.Namespace, config: FactoryConfig) -> int:
    registry = EccRegistry.discover(config.ecc_snapshot_dir)
    if args.ecc_command == "list":
        records = registry.components
        if args.kind:
            from factory.ecc.models import ComponentKind

            records = registry.by_kind(ComponentKind(args.kind))
        if args.json:
            _print_json([record.to_dict() for record in records])
            return 0
        for record in records:
            print(
                f"{record.id:<36} {record.kind.value:<12} "
                f"{record.status.value:<10} {record.compatibility.value:<8} {record.description[:70]}"
            )
        print(f"\n{len(records)} components")
        return 0

    record = registry.get(args.component_id)
    if args.json:
        _print_json(record.to_dict(include_metadata=True))
    else:
        payload = record.to_dict(include_metadata=True)
        for key, value in payload.items():
            if isinstance(value, list):
                value = ", ".join(str(item) for item in value) or "-"
            print(f"{key}: {value}")
    return 0


def _cmd_beast(args: argparse.Namespace, config: FactoryConfig) -> int:
    if args.beast_command == "launch":
        from beast.main import run as beast_run

        return beast_run(
            workspace_path=args.workspace,
            model_name=args.model,
            base_url=args.ollama_url,
            list_models=args.list_models,
            project_summary=args.project_summary,
            auto=args.auto,
            debug=args.debug,
        )

    adapter = BeastAdapter.inspect()
    health = adapter.health()
    payload = {
        "ok": health.ok,
        "contracts": adapter.contracts.to_dict(),
        "tools": [tool.to_dict() for tool in health.tools],
    }
    if args.json:
        _print_json(payload)
    else:
        print(f"BEAST {adapter.contracts.version} at {adapter.contracts.source}")
        print(f"commit: {adapter.contracts.commit}  branch: {adapter.contracts.branch}")
        print(f"contracts: {'OK' if adapter.contracts.ok else 'FAILED'}")
        for check in adapter.contracts.checks:
            if not check.ok:
                print(f"  [FAIL] {check.name}: expected {check.expected}; got {check.actual}")
        print("tools:")
        for tool in health.tools:
            print(f"  {tool.name:<16} {tool.permission:<8} {tool.description[:70]}")
    return 0 if health.ok else 1


def _cmd_config(args: argparse.Namespace, config: FactoryConfig) -> int:
    payload = config.to_dict()
    if args.json:
        _print_json({"ok": True, "config": payload})
    else:
        print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


def _cmd_schemas(args: argparse.Namespace, config: FactoryConfig) -> int:
    if args.schemas_command == "list":
        if args.json:
            _print_json(sorted(SCHEMA_MODELS))
        else:
            for kind in sorted(SCHEMA_MODELS):
                print(kind)
        return 0

    if args.schemas_command == "check":
        stale = _stale_schema_files()
        if args.json:
            _print_json({"ok": not stale, "stale": stale})
        elif stale:
            for item in stale:
                print(item, file=sys.stderr)
        else:
            print("Schemas are current.")
        return 0 if not stale else 1

    if args.path == "-":
        raw_text = sys.stdin.read()
        source = "<stdin>"
    else:
        source_path = Path(args.path)
        try:
            raw_text = source_path.read_text(encoding="utf-8")
        except OSError as exc:
            return _report_error(
                SchemaValidationError(
                    "Payload file could not be read.",
                    context={"path": str(source_path)},
                    cause=exc,
                ),
                as_json=args.json,
            )
        source = str(source_path)
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return _report_error(
            SchemaValidationError(
                "Payload is not valid JSON.", context={"source": source}, cause=exc
            ),
            as_json=args.json,
        )
    if not isinstance(payload, dict):
        return _report_error(
            SchemaValidationError(
                "Payload root must be a JSON object.", context={"source": source}
            ),
            as_json=args.json,
        )

    model = validate_document(args.kind, payload)
    normalized = model.model_dump(mode="json")
    if args.json:
        _print_json({"ok": True, "schema": args.kind, "payload": normalized})
    else:
        print(f"valid {args.kind}")
        print(json.dumps(normalized, indent=2, sort_keys=True, default=str))
    return 0


def _cmd_agents(args: argparse.Namespace, config: FactoryConfig) -> int:
    from factory.ecc.agents import AgentCatalog

    registry = EccRegistry.discover(config.ecc_snapshot_dir)

    if args.agents_command == "dashboard":
        from factory.schemas.enums import TaskStatus
        from factory.ui.agent_registry import AgentRegistryDashboard

        store = _open_store(config)
        active_tasks = tuple(
            task.task
            for workflow in store.list_workflows()
            for task in store.list_tasks(workflow.workflow_id)
            if task.status in {TaskStatus.RUNNING, TaskStatus.VALIDATING}
        )
        dashboard = AgentRegistryDashboard(
            registry,
            config.model_policy,
            active_tasks=active_tasks,
        )
        if args.json:
            _print_json(dashboard.snapshot())
        else:
            print(dashboard.render_text(color=sys.stdout.isatty()))
        return 0

    catalog = AgentCatalog.from_registry(registry)

    if args.agents_command == "list":
        agents = [
            {
                "name": agent.name,
                "role": agent.role,
                "description": agent.description,
                "capabilities": [item.value for item in agent.capabilities],
                "declared_tools": list(agent.declared_tools),
                "model": agent.model,
                "source_component_id": agent.source_component_id,
            }
            for agent in sorted(catalog.agents.values(), key=lambda item: item.name)
        ]
        skills = [
            {
                "name": skill.name,
                "description": skill.metadata.description,
                "capabilities": [item.value for item in skill.metadata.capabilities],
                "source_component_id": skill.metadata.source_component_id,
            }
            for skill in sorted(catalog.skills.values(), key=lambda item: item.name)
        ]
        _print_json(
            {
                "agents": agents,
                "skills": skills,
                "aliases": dict(catalog.aliases),
            }
        )
        return 0

    if args.agents_command == "show":
        agent = catalog.resolve(args.name)
        skills = catalog.select_skills(agent, requested=())
        payload = agent.model_dump(mode="json")
        payload["resolved_skills"] = [skill.name for skill in skills]
        _print_json(payload)
        return 0

    raise FactoryError("Unknown agents command.", context={"command": args.agents_command})


def _beast_orchestrator(store, config: FactoryConfig, target: str):
    """Build an orchestrator backed by BEAST's bounded autonomous runner."""
    from factory.agents.handoff import read_handoffs
    from factory.domain.orchestrator import Orchestrator
    from factory.ecc.agents import AgentCatalog
    from factory.integrations.beast.autonomous import (
        BeastAutonomousExecutor,
        PersistedApprovalGate,
    )
    from factory.workspace.manager import WorkspaceManager

    target_path = Path(target).expanduser().resolve()
    if not target_path.is_dir():
        raise FactoryError(
            "The beast executor target is not a directory.",
            context={"target": str(target_path)},
        )
    registry = EccRegistry.discover(config.ecc_snapshot_dir)
    catalog = AgentCatalog.from_registry(registry)
    manager = WorkspaceManager(config.workspaces_dir, target_root=target_path)
    executor = BeastAutonomousExecutor(
        store,
        workspace_root=target_path,
        model_policy=config.model_policy,
        approval_gate=PersistedApprovalGate(store).approve,
        catalog=catalog,
        workspace_manager=manager,
        handoff_provider=lambda task: read_handoffs(store, task),
    )
    return Orchestrator(store, executor=executor)


def _cmd_workflow(args: argparse.Namespace, config: FactoryConfig) -> int:
    from factory.domain.orchestrator import Orchestrator

    store = _open_store(config)
    orchestrator = Orchestrator(store)

    if args.workflow_command == "create":
        definition = _load_workflow_definition(Path(args.path))
        record = orchestrator.create_workflow(definition)
        tasks = [item.to_dict() for item in store.list_tasks(record.workflow_id)]
        _print_json({**record.to_dict(), "tasks": tasks})
        return 0

    if args.workflow_command == "list":
        _print_json([record.to_dict() for record in store.list_workflows()])
        return 0

    if args.workflow_command == "show":
        record = store.get_workflow(args.workflow_id)
        tasks = [item.to_dict() for item in store.list_tasks(args.workflow_id)]
        approvals = [
            item.model_dump(mode="json")
            for item in store.list_approvals(workflow_id=args.workflow_id)
        ]
        _print_json({**record.to_dict(), "tasks": tasks, "approvals": approvals})
        return 0

    if args.workflow_command == "run":
        if args.executor == "beast":
            if not args.target:
                raise FactoryError(
                    "--target is required with --executor beast.",
                    context={"executor": "beast"},
                )
            orchestrator = _beast_orchestrator(store, config, args.target)
        report = asyncio.run(
            orchestrator.run_workflow(args.workflow_id, max_steps=args.max_steps)
        )
        _print_json(report.to_dict())
        if report.status.value == "completed":
            return 0
        if report.status.value in {"failed", "cancelled"}:
            return 1
        return 2

    if args.workflow_command == "cancel":
        status = orchestrator.cancel_workflow(args.workflow_id, reason=args.reason)
        _print_json({"workflow_id": args.workflow_id, "status": status.value})
        return 0

    if args.workflow_command == "recover":
        if args.workflow_id:
            reports = (orchestrator.recover_workflow(args.workflow_id),)
        else:
            reports = orchestrator.recover_all()
        _print_json([report.to_dict() for report in reports])
        return 0

    if args.workflow_command == "review":
        task = orchestrator.submit_review(
            args.task_id,
            approved=args.approved,
            reviewer=args.by,
            comment=args.comment,
        )
        _print_json(task.model_dump(mode="json"))
        return 0

    if args.workflow_command == "merge":
        task = orchestrator.submit_merge(
            args.task_id,
            merged=args.merged,
            actor=args.by,
            comment=args.comment,
        )
        _print_json(task.model_dump(mode="json"))
        return 0

    raise FactoryError("Unknown workflow command.", context={"command": args.workflow_command})


def _cmd_approvals(args: argparse.Namespace, config: FactoryConfig) -> int:
    from factory.domain.orchestrator import Orchestrator

    store = _open_store(config)
    orchestrator = Orchestrator(store)

    if args.approvals_command == "list":
        status = ApprovalStatus(args.status) if args.status else None
        approvals = store.list_approvals(
            workflow_id=args.workflow_id,
            task_id=args.task_id,
            status=status,
        )
        _print_json([item.model_dump(mode="json") for item in approvals])
        return 0

    if args.approvals_command == "decide":
        decided = orchestrator.decide_approval(
            args.approval_id,
            approved=args.approved,
            decided_by=args.by,
            comment=args.comment,
        )
        _print_json(decided.model_dump(mode="json"))
        return 0

    raise FactoryError("Unknown approvals command.", context={"command": args.approvals_command})


def _cmd_sdlc(args: argparse.Namespace, config: FactoryConfig) -> int:
    from factory.sdlc.manager import SdlcManager
    from factory.sdlc.validation import ValidationRunner

    store = _open_store(config)
    manager = SdlcManager(store)
    if args.sdlc_command == "requirements":
        record = manager.save_requirements(
            args.workflow_id,
            description=args.description,
            functional=args.functional,
            risks=args.risk,
            revision=args.revision,
            status="pending_approval",
        )
        _print_json(record.to_dict())
        return 0
    if args.sdlc_command == "architecture":
        record = manager.save_architecture(
            args.workflow_id,
            summary=args.summary,
            revision=args.revision,
            status="pending_approval",
        )
        _print_json(record.to_dict())
        return 0
    if args.sdlc_command == "validate":
        try:
            command = json.loads(args.command_json)
        except json.JSONDecodeError as exc:
            raise SchemaValidationError(
                "SDLC validation command must be a JSON array.",
                context={"command_json": args.command_json},
                cause=exc,
            ) from exc
        if not isinstance(command, list) or not command:
            raise SchemaValidationError(
                "SDLC validation command must be a non-empty JSON array.",
                context={"command_json": args.command_json},
            )
        if not all(isinstance(item, str) and item for item in command):
            raise SchemaValidationError(
                "SDLC validation command arguments must be non-empty strings.",
            )
        result = asyncio.run(
            ValidationRunner(timeout_seconds=args.timeout).run(
                tuple(command), cwd=Path(args.target)
            )
        )
        record = manager.save_test_run(args.workflow_id, command_result=result)
        _print_json({**record.to_dict(), "result": result.to_dict()})
        return 0 if result.exit_code == 0 else 1
    raise FactoryError(
        "Unknown SDLC command.", context={"command": args.sdlc_command}
    )


def _cmd_dashboard(args: argparse.Namespace, config: FactoryConfig) -> int:
    from factory.ui.dashboard import FactoryDashboard

    dashboard = FactoryDashboard(_open_store(config))
    if args.json:
        _print_json(dashboard.snapshot())
    else:
        print(dashboard.render_text())
    return 0


def _open_store(config: FactoryConfig):
    from factory.storage import Database, FactoryStore

    store = FactoryStore(Database(config.state_dir / "factory.db"))
    store.initialize()
    return store


def _load_workflow_definition(path: Path) -> WorkflowDefinition:
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SchemaValidationError(
            "Workflow definition file could not be read.",
            context={"path": str(path)},
            cause=exc,
        ) from exc
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise SchemaValidationError(
            "Workflow definition is not valid JSON.",
            context={"path": str(path)},
            cause=exc,
        ) from exc
    if not isinstance(payload, dict):
        raise SchemaValidationError(
            "Workflow definition root must be a JSON object.",
            context={"path": str(path)},
        )
    model = validate_payload("workflow-definition", payload, WorkflowDefinition)
    assert isinstance(model, WorkflowDefinition)
    return model


def _stale_schema_files() -> list[str]:
    stale: list[str] = []
    for kind in sorted(SCHEMA_MODELS):
        path = SCHEMA_DIR / f"{kind}.schema.json"
        expected = json.dumps(
            json_schema(kind), indent=2, sort_keys=True, ensure_ascii=False
        ) + "\n"
        try:
            actual = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            stale.append(f"missing: {path.name}")
            continue
        if actual != expected:
            stale.append(f"stale: {path.name}")
    return stale


def _report_error(error: FactoryError, *, as_json: bool) -> int:
    if as_json:
        _print_json({**error.to_dict(), "ok": False}, stream=sys.stderr)
    else:
        print(str(error), file=sys.stderr)
        if error.code != "schema_validation_error":
            logger.error(error.message, extra={"context": error.context})
    return 1


def _print_json(payload: Any, *, stream: Any = None) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True, default=str), file=stream or sys.stdout)


__all__ = ["entrypoint", "main"]
