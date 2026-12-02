"""Factory integration with the BEAST execution substrate."""

from __future__ import annotations

from factory.integrations.beast.adapter import (
    BeastAdapter,
    BeastHealth,
    BeastToolSummary,
    DenyAllApprover,
    NoopCommandRunner,
)
from factory.integrations.beast.autonomous import (
    BeastAutonomousExecutor,
    PersistedApprovalGate,
)
from factory.integrations.beast.contracts import (
    BeastContracts,
    ContractCheck,
    load_beast_modules,
    verify_contracts,
)
from factory.integrations.beast.executor import (
    ApplyOutcome,
    BeastExecutor,
    BeastToolApplier,
    WorkspaceApplier,
)

__all__ = [
    "ApplyOutcome",
    "BeastAdapter",
    "BeastAutonomousExecutor",
    "BeastContracts",
    "BeastExecutor",
    "BeastHealth",
    "BeastToolApplier",
    "BeastToolSummary",
    "ContractCheck",
    "DenyAllApprover",
    "NoopCommandRunner",
    "PersistedApprovalGate",
    "WorkspaceApplier",
    "load_beast_modules",
    "verify_contracts",
]
