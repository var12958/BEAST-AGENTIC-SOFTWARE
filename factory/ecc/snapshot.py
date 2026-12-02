"""Snapshot metadata and SHA-256 integrity verification.

A vendored ECC snapshot is identified by its source commit and an exact file
manifest. Verification fails closed: a missing file, a modified file, a
symlink, or an unexpected extra file is an integrity error.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from factory.errors import IntegrityError, SnapshotError

SNAPSHOT_FILENAME = "SNAPSHOT.json"
SNAPSHOT_SCHEMA_VERSION = "1.0"
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_TOP_LEVEL_KEYS = frozenset(
    {
        "schema_version",
        "snapshot_id",
        "source",
        "license",
        "created_at",
        "curated_skills",
        "files",
        "counts",
    }
)
_SOURCE_KEYS = frozenset({"repository", "commit", "branch"})
_FILE_KEYS = frozenset({"sha256", "size_bytes"})


@dataclass(frozen=True, slots=True)
class SnapshotFile:
    path: str
    sha256: str
    size_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return {"sha256": self.sha256, "size_bytes": self.size_bytes}


@dataclass(frozen=True, slots=True)
class Snapshot:
    schema_version: str
    snapshot_id: str
    repository: str
    commit: str
    branch: str
    license_name: str
    created_at: str
    curated_skills: tuple[str, ...]
    files: Mapping[str, SnapshotFile] = field(repr=False)
    counts: Mapping[str, int] = field(default_factory=dict)
    root: Path = field(default=Path("."), repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "files", MappingProxyType(dict(self.files)))
        object.__setattr__(self, "counts", MappingProxyType(dict(self.counts)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "snapshot_id": self.snapshot_id,
            "source": {
                "repository": self.repository,
                "commit": self.commit,
                "branch": self.branch,
            },
            "license": self.license_name,
            "created_at": self.created_at,
            "curated_skills": list(self.curated_skills),
            "files": {
                path: entry.to_dict() for path, entry in sorted(self.files.items())
            },
            "counts": dict(sorted(self.counts.items())),
        }


def load_snapshot(root: Path | str) -> Snapshot:
    """Load and structurally validate ``SNAPSHOT.json`` from a vendored root."""
    selected_root = Path(root)
    path = selected_root / SNAPSHOT_FILENAME
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise SnapshotError(
            "ECC snapshot metadata is missing.",
            context={"path": str(path)},
            cause=exc,
        ) from exc
    except OSError as exc:
        raise SnapshotError(
            "ECC snapshot metadata could not be read.",
            context={"path": str(path)},
            cause=exc,
        ) from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SnapshotError(
            "ECC snapshot metadata is not valid JSON.",
            context={"path": str(path)},
            cause=exc,
        ) from exc

    if not isinstance(data, dict):
        raise SnapshotError(
            "ECC snapshot metadata root must be an object.",
            context={"path": str(path)},
        )

    unknown = sorted(set(data) - _TOP_LEVEL_KEYS)
    if unknown:
        raise SnapshotError(
            "ECC snapshot metadata contains unknown keys.",
            context={"path": str(path), "keys": unknown},
        )

    schema_version = _require_string(data, "schema_version", path)
    if schema_version != SNAPSHOT_SCHEMA_VERSION:
        raise SnapshotError(
            "Unsupported snapshot schema version.",
            context={"path": str(path), "version": schema_version},
        )

    source = data.get("source")
    if not isinstance(source, dict):
        raise SnapshotError(
            "Snapshot source metadata must be an object.", context={"path": str(path)}
        )
    unknown_source = sorted(set(source) - _SOURCE_KEYS)
    if unknown_source:
        raise SnapshotError(
            "Snapshot source metadata contains unknown keys.",
            context={"path": str(path), "keys": unknown_source},
        )
    repository = _require_string(source, "repository", path)
    commit = _require_string(source, "commit", path)
    if not _COMMIT_PATTERN.match(commit):
        raise SnapshotError(
            "Snapshot commit must be a full 40-character SHA-1.",
            context={"path": str(path), "commit": commit},
        )
    branch = _require_string(source, "branch", path)

    license_data = data.get("license")
    if isinstance(license_data, str):
        license_name = license_data
    elif isinstance(license_data, dict):
        license_name = _require_string(license_data, "name", path)
    else:
        raise SnapshotError(
            "Snapshot license metadata is missing.", context={"path": str(path)}
        )

    curated_raw = data.get("curated_skills", [])
    if not isinstance(curated_raw, list) or not all(
        isinstance(item, str) and item for item in curated_raw
    ):
        raise SnapshotError(
            "curated_skills must be a list of strings.", context={"path": str(path)}
        )

    raw_files = data.get("files")
    if not isinstance(raw_files, dict):
        raise SnapshotError(
            "Snapshot files must be an object.", context={"path": str(path)}
        )
    files: dict[str, SnapshotFile] = {}
    for relative, entry in raw_files.items():
        if not isinstance(relative, str):
            raise SnapshotError(
                "Snapshot file paths must be strings.", context={"path": str(path)}
            )
        _validate_relative_path(relative, path)
        if not isinstance(entry, dict):
            raise SnapshotError(
                "Snapshot file entries must be objects.",
                context={"path": str(path), "file": relative},
            )
        unknown_entry = sorted(set(entry) - _FILE_KEYS)
        if unknown_entry:
            raise SnapshotError(
                "Snapshot file entry contains unknown keys.",
                context={"path": str(path), "file": relative, "keys": unknown_entry},
            )
        digest = _require_string(entry, "sha256", path)
        if not _SHA256_PATTERN.match(digest):
            raise SnapshotError(
                "Snapshot file digest is not a SHA-256 hex string.",
                context={"path": str(path), "file": relative},
            )
        size = entry.get("size_bytes")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise SnapshotError(
                "Snapshot file size must be a non-negative integer.",
                context={"path": str(path), "file": relative},
            )
        files[relative] = SnapshotFile(relative, digest, size)

    raw_counts = data.get("counts", {})
    if not isinstance(raw_counts, dict) or not all(
        isinstance(value, int) and not isinstance(value, bool) and value >= 0
        for value in raw_counts.values()
    ):
        raise SnapshotError(
            "Snapshot counts must map names to non-negative integers.",
            context={"path": str(path)},
        )

    return Snapshot(
        schema_version=schema_version,
        snapshot_id=_require_string(data, "snapshot_id", path),
        repository=repository,
        commit=commit,
        branch=branch,
        license_name=license_name,
        created_at=_require_string(data, "created_at", path),
        curated_skills=tuple(curated_raw),
        files=files,
        counts=raw_counts,
        root=selected_root,
    )


def verify_snapshot(root: Path | str, *, allow_extra: bool = False) -> Snapshot:
    """Verify every manifest entry and reject unexpected extra files."""
    selected_root = Path(root)
    snapshot = load_snapshot(selected_root)
    mismatches: list[dict[str, Any]] = []

    for relative, entry in sorted(snapshot.files.items()):
        path = selected_root / PurePosixPath(relative)
        if path.is_symlink():
            mismatches.append({"file": relative, "problem": "symlink"})
            continue
        try:
            stat = path.stat()
        except FileNotFoundError:
            mismatches.append({"file": relative, "problem": "missing"})
            continue
        except OSError as exc:
            mismatches.append(
                {"file": relative, "problem": f"unreadable: {exc}"}
            )
            continue
        if stat.st_size != entry.size_bytes:
            mismatches.append(
                {
                    "file": relative,
                    "problem": "size",
                    "expected": entry.size_bytes,
                    "actual": stat.st_size,
                }
            )
            continue
        actual = file_sha256(path)
        if actual != entry.sha256:
            mismatches.append(
                {
                    "file": relative,
                    "problem": "digest",
                    "expected": entry.sha256,
                    "actual": actual,
                }
            )

    extra: list[str] = []
    if not allow_extra:
        for path in sorted(selected_root.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(selected_root).as_posix()
            if relative == SNAPSHOT_FILENAME:
                continue
            if relative not in snapshot.files:
                extra.append(relative)

    if mismatches or extra:
        raise IntegrityError(
            "ECC snapshot integrity verification failed.",
            context={
                "root": str(selected_root),
                "commit": snapshot.commit,
                "mismatches": mismatches,
                "unexpected_files": extra,
            },
        )
    return snapshot


def file_sha256(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def build_file_manifest(
    root: Path, relative_paths: Iterable[str]
) -> dict[str, SnapshotFile]:
    entries: dict[str, SnapshotFile] = {}
    for relative in sorted(relative_paths):
        path = root / PurePosixPath(relative)
        entries[relative] = SnapshotFile(
            path=relative,
            sha256=file_sha256(path),
            size_bytes=path.stat().st_size,
        )
    return entries


def _validate_relative_path(relative: str, metadata_path: Path) -> None:
    if "\\" in relative or relative.startswith("/"):
        raise SnapshotError(
            "Snapshot file paths must be relative POSIX paths.",
            context={"path": str(metadata_path), "file": relative},
        )
    pure = PurePosixPath(relative)
    if pure.is_absolute() or not pure.parts or ".." in pure.parts:
        raise SnapshotError(
            "Snapshot file path escapes the snapshot root.",
            context={"path": str(metadata_path), "file": relative},
        )


def _require_string(data: Mapping[str, Any], key: str, path: Path) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SnapshotError(
            "Snapshot metadata is missing a required string.",
            context={"path": str(path), "key": key},
        )
    return value
