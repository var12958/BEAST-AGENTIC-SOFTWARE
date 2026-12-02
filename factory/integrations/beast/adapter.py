"""Read-only BEAST adapter used for inspection and contract-safe composition.

Phase 1 deliberately stops at inspection: no model is contacted, no command is
run, and no file in the BEAST checkout is written. ``DenyAllApprover`` and
``NoopCommandRunner`` exist so that any accidental attempt to act fails closed.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from factory.errors import BeastIntegrationError
from factory.integrations.beast.contracts import (
    BeastContracts,
    load_beast_modules,
    verify_contracts,
)


@dataclass(slots=True)
class DenyAllApprover:
    """Approver that records requests and always refuses them."""

    requests: list[Any] = field(default_factory=list)

    async def approve(self, request: Any) -> bool:
        self.requests.append(request)
        return False


class NoopCommandRunner:
    """Fail-closed command runner for read-only inspection.

    It is not a sandbox. It simply refuses every command so that a wiring
    mistake cannot execute anything during inspection.
    """

    async def run(self, command: Any, *, timeout: float) -> Any:
        raise BeastIntegrationError(
            "Command execution is disabled in the read-only BEAST adapter.",
            context={"command": str(command), "timeout": timeout},
        )


@dataclass(frozen=True, slots=True)
class BeastToolSummary:
    name: str
    description: str
    permission: str

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "description": self.description,
            "permission": self.permission,
        }


@dataclass(frozen=True, slots=True)
class BeastHealth:
    contracts: BeastContracts
    tools: tuple[BeastToolSummary, ...]
    probe_workspace: str

    @property
    def ok(self) -> bool:
        return self.contracts.ok and bool(self.tools)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "contracts": self.contracts.to_dict(),
            "tools": [tool.to_dict() for tool in self.tools],
            "probe_workspace": self.probe_workspace,
        }


@dataclass(frozen=True, slots=True)
class BeastAdapter:
    """Verified, read-only view of one BEAST checkout."""

    source: Path
    contracts: BeastContracts

    @classmethod
    def inspect(cls, source: Path | str) -> "BeastAdapter":
        selected = Path(source).resolve()
        contracts = verify_contracts(selected)
        return cls(source=selected, contracts=contracts)

    def assert_ready(self) -> None:
        self.contracts.assert_ok()

    def health(self) -> BeastHealth:
        """Construct the tool registry in a throwaway workspace.

        This proves the BEAST composition seam works without touching the
        configured BEAST checkout or the user's project.
        """
        self.contracts.assert_ok()
        modules = load_beast_modules(self.source)
        workspace_type = modules["beast.workspace.manager"].Workspace
        context_type = modules["beast.tools.base"].ToolContext
        registry_type = modules["beast.tools.registry"].ToolRegistry

        with tempfile.TemporaryDirectory(prefix="factory-beast-probe-") as probe:
            try:
                workspace = workspace_type(Path(probe))
                context = context_type(
                    workspace=workspace,
                    approver=DenyAllApprover(),
                )
                registry = registry_type.default(context)
            except Exception as exc:
                raise BeastIntegrationError(
                    "BEAST's tool registry could not be constructed in a probe workspace.",
                    context={"source": str(self.source)},
                    cause=exc,
                ) from exc

            tools = tuple(
                _tool_summary(tool)
                for tool in (registry.get(name) for name in registry.names)
                if tool is not None
            )

        return BeastHealth(
            contracts=self.contracts,
            tools=tuple(sorted(tools, key=lambda item: item.name)),
            probe_workspace="<temporary>",
        )


def _tool_summary(tool: Any) -> BeastToolSummary:
    permission = getattr(tool, "permission", "")
    return BeastToolSummary(
        name=str(getattr(tool, "name", "<unnamed>")),
        description=str(getattr(tool, "description", "")),
        permission=str(getattr(permission, "value", permission)),
    )
