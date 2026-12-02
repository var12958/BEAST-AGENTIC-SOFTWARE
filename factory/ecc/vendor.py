"""Vendoring of a pinned, curated ECC snapshot.

The vendor step copies read-only knowledge assets from a verified ECC checkout
into ``vendor/everything-claude-code``. It never modifies the source checkout
and never deletes an existing snapshot: a conflicting snapshot must be moved
aside explicitly with ``replace=True``, which keeps a timestamped backup.
"""

from __future__ import annotations

import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from factory.ecc.models import jsonable
from factory.ecc.snapshot import (
    SNAPSHOT_FILENAME,
    SNAPSHOT_SCHEMA_VERSION,
    Snapshot,
    build_file_manifest,
    load_snapshot,
    verify_snapshot,
)
from factory.errors import IntegrityError, SnapshotError

PINNED_ECC_COMMIT = "fce4513d58dc723177045dd7c3a3568d5c016407"
ECC_REPOSITORY = "https://github.com/var12958/everything-claude-code"
ECC_LICENSE = "MIT"
ECC_COPYRIGHT = "Copyright (c) 2026 Affaan Mustafa"

# Only skills that directly support software-factory work are vendored.
CURATED_SKILLS: tuple[str, ...] = (
    "agentic-engineering",
    "tdd-workflow",
    "verification-loop",
    "security-review",
    "python-patterns",
    "python-testing",
    "coding-standards",
    "api-design",
    "backend-patterns",
    "frontend-patterns",
    "database-migrations",
    "e2e-testing",
)


@dataclass(frozen=True, slots=True)
class VendorResult:
    root: Path
    snapshot: Snapshot
    created: bool
    copied_files: int
    backup_dir: Path | None = None

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "root": str(self.root),
            "created": self.created,
            "copied_files": self.copied_files,
            "snapshot_id": self.snapshot.snapshot_id,
            "commit": self.snapshot.commit,
            "counts": dict(self.snapshot.counts),
        }
        if self.backup_dir is not None:
            payload["backup_dir"] = str(self.backup_dir)
        return payload


def vendor_ecc(
    source: Path | str,
    destination: Path | str,
    *,
    commit: str = PINNED_ECC_COMMIT,
    branch: str = "main",
    repository: str = ECC_REPOSITORY,
    replace: bool = False,
    require_pinned_commit: bool = True,
) -> VendorResult:
    """Copy the curated ECC asset set into ``destination`` atomically.

    Raises ``SnapshotError`` if the source does not match the requested commit
    and ``require_pinned_commit`` is true. Existing snapshots are verified and
    reused when intact; a conflicting snapshot is only moved aside when
    ``replace=True`` is supplied by the caller.
    """
    source_root = Path(source).resolve()
    target_root = Path(destination).resolve()

    if not source_root.is_dir():
        raise SnapshotError(
            "ECC source directory does not exist.", context={"path": str(source_root)}
        )
    if not (source_root / "LICENSE").is_file():
        raise SnapshotError(
            "ECC source is missing its LICENSE file.", context={"path": str(source_root)}
        )
    if require_pinned_commit and commit != PINNED_ECC_COMMIT:
        raise SnapshotError(
            "Refusing to vendor an ECC commit that is not the pinned snapshot commit.",
            context={"expected": PINNED_ECC_COMMIT, "actual": commit},
        )

    if target_root.exists():
        existing = _existing_snapshot_state(target_root)
        if existing is not None and existing.commit == commit:
            return VendorResult(
                root=target_root,
                snapshot=existing,
                created=False,
                copied_files=len(existing.files),
            )
        if not replace:
            detail = (
                f"existing snapshot at commit {existing.commit}"
                if existing is not None
                else "a non-snapshot directory"
            )
            raise SnapshotError(
                "Destination already exists and differs from the requested snapshot. "
                "Re-run with replace=True (an explicit, non-destructive backup is kept).",
                context={"path": str(target_root), "existing": detail, "commit": commit},
            )

    target_root.parent.mkdir(parents=True, exist_ok=True)
    temporary = target_root.parent / f".{target_root.name}.tmp-{uuid.uuid4().hex}"
    backup: Path | None = None

    try:
        temporary.mkdir(parents=False, exist_ok=False)
        relative_paths = _collect_relative_paths(source_root)
        _copy_files(source_root, temporary, relative_paths)
        notice_path = temporary / "NOTICE"
        notice_path.write_text(_notice_text(commit, branch, repository), encoding="utf-8")
        relative_paths.append("NOTICE")

        manifest = build_file_manifest(temporary, relative_paths)
        snapshot = Snapshot(
            schema_version=SNAPSHOT_SCHEMA_VERSION,
            snapshot_id=f"ecc-{commit[:7]}",
            repository=repository,
            commit=commit,
            branch=branch,
            license_name=ECC_LICENSE,
            created_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            curated_skills=CURATED_SKILLS,
            files=manifest,
            counts=_count_files(relative_paths),
            root=temporary,
        )
        _write_snapshot(temporary, snapshot)

        if target_root.exists():
            backup = target_root.parent / (
                f"{target_root.name}.backup-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
            )
            if backup.exists():
                raise SnapshotError(
                    "Backup destination already exists; refusing to overwrite it.",
                    context={"path": str(backup)},
                )
            target_root.replace(backup)

        temporary.replace(target_root)
        final = load_snapshot(target_root)
        verify_snapshot(target_root)
        return VendorResult(
            root=target_root,
            snapshot=final,
            created=True,
            copied_files=len(final.files),
            backup_dir=backup,
        )
    except IntegrityError:
        raise
    except SnapshotError:
        raise
    except OSError as exc:
        raise SnapshotError(
            "ECC vendoring failed while writing the snapshot.",
            context={"source": str(source_root), "destination": str(target_root)},
            cause=exc,
        ) from exc
    finally:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)


def _existing_snapshot_state(root: Path) -> Snapshot | None:
    if not (root / SNAPSHOT_FILENAME).is_file():
        return None
    try:
        verify_snapshot(root)
    except IntegrityError as exc:
        raise SnapshotError(
            "Existing destination is a snapshot but fails integrity verification. "
            "Refusing to overwrite it without an explicit replace.",
            context={"path": str(root), "detail": exc.to_dict()},
            cause=exc,
        ) from exc
    return load_snapshot(root)


def _collect_relative_paths(source: Path) -> list[str]:
    relative: set[str] = set()

    def add_file(path: Path) -> None:
        if path.is_symlink():
            raise SnapshotError(
                "Symlinks are not supported in the ECC snapshot.",
                context={"path": str(path)},
            )
        if not path.is_file():
            raise SnapshotError(
                "Expected a regular file in the ECC source.",
                context={"path": str(path)},
            )
        relative.add(path.relative_to(source).as_posix())

    add_file(source / "LICENSE")
    readme = source / "README.md"
    if readme.is_file():
        add_file(readme)

    for path in sorted((source / "agents").glob("*.md")):
        add_file(path)
    for path in sorted((source / "commands").glob("*.md")):
        add_file(path)

    skills_root = source / "skills"
    for skill in CURATED_SKILLS:
        skill_dir = skills_root / skill
        if not skill_dir.is_dir():
            raise SnapshotError(
                "A curated ECC skill is missing from the source.",
                context={"skill": skill, "path": str(skill_dir)},
            )
        for path in sorted(skill_dir.rglob("*")):
            if path.is_file() or path.is_symlink():
                add_file(path)

    rules_root = source / "rules"
    if rules_root.is_dir():
        for path in sorted(rules_root.rglob("*.md")):
            add_file(path)

    hooks_root = source / "hooks"
    if hooks_root.is_dir():
        for path in sorted(hooks_root.iterdir()):
            if path.is_file() or path.is_symlink():
                add_file(path)

    for directory in (source / "scripts" / "hooks", source / "scripts" / "lib"):
        if directory.is_dir():
            for path in sorted(directory.rglob("*")):
                if path.is_file() or path.is_symlink():
                    add_file(path)

    manifests_root = source / "manifests"
    if manifests_root.is_dir():
        for path in sorted(manifests_root.glob("*.json")):
            add_file(path)

    return sorted(relative)


def _copy_files(source: Path, destination: Path, relative_paths: Iterable[str]) -> None:
    for relative in relative_paths:
        source_path = source / relative
        target_path = destination / relative
        target_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, target_path)


def _write_snapshot(root: Path, snapshot: Snapshot) -> None:
    data = jsonable(snapshot.to_dict())
    path = root / SNAPSHOT_FILENAME
    path.write_text(
        _json_dumps(data) + "\n",
        encoding="utf-8",
    )


def _json_dumps(value: object) -> str:
    import json

    return json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True)


def _notice_text(commit: str, branch: str, repository: str) -> str:
    return (
        "Everything Claude Code (ECC) — vendored snapshot\n"
        "=================================================\n\n"
        f"Source:    {repository}\n"
        f"Commit:    {commit}\n"
        f"Branch:    {branch}\n"
        f"License:   {ECC_LICENSE}\n"
        f"Copyright: {ECC_COPYRIGHT}\n\n"
        "This directory is a read-only knowledge snapshot used by the Agentic\n"
        "Software Factory. It is not modified in place. The full MIT license text\n"
        "is preserved in LICENSE.\n\n"
        "Skills from third-party sources are excluded; only root-MIT skills\n"
        "selected in factory/ecc/vendor.py are present.\n"
    )


def _count_files(relative_paths: Iterable[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for relative in relative_paths:
        if relative.startswith("agents/"):
            key = "agents"
        elif relative.startswith("commands/"):
            key = "commands"
        elif relative.startswith("skills/"):
            key = "skills"
        elif relative.startswith("rules/"):
            key = "rules"
        elif relative.startswith("hooks/"):
            key = "hooks"
        elif relative.startswith("scripts/"):
            key = "scripts"
        elif relative.startswith("manifests/"):
            key = "manifests"
        else:
            key = "metadata"
        counts[key] = counts.get(key, 0) + 1
    return counts
