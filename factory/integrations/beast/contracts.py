"""Read-only contract verification for the BEAST execution substrate.

The factory does not fork BEAST and does not patch it. It composes BEAST's
public classes, so those classes are verified at their exact import paths and
constructor shapes before any execution is attempted. A mismatch is a hard
contract violation, not a warning.
"""

from __future__ import annotations

import dataclasses
import importlib
import inspect
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Iterator

from factory.errors import BeastIntegrationError, ContractViolationError

REQUIRED_MODULES = (
    "beast",
    "beast.core.agent",
    "beast.core.autonomy",
    "beast.core.changes",
    "beast.core.events",
    "beast.core.planner",
    "beast.core.task_manager",
    "beast.core.validation",
    "beast.ollama.client",
    "beast.tools.base",
    "beast.tools.registry",
    "beast.workspace.manager",
    "beast.intelligence",
)


@dataclass(frozen=True, slots=True)
class ContractCheck:
    name: str
    ok: bool
    expected: str
    actual: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "expected": self.expected,
            "actual": self.actual,
        }


@dataclass(frozen=True, slots=True)
class BeastContracts:
    source: Path
    version: str
    commit: str | None
    branch: str | None
    checks: tuple[ContractCheck, ...]

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)

    @property
    def failures(self) -> tuple[ContractCheck, ...]:
        return tuple(check for check in self.checks if not check.ok)

    def assert_ok(self) -> None:
        if self.ok:
            return
        raise ContractViolationError(
            "The BEAST source does not satisfy the factory's integration contract.",
            context={
                "source": str(self.source),
                "version": self.version,
                "failures": [check.to_dict() for check in self.failures],
            },
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": str(self.source),
            "version": self.version,
            "commit": self.commit,
            "branch": self.branch,
            "ok": self.ok,
            "checks": [check.to_dict() for check in self.checks],
        }


def verify_contracts(source: Path | str) -> BeastContracts:
    """Import BEAST read-only and verify the composition contract."""
    selected = Path(source).resolve()
    if not (selected / "beast" / "__init__.py").is_file():
        raise BeastIntegrationError(
            "BEAST source does not contain the beast package.",
            context={"source": str(selected)},
        )

    checks: list[ContractCheck] = []
    with _import_path(selected):
        modules = _load_modules()
        beast = modules["beast"]
        checks.append(
            ContractCheck(
                "package_path",
                _is_within(Path(beast.__file__).resolve(), selected),
                f"beast imported from {selected}",
                str(getattr(beast, "__file__", "<unknown>")),
            )
        )
        version = str(getattr(beast, "__version__", "<missing>"))

        checks.extend(_signature_checks(modules))
        checks.extend(_field_checks(modules))

    commit, branch = _git_metadata(selected)
    return BeastContracts(
        source=selected,
        version=version,
        commit=commit,
        branch=branch,
        checks=tuple(checks),
    )


def load_beast_modules(source: Path | str) -> dict[str, ModuleType]:
    """Import the verified BEAST modules without writing bytecode."""
    selected = Path(source).resolve()
    with _import_path(selected):
        modules = _load_modules()
        beast = modules["beast"]
        if not _is_within(Path(beast.__file__).resolve(), selected):
            raise ContractViolationError(
                "The imported beast package does not come from the configured source.",
                context={
                    "source": str(selected),
                    "imported_from": str(getattr(beast, "__file__", "<unknown>")),
                },
            )
        return modules


def _load_modules() -> dict[str, ModuleType]:
    modules: dict[str, ModuleType] = {}
    for name in REQUIRED_MODULES:
        try:
            modules[name] = importlib.import_module(name)
        except Exception as exc:  # import-time failures are contract failures
            raise BeastIntegrationError(
                "A required BEAST module could not be imported.",
                context={"module": name},
                cause=exc,
            ) from exc
    return modules


def _signature_checks(modules: dict[str, ModuleType]) -> list[ContractCheck]:
    agent = modules["beast.core.agent"].Agent
    runner = modules["beast.core.autonomy"].AutonomousRunner
    planner = modules["beast.core.planner"].TaskPlanner
    validation = modules["beast.core.validation"].ValidationEngine
    registry = modules["beast.tools.registry"].ToolRegistry
    ollama = modules["beast.ollama.client"].OllamaClient

    checks = [
        _params_check(
            "Agent.__init__",
            agent,
            required={"client", "model"},
            optional={
                "system_prompt",
                "options",
                "tools",
                "max_iterations",
                "context_provider",
            },
        ),
        _params_check(
            "AutonomousRunner.__init__",
            runner,
            required={"client", "model", "workspace", "approver"},
            optional={
                "intelligence",
                "tracker",
                "limits",
                "planner",
                "command_runner",
                "agent_factory",
                "context_provider",
                "supports_tools",
                "clock",
            },
        ),
        _params_check(
            "TaskPlanner.__init__",
            planner,
            required={"client", "model"},
            optional={"max_tasks", "system_prompt"},
        ),
        _params_check(
            "ValidationEngine.__init__",
            validation,
            required={"root", "runner"},
            optional={"limits", "tracker"},
        ),
        _params_check(
            "OllamaClient.__init__", ollama, required=set(), optional={"base_url", "timeout", "connect_timeout", "transport"}
        ),
        _callable_check("Agent.run", getattr(agent, "run", None)),
        _callable_check("AutonomousRunner.run", getattr(runner, "run", None)),
        _callable_check("ValidationEngine.validate", getattr(validation, "validate", None)),
        _callable_check("ToolRegistry.default", getattr(registry, "default", None)),
        _classmethod_check(registry, "default"),
    ]

    run = getattr(agent, "run", None)
    if callable(run):
        checks.append(
            _params_check(
                "Agent.run", run, required={"prompt"}, optional=set(), skip_self=True
            )
        )
    runner_run = getattr(runner, "run", None)
    if callable(runner_run):
        checks.append(
            _params_check(
                "AutonomousRunner.run",
                runner_run,
                required={"request"},
                optional={"context"},
                skip_self=True,
            )
        )
    validate = getattr(validation, "validate", None)
    if callable(validate):
        checks.append(
            _params_check(
                "ValidationEngine.validate",
                validate,
                required=set(),
                optional={"changed_files", "should_stop"},
                skip_self=True,
            )
        )
    return checks


def _field_checks(modules: dict[str, ModuleType]) -> list[ContractCheck]:
    checks: list[ContractCheck] = []
    expected = {
        "ToolContext": (
            modules["beast.tools.base"].ToolContext,
            {
                "workspace",
                "approver",
                "max_read_bytes",
                "max_output_chars",
                "command_timeout",
                "intelligence",
                "changes",
            },
        ),
        "Workspace": (modules["beast.workspace.manager"].Workspace, {"root"}),
        "ChangeTracker": (
            modules["beast.core.changes"].ChangeTracker,
            {"root", "backup_dir", "clock"},
        ),
    }
    for label, (target, required) in expected.items():
        if not dataclasses.is_dataclass(target):
            checks.append(
                ContractCheck(label, False, "dataclass", "not a dataclass")
            )
            continue
        field_names = {field.name for field in dataclasses.fields(target)}
        missing = sorted(required - field_names)
        checks.append(
            ContractCheck(
                f"{label}.fields",
                not missing,
                f"fields include {sorted(required)}",
                "present" if not missing else f"missing {missing}",
            )
        )
    return checks


def _params_check(
    name: str,
    target: Any,
    *,
    required: set[str],
    optional: set[str],
    skip_self: bool = False,
) -> ContractCheck:
    try:
        signature = inspect.signature(target)
    except (TypeError, ValueError) as exc:
        return ContractCheck(name, False, "inspectable signature", str(exc))
    parameters = {
        parameter.name: parameter
        for parameter in signature.parameters.values()
        if not (skip_self and parameter.name == "self")
    }
    required_present = required <= set(parameters)
    optional_present = optional <= set(parameters)
    unexpected_required = {
        parameter_name
        for parameter_name, parameter in parameters.items()
        if parameter_name not in required | optional
        and parameter.default is inspect.Parameter.empty
        and parameter.kind
        not in {inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD}
    }
    ok = required_present and optional_present and not unexpected_required
    expected_text = f"required={sorted(required)} optional={sorted(optional)}"
    if not ok:
        details = []
        if not required_present:
            details.append(f"missing required {sorted(required - set(parameters))}")
        if not optional_present:
            details.append(f"missing optional {sorted(optional - set(parameters))}")
        if unexpected_required:
            details.append(f"unexpected required {sorted(unexpected_required)}")
        actual_text = "; ".join(details)
    else:
        actual_text = str(signature)
    return ContractCheck(name, ok, expected_text, actual_text)


def _callable_check(name: str, target: Any) -> ContractCheck:
    return ContractCheck(name, callable(target), "callable", type(target).__name__)


def _classmethod_check(owner: type[Any], name: str) -> ContractCheck:
    target = inspect.getattr_static(owner, name, None)
    return ContractCheck(
        f"{owner.__name__}.{name}.classmethod",
        isinstance(target, classmethod),
        "classmethod",
        type(target).__name__,
    )


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _git_metadata(source: Path) -> tuple[str | None, str | None]:
    commit = _git(source, "rev-parse", "HEAD")
    branch = _git(source, "rev-parse", "--abbrev-ref", "HEAD")
    return commit, branch


def _git(source: Path, *arguments: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(source), *arguments],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip() or None


@contextmanager
def _import_path(source: Path) -> Iterator[None]:
    """Temporarily make ``source`` importable without writing bytecode."""
    previous_flag = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(source))
    try:
        yield
    finally:
        try:
            sys.path.remove(str(source))
        except ValueError:
            pass
        sys.dont_write_bytecode = previous_flag
