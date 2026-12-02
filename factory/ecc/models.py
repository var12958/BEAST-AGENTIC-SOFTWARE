"""Component model for the vendored ECC knowledge snapshot."""

from __future__ import annotations

import datetime as _datetime
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterable, Mapping

KNOWN_CAPABILITIES = frozenset(
    {
        "filesystem.read",
        "filesystem.write",
        "shell.execute",
        "tests.execute",
        "git.read",
        "git.branch",
        "git.commit",
        "git.merge",
        "network.access",
        "dependencies.install",
    }
)

_TOOL_CAPABILITIES: Mapping[str, str] = {
    "read": "filesystem.read",
    "grep": "filesystem.read",
    "glob": "filesystem.read",
    "ls": "filesystem.read",
    "write": "filesystem.write",
    "edit": "filesystem.write",
    "multiedit": "filesystem.write",
    "notebookedit": "filesystem.write",
    "bash": "shell.execute",
    "webfetch": "network.access",
    "websearch": "network.access",
}


class ComponentKind(str, Enum):
    AGENT = "agent"
    SKILL = "skill"
    COMMAND = "command"
    RULE = "rule"
    HOOK = "hook"
    HOOK_SCRIPT = "hook_script"
    MANIFEST = "manifest"


class ComponentStatus(str, Enum):
    AVAILABLE = "available"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


class Compatibility(str, Enum):
    FULL = "full"
    PARTIAL = "partial"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class ComponentRecord:
    """One discovered ECC asset, normalized for orchestration."""

    id: str
    kind: ComponentKind
    name: str
    relative_path: str
    status: ComponentStatus
    compatibility: Compatibility
    description: str
    sha256: str
    size_bytes: int
    declared_tools: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    issues: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))

    def to_dict(self, *, include_metadata: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind.value,
            "name": self.name,
            "relative_path": self.relative_path,
            "status": self.status.value,
            "compatibility": self.compatibility.value,
            "description": self.description,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "declared_tools": list(self.declared_tools),
            "capabilities": list(self.capabilities),
            "dependencies": list(self.dependencies),
            "issues": list(self.issues),
        }
        if include_metadata:
            payload["metadata"] = jsonable(dict(self.metadata))
        return payload


@dataclass(frozen=True, slots=True)
class RegistrySummary:
    total: int
    by_kind: Mapping[str, int]
    by_status: Mapping[str, int]
    components_with_issues: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "by_kind", MappingProxyType(dict(self.by_kind)))
        object.__setattr__(self, "by_status", MappingProxyType(dict(self.by_status)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "by_kind": dict(self.by_kind),
            "by_status": dict(self.by_status),
            "components_with_issues": self.components_with_issues,
        }


def normalize_tools(value: Any) -> tuple[str, ...]:
    """Normalize a tools field that may be a list or comma-separated string."""
    if value is None:
        return ()
    if isinstance(value, str):
        raw = value.replace("\n", ",")
        items: Iterable[Any] = raw.split(",")
    elif isinstance(value, (list, tuple, set)):
        items = value
    else:
        return ()
    result: list[str] = []
    for item in items:
        text = str(item).strip().strip("[]")
        if text and text not in result:
            result.append(text)
    return tuple(result)


def map_tools_to_capabilities(tools: Iterable[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Map declared ECC tool names to factory capabilities.

    Returns ``(capabilities, unmapped_tools)``. Unknown tools degrade a
    component rather than being silently treated as safe.
    """
    capabilities: list[str] = []
    unmapped: list[str] = []
    for tool in tools:
        if tool == "*":
            for capability in sorted(KNOWN_CAPABILITIES):
                if capability not in capabilities:
                    capabilities.append(capability)
            continue
        capability = _TOOL_CAPABILITIES.get(tool.strip().lower())
        if capability is None:
            unmapped.append(tool)
        elif capability not in capabilities:
            capabilities.append(capability)
    return tuple(capabilities), tuple(unmapped)


def jsonable(value: Any, *, depth: int = 0) -> Any:
    """Convert parsed YAML values into JSON-safe primitives."""
    if depth > 12:
        return "<max-depth>"
    if isinstance(value, Mapping):
        return {str(key): jsonable(item, depth=depth + 1) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(item, depth=depth + 1) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (_datetime.date, _datetime.datetime, _datetime.time)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)
