"""Discovery registry for vendored ECC agents, skills, commands, rules, and hooks."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from factory.ecc.frontmatter import ParsedDocument, parse_component_file
from factory.ecc.models import (
    Compatibility,
    ComponentKind,
    ComponentRecord,
    ComponentStatus,
    RegistrySummary,
    map_tools_to_capabilities,
    normalize_tools,
)
from factory.ecc.snapshot import Snapshot, verify_snapshot
from factory.errors import (
    ComponentError,
    ComponentNotFoundError,
    ComponentParseError,
    SnapshotError,
)

_HOOK_SCRIPT_REF = re.compile(r"([A-Za-z0-9_.-]+\.(?:js|py|sh))\b")
_MARKDOWN_KINDS_WITH_FRONTMATTER = frozenset(
    {ComponentKind.AGENT, ComponentKind.SKILL, ComponentKind.COMMAND}
)


@dataclass(frozen=True, slots=True)
class EccRegistry:
    """Immutable view of the ECC components found in a snapshot."""

    root: Path
    components: tuple[ComponentRecord, ...]
    snapshot: Snapshot | None = None

    @classmethod
    def discover(
        cls,
        root: Path | str,
        *,
        snapshot: Snapshot | None = None,
        verify: bool = False,
    ) -> "EccRegistry":
        selected_root = Path(root)
        if not selected_root.is_dir():
            raise SnapshotError(
                "ECC snapshot root does not exist.", context={"path": str(selected_root)}
            )
        if verify:
            snapshot = verify_snapshot(selected_root)

        records: list[ComponentRecord] = []
        records.extend(_discover_markdown(selected_root, "agents", ComponentKind.AGENT, "ecc:agent:"))
        records.extend(_discover_skills(selected_root))
        records.extend(
            _discover_markdown(selected_root, "commands", ComponentKind.COMMAND, "ecc:command:")
        )
        records.extend(_discover_rules(selected_root))
        records.extend(_discover_hooks(selected_root))
        records.extend(_discover_hook_scripts(selected_root))
        records.extend(_discover_manifests(selected_root))

        seen: dict[str, ComponentRecord] = {}
        for record in records:
            if record.id in seen:
                raise ComponentError(
                    "Duplicate ECC component identifier.",
                    context={"id": record.id, "paths": [seen[record.id].relative_path, record.relative_path]},
                )
            seen[record.id] = record

        return cls(
            root=selected_root,
            components=tuple(
                sorted(seen.values(), key=lambda item: (item.kind.value, item.id))
            ),
            snapshot=snapshot,
        )

    def get(self, component_id: str) -> ComponentRecord:
        for record in self.components:
            if record.id == component_id:
                return record
        raise ComponentNotFoundError(
            "ECC component is not registered.", context={"id": component_id}
        )

    def by_kind(self, kind: ComponentKind) -> tuple[ComponentRecord, ...]:
        return tuple(record for record in self.components if record.kind == kind)

    def search(self, text: str) -> tuple[ComponentRecord, ...]:
        needle = text.strip().lower()
        if not needle:
            return self.components
        return tuple(
            record
            for record in self.components
            if needle in record.id.lower()
            or needle in record.name.lower()
            or needle in record.description.lower()
        )

    def summary(self) -> RegistrySummary:
        by_kind: dict[str, int] = {}
        by_status: dict[str, int] = {}
        with_issues = 0
        for record in self.components:
            by_kind[record.kind.value] = by_kind.get(record.kind.value, 0) + 1
            by_status[record.status.value] = by_status.get(record.status.value, 0) + 1
            if record.issues:
                with_issues += 1
        return RegistrySummary(
            total=len(self.components),
            by_kind=by_kind,
            by_status=by_status,
            components_with_issues=with_issues,
        )


def _discover_markdown(
    root: Path, directory: str, kind: ComponentKind, id_prefix: str
) -> list[ComponentRecord]:
    base = root / directory
    if not base.is_dir():
        return []
    return [
        _markdown_record(root, path, kind, id_prefix + path.stem, path.stem)
        for path in sorted(base.glob("*.md"))
        if path.is_file()
    ]


def _discover_skills(root: Path) -> list[ComponentRecord]:
    base = root / "skills"
    if not base.is_dir():
        return []
    records: list[ComponentRecord] = []
    for skill_dir in sorted(path for path in base.iterdir() if path.is_dir()):
        skill_file = skill_dir / "SKILL.md"
        if not skill_file.is_file():
            continue
        records.append(
            _markdown_record(
                root,
                skill_file,
                ComponentKind.SKILL,
                f"ecc:skill:{skill_dir.name}",
                skill_dir.name,
            )
        )
    return records


def _discover_rules(root: Path) -> list[ComponentRecord]:
    base = root / "rules"
    if not base.is_dir():
        return []
    records: list[ComponentRecord] = []
    for path in sorted(base.rglob("*.md")):
        if not path.is_file():
            continue
        relative = path.relative_to(base).as_posix()
        if relative == "README.md" or relative.startswith("README/"):
            continue
        stem = relative[:-3].replace("/", ".")
        records.append(
            _markdown_record(
                root, path, ComponentKind.RULE, f"ecc:rule:{stem}", stem
            )
        )
    return records


def _discover_hooks(root: Path) -> list[ComponentRecord]:
    base = root / "hooks"
    if not base.is_dir():
        return []
    records: list[ComponentRecord] = []
    for path in sorted(base.glob("*.json")):
        if not path.is_file():
            continue
        record = _parse_json_record(
            root, path, ComponentKind.HOOK, f"ecc:hook:{path.stem}", path.stem
        )
        records.append(record)
    return records


def _discover_hook_scripts(root: Path) -> list[ComponentRecord]:
    base = root / "scripts" / "hooks"
    if not base.is_dir():
        return []
    records: list[ComponentRecord] = []
    for path in sorted(item for item in base.iterdir() if item.is_file()):
        if path.suffix.lower() not in {".js", ".py", ".sh", ".mjs", ".cjs"}:
            continue
        try:
            raw = path.read_bytes()
        except OSError as exc:
            records.append(
                _unreadable_record(
                    root, path, ComponentKind.HOOK_SCRIPT, f"ecc:hook-script:{path.stem}", path.stem, exc
                )
            )
            continue
        records.append(
            ComponentRecord(
                id=f"ecc:hook-script:{path.stem}",
                kind=ComponentKind.HOOK_SCRIPT,
                name=path.stem,
                relative_path=path.relative_to(root).as_posix(),
                status=ComponentStatus.AVAILABLE,
                compatibility=Compatibility.FULL,
                description=f"ECC hook script ({path.suffix.lstrip('.') or 'file'}).",
                sha256=_sha256_bytes(raw),
                size_bytes=len(raw),
            )
        )
    return records


def _discover_manifests(root: Path) -> list[ComponentRecord]:
    base = root / "manifests"
    if not base.is_dir():
        return []
    return [
        _parse_json_record(
            root, path, ComponentKind.MANIFEST, f"ecc:manifest:{path.stem}", path.stem
        )
        for path in sorted(base.glob("*.json"))
        if path.is_file()
    ]


def _markdown_record(
    root: Path, path: Path, kind: ComponentKind, component_id: str, default_name: str
) -> ComponentRecord:
    try:
        document = parse_component_file(path)
    except ComponentParseError as exc:
        return _unreadable_record(root, path, kind, component_id, default_name, exc)

    metadata = document.metadata
    issues: list[str] = []
    description = _string_value(metadata.get("description"))
    if not description:
        description = _body_summary(document.body)
    if not description and kind is not ComponentKind.RULE:
        issues.append("missing description")
    name = _string_value(metadata.get("name")) or default_name
    if not document.has_frontmatter:
        if kind in _MARKDOWN_KINDS_WITH_FRONTMATTER:
            issues.append("missing frontmatter")

    declared_tools = normalize_tools(metadata.get("tools"))
    if kind == ComponentKind.COMMAND:
        declared_tools = _merge_tools(
            declared_tools,
            normalize_tools(metadata.get("allowed-tools")),
            normalize_tools(metadata.get("allowed_tools")),
        )
    capabilities, unmapped = map_tools_to_capabilities(declared_tools)
    if unmapped:
        issues.append("unmapped tools: " + ", ".join(unmapped))

    if unmapped:
        compatibility = Compatibility.PARTIAL
        status = ComponentStatus.DEGRADED
    elif issues:
        compatibility = Compatibility.FULL
        status = ComponentStatus.DEGRADED
    else:
        compatibility = Compatibility.FULL
        status = ComponentStatus.AVAILABLE

    return ComponentRecord(
        id=component_id,
        kind=kind,
        name=name,
        relative_path=path.relative_to(root).as_posix(),
        status=status,
        compatibility=compatibility,
        description=description,
        sha256=document.sha256,
        size_bytes=document.size_bytes,
        declared_tools=declared_tools,
        capabilities=capabilities,
        dependencies=(),
        issues=tuple(issues),
        metadata=metadata,
    )


def _parse_json_record(
    root: Path, path: Path, kind: ComponentKind, component_id: str, name: str
) -> ComponentRecord:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return _unreadable_record(root, path, kind, component_id, name, exc)

    issues: list[str] = []
    description = f"ECC {kind.value.replace('_', ' ')} metadata."
    dependencies: tuple[str, ...] = ()
    metadata: dict[str, Any] = {}
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return _unreadable_record(root, path, kind, component_id, name, exc)
    if not isinstance(data, dict):
        issues.append("JSON root is not an object")
    else:
        metadata = {"keys": sorted(str(key) for key in data)}
        if kind == ComponentKind.HOOK:
            hooks = data.get("hooks")
            if not isinstance(hooks, dict):
                issues.append("missing hooks object")
            else:
                metadata["events"] = sorted(str(event) for event in hooks)
                dependencies = _hook_dependencies(hooks)
        elif kind == ComponentKind.MANIFEST:
            if "$schema" in data:
                metadata["schema"] = str(data["$schema"])

    status = ComponentStatus.DEGRADED if issues else ComponentStatus.AVAILABLE
    compatibility = Compatibility.FULL if not issues else Compatibility.NONE
    return ComponentRecord(
        id=component_id,
        kind=kind,
        name=name,
        relative_path=path.relative_to(root).as_posix(),
        status=status,
        compatibility=compatibility,
        description=description,
        sha256=_sha256_bytes(raw),
        size_bytes=len(raw),
        dependencies=dependencies,
        issues=tuple(issues),
        metadata=metadata,
    )


def _unreadable_record(
    root: Path,
    path: Path,
    kind: ComponentKind,
    component_id: str,
    name: str,
    error: BaseException,
) -> ComponentRecord:
    try:
        raw = path.read_bytes()
        digest = _sha256_bytes(raw)
        size = len(raw)
    except OSError:
        digest = ""
        size = 0
    relative = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name
    return ComponentRecord(
        id=component_id,
        kind=kind,
        name=name,
        relative_path=relative,
        status=ComponentStatus.UNAVAILABLE,
        compatibility=Compatibility.NONE,
        description="Component could not be parsed.",
        sha256=digest,
        size_bytes=size,
        issues=(f"{type(error).__name__}: {error}",),
    )


def _hook_dependencies(hooks: dict[str, Any]) -> tuple[str, ...]:
    found: list[str] = []
    for entries in hooks.values():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for command in _iter_hook_commands(entry):
                for match in _HOOK_SCRIPT_REF.findall(command):
                    stem = Path(match).stem
                    dependency = f"ecc:hook-script:{stem}"
                    if dependency not in found:
                        found.append(dependency)
    return tuple(found)


def _iter_hook_commands(entry: dict[str, Any]) -> Iterable[str]:
    direct = entry.get("command")
    if isinstance(direct, str):
        yield direct
    nested = entry.get("hooks")
    if isinstance(nested, list):
        for item in nested:
            if isinstance(item, dict) and isinstance(item.get("command"), str):
                yield item["command"]


def _merge_tools(*groups: tuple[str, ...]) -> tuple[str, ...]:
    merged: list[str] = []
    for group in groups:
        for item in group:
            if item not in merged:
                merged.append(item)
    return tuple(merged)


def _string_value(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _body_summary(body: str) -> str:
    """Use the first heading or line as a human-readable fallback description."""
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()
            if heading:
                return heading[:200]
        return stripped[:200]
    return ""


def _sha256_bytes(raw: bytes) -> str:
    import hashlib

    return hashlib.sha256(raw).hexdigest()
