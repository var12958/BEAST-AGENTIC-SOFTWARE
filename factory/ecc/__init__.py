"""Vendored Everything Claude Code knowledge snapshot."""

from __future__ import annotations

from factory.ecc.frontmatter import ParsedDocument, parse_component_file, parse_markdown_text
from factory.ecc.models import (
    Compatibility,
    ComponentKind,
    ComponentRecord,
    ComponentStatus,
    RegistrySummary,
    map_tools_to_capabilities,
    normalize_tools,
)
from factory.ecc.registry import EccRegistry
from factory.ecc.snapshot import (
    SNAPSHOT_FILENAME,
    SNAPSHOT_SCHEMA_VERSION,
    Snapshot,
    SnapshotFile,
    load_snapshot,
    verify_snapshot,
)

__all__ = [
    "Compatibility",
    "ComponentKind",
    "ComponentRecord",
    "ComponentStatus",
    "EccRegistry",
    "ParsedDocument",
    "RegistrySummary",
    "SNAPSHOT_FILENAME",
    "SNAPSHOT_SCHEMA_VERSION",
    "Snapshot",
    "SnapshotFile",
    "load_snapshot",
    "map_tools_to_capabilities",
    "normalize_tools",
    "parse_component_file",
    "parse_markdown_text",
    "verify_snapshot",
]
