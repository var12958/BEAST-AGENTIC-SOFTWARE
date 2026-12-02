"""Terminal and JSON views of the discovered ECC agent registry."""

from __future__ import annotations

import textwrap
from collections import defaultdict
from typing import Any, Sequence

from factory.config import ModelPolicy
from factory.ecc.agents import AgentCatalog
from factory.ecc.models import ComponentKind, ComponentRecord
from factory.ecc.registry import EccRegistry
from factory.errors import ComponentNotFoundError
from factory.schemas.enums import TaskStatus
from factory.schemas.task import TaskEnvelope

_CATEGORY_ORDER = (
    "Planning and requirements",
    "Software architecture",
    "Development and implementation",
    "Testing and QA",
    "Code review",
    "Security review",
    "Documentation",
    "Cross-cutting / other",
)
_ACTIVE_TASK_STATUSES = frozenset({TaskStatus.RUNNING, TaskStatus.VALIDATING})


class AgentRegistryDashboard:
    """Render discovered agents, configured models, and persisted task activity."""

    def __init__(
        self,
        registry: EccRegistry,
        model_policy: ModelPolicy,
        *,
        active_tasks: Sequence[TaskEnvelope] = (),
    ) -> None:
        self.registry = registry
        self.model_policy = model_policy
        self.active_tasks = tuple(
            task for task in active_tasks if task.status in _ACTIVE_TASK_STATUSES
        )
        self.catalog = AgentCatalog.from_registry(registry)

    def snapshot(self) -> dict[str, Any]:
        agents = sorted(
            self.registry.by_kind(ComponentKind.AGENT),
            key=lambda record: (self._category(record), record.name.lower()),
        )
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for record in agents:
            grouped[self._category(record)].append(
                {
                    "id": record.id,
                    "name": record.name,
                    "category": self._category(record),
                    "description": record.description,
                    "status": record.status.value,
                    "capabilities": list(record.capabilities),
                    "source": record.relative_path,
                    "issues": list(record.issues),
                }
            )

        statuses: dict[str, int] = defaultdict(int)
        for record in agents:
            statuses[record.status.value] += 1

        ollama_roles = {
            name: role
            for name, role in self.model_policy.roles.items()
            if role.provider.lower() == "ollama"
        }
        default_role = ollama_roles.get("default")

        active = []
        for task in self.active_tasks:
            role = task.model_role or task.role
            try:
                agent_name = self.catalog.resolve(role).name
            except ComponentNotFoundError:
                agent_name = f"Unmapped role: {role}"
            active.append(
                {
                    "task_id": task.task_id,
                    "task_title": task.title,
                    "role": role,
                    "agent": agent_name,
                    "status": task.status.value,
                }
            )

        return {
            "registered_agents": len(agents),
            "available_agents": statuses["available"],
            "degraded_agents": statuses["degraded"],
            "unavailable_agents": statuses["unavailable"],
            "groups": {
                category: grouped[category]
                for category in _CATEGORY_ORDER
                if grouped[category]
            },
            "ollama": {
                "configured_default": (
                    default_role.model if default_role is not None else None
                ),
                "roles": {
                    name: {
                        "model": role.model,
                        "fallbacks": list(role.fallbacks),
                    }
                    for name, role in sorted(ollama_roles.items())
                },
            },
            "active_executions": active,
            "active_status_source": "persisted Factory tasks marked running or validating",
        }

    def render_text(self, *, color: bool = False) -> str:
        data = self.snapshot()
        lines = [
            "AGENTIC SOFTWARE FACTORY  |  ECC AGENT REGISTRY",
            "=" * 52,
            (
                f"Registered: {data['registered_agents']}   "
                f"Available: {data['available_agents']}   "
                f"Degraded: {data['degraded_agents']}   "
                f"Unavailable: {data['unavailable_agents']}"
            ),
            "",
            "REGISTERED AGENTS",
            "Definitions discovered from the configured ECC snapshot:",
        ]

        for category, records in data["groups"].items():
            lines.extend(("", f"[{category}]"))
            rows = [
                (
                    ("! " if record["status"] == "degraded" else "")
                    + record["name"],
                    (
                        "!! DEGRADED"
                        if record["status"] == "degraded"
                        else record["status"].upper()
                    ),
                    record["description"],
                )
                for record in records
            ]
            lines.extend(_render_agent_table(rows, color=color))

        ollama = data["ollama"]
        lines.extend(
            (
                "",
                "CONFIGURED OLLAMA MODELS  |  separate from agent definitions",
            )
        )
        if ollama["configured_default"] is None:
            lines.append("No Ollama model is configured.")
        else:
            lines.append(f"Default configured model: {ollama['configured_default']}")
            lines.extend(
                _render_table(
                    ("ROLE", "MODEL", "FALLBACKS"),
                    [
                        (
                            role + (" (default)" if role == "default" else ""),
                            config["model"],
                            ", ".join(config["fallbacks"]) or "-",
                        )
                        for role, config in ollama["roles"].items()
                    ],
                    (24, 24, 28),
                )
            )

        lines.extend(
            (
                "",
                "ACTIVE EXECUTIONS  |  distinct from registered agents",
                "Source: persisted Factory tasks marked running or validating; "
                "not a live process probe.",
            )
        )
        active = data["active_executions"]
        if active:
            lines.extend(
                _render_table(
                    ("AGENT", "TASK", "STATUS"),
                    [
                        (
                            item["agent"],
                            f"{item['task_title']} ({item['task_id']})",
                            item["status"].upper(),
                        )
                        for item in active
                    ],
                    (28, 54, 14),
                )
            )
        else:
            lines.append("No tasks are currently recorded as running or validating.")

        if data["degraded_agents"]:
            lines.extend(
                (
                    "",
                    "!! DEGRADED agents are marked with ! and require attention; "
                    "see their source metadata for issues.",
                )
            )
        return "\n".join(lines)

    @staticmethod
    def _category(record: ComponentRecord) -> str:
        name = record.name.lower().replace("_", "-")
        description = record.description.lower()
        if "security" in name and "review" in name:
            return "Security review"
        if "reviewer" in name or "code review" in description:
            return "Code review"
        if "doc" in name or "documentation" in description:
            return "Documentation"
        if "architect" in name or "architecture specialist" in description:
            return "Software architecture"
        if name == "planner" or "planning specialist" in description:
            return "Planning and requirements"
        if (
            "test" in name
            or "e2e" in name
            or "testing specialist" in description
            or "test-driven" in description
        ):
            return "Testing and QA"
        if "resolver" in name or "refactor" in name:
            return "Development and implementation"
        return "Cross-cutting / other"


def _render_agent_table(
    rows: Sequence[tuple[str, str, str]], *, color: bool
) -> list[str]:
    widths = (24, 14, 68)
    border = "+" + "+".join("-" * (width + 2) for width in widths) + "+"
    header = ("AGENT", "STATUS", "SPECIALIZATION")
    lines = [
        border,
        "|" + "|".join(f" {cell:<{width}} " for cell, width in zip(header, widths)) + "|",
        border,
    ]
    for name, status, description in rows:
        wrapped = textwrap.wrap(description, width=widths[2]) or [""]
        for index in range(max(1, len(wrapped))):
            cells = (
                name if index == 0 else "",
                status if index == 0 else "",
                wrapped[index] if index < len(wrapped) else "",
            )
            padded = [
                f" {cell:<{width}} "
                for cell, width in zip(cells, widths)
            ]
            if color and status == "!! DEGRADED" and index == 0:
                padded[1] = f"\033[1;31m{padded[1]}\033[0m"
            lines.append("|" + "|".join(padded) + "|")
    lines.append(border)
    return lines


def _render_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    widths: Sequence[int],
) -> list[str]:
    border = "+" + "+".join("-" * (width + 2) for width in widths) + "+"
    lines = [border]
    lines.append(
        "|"
        + "|".join(
            f" {str(cell):<{width}} "
            for cell, width in zip(headers, widths)
        )
        + "|"
    )
    lines.append(border)
    for row in rows:
        lines.append(
            "|"
            + "|".join(
                f" {str(cell):<{width}} "
                for cell, width in zip(row, widths)
            )
            + "|"
        )
    lines.append(border)
    return lines


__all__ = ["AgentRegistryDashboard"]
