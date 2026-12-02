"""Snapshot integrity and vendoring tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from factory.ecc.snapshot import (
    SNAPSHOT_FILENAME,
    load_snapshot,
    verify_snapshot,
)
from factory.ecc.vendor import (
    CURATED_SKILLS,
    ECC_LICENSE,
    PINNED_ECC_COMMIT,
    vendor_ecc,
)
from factory.errors import IntegrityError, SnapshotError
from tests.conftest import write_text


@pytest.fixture
def ecc_source(tmp_path: Path) -> Path:
    source = tmp_path / "ecc-source"
    write_text(source / "LICENSE", "MIT License\n")
    write_text(source / "README.md", "# ECC\n")
    write_text(
        source / "agents" / "planner.md",
        "---\nname: planner\ndescription: Plans\ntools: [Read]\n---\n\n# Planner\n",
    )
    write_text(
        source / "commands" / "plan.md",
        "---\ndescription: Plan\n---\n\n# Plan\n",
    )
    for index, skill in enumerate(CURATED_SKILLS):
        write_text(
            source / "skills" / skill / "SKILL.md",
            f"---\nname: {skill}\ndescription: Skill {skill}\n---\n\n# {skill}\n",
        )
        if index == 0:
            write_text(source / "skills" / skill / "reference.md", "reference\n")
    write_text(source / "rules" / "common" / "testing.md", "# Testing\n")
    write_text(source / "hooks" / "hooks.json", '{"hooks": {}}\n')
    write_text(source / "hooks" / "README.md", "# Hooks\n")
    write_text(source / "scripts" / "hooks" / "check.js", "console.log('ok')\n")
    write_text(source / "scripts" / "lib" / "util.js", "export const x = 1;\n")
    write_text(source / "manifests" / "install.json", '{"components": []}\n')
    return source


def _vendor(source: Path, destination: Path, **kwargs: object):
    return vendor_ecc(
        source,
        destination,
        commit=PINNED_ECC_COMMIT,
        require_pinned_commit=False,
        **kwargs,
    )


def test_vendor_creates_a_verified_snapshot(ecc_source: Path, tmp_path: Path) -> None:
    destination = tmp_path / "vendor" / "ecc"

    result = _vendor(ecc_source, destination)

    assert result.created is True
    assert result.snapshot.commit == PINNED_ECC_COMMIT
    assert result.snapshot.license_name == ECC_LICENSE
    assert (destination / SNAPSHOT_FILENAME).is_file()
    assert (destination / "NOTICE").is_file()
    assert verify_snapshot(destination).commit == PINNED_ECC_COMMIT


def test_vendor_does_not_modify_the_source(ecc_source: Path, tmp_path: Path) -> None:
    agent = ecc_source / "agents" / "planner.md"
    before = hashlib.sha256(agent.read_bytes()).hexdigest()

    _vendor(ecc_source, tmp_path / "vendor" / "ecc")

    assert hashlib.sha256(agent.read_bytes()).hexdigest() == before


def test_vendor_is_idempotent_for_the_same_commit(ecc_source: Path, tmp_path: Path) -> None:
    destination = tmp_path / "vendor" / "ecc"
    first = _vendor(ecc_source, destination)

    second = _vendor(ecc_source, destination)

    assert first.created is True
    assert second.created is False
    assert second.snapshot.commit == first.snapshot.commit


def test_tampering_is_detected(ecc_source: Path, tmp_path: Path) -> None:
    destination = tmp_path / "vendor" / "ecc"
    _vendor(ecc_source, destination)
    with (destination / "agents" / "planner.md").open("a", encoding="utf-8") as handle:
        handle.write("tampered\n")

    with pytest.raises(IntegrityError) as caught:
        verify_snapshot(destination)
    assert caught.value.context["mismatches"]


def test_unexpected_extra_files_are_detected(ecc_source: Path, tmp_path: Path) -> None:
    destination = tmp_path / "vendor" / "ecc"
    _vendor(ecc_source, destination)
    write_text(destination / "agents" / "intruder.md", "---\nname: intruder\n---\n")

    with pytest.raises(IntegrityError) as caught:
        verify_snapshot(destination)
    assert "agents/intruder.md" in caught.value.context["unexpected_files"]


def test_missing_snapshot_metadata_is_reported(ecc_source: Path, tmp_path: Path) -> None:
    destination = tmp_path / "vendor" / "ecc"
    _vendor(ecc_source, destination)
    (destination / SNAPSHOT_FILENAME).unlink()

    with pytest.raises(SnapshotError, match="metadata is missing"):
        load_snapshot(destination)


def test_snapshot_path_traversal_is_rejected(ecc_source: Path, tmp_path: Path) -> None:
    destination = tmp_path / "vendor" / "ecc"
    _vendor(ecc_source, destination)
    metadata_path = destination / SNAPSHOT_FILENAME
    data = json.loads(metadata_path.read_text(encoding="utf-8"))
    data["files"]["../evil.md"] = {"sha256": "0" * 64, "size_bytes": 0}
    metadata_path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(SnapshotError, match="escapes"):
        load_snapshot(destination)


def test_conflicting_commit_requires_replace(ecc_source: Path, tmp_path: Path) -> None:
    destination = tmp_path / "vendor" / "ecc"
    _vendor(ecc_source, destination)

    with pytest.raises(SnapshotError, match="replace=True"):
        vendor_ecc(
            ecc_source,
            destination,
            commit="a" * 40,
            require_pinned_commit=False,
        )


def test_replace_keeps_a_backup(ecc_source: Path, tmp_path: Path) -> None:
    destination = tmp_path / "vendor" / "ecc"
    _vendor(ecc_source, destination)

    result = vendor_ecc(
        ecc_source,
        destination,
        commit="a" * 40,
        require_pinned_commit=False,
        replace=True,
    )

    assert result.created is True
    assert result.backup_dir is not None
    assert result.backup_dir.is_dir()
    assert (result.backup_dir / SNAPSHOT_FILENAME).is_file()
    assert load_snapshot(destination).commit == "a" * 40


def test_non_snapshot_destination_requires_replace(ecc_source: Path, tmp_path: Path) -> None:
    destination = tmp_path / "vendor" / "ecc"
    write_text(destination / "random.txt", "keep me\n")

    with pytest.raises(SnapshotError, match="replace=True"):
        _vendor(ecc_source, destination)

    result = _vendor(ecc_source, destination, replace=True)
    assert result.backup_dir is not None
    assert (result.backup_dir / "random.txt").is_file()


def test_unpinned_commit_is_rejected_by_default(ecc_source: Path, tmp_path: Path) -> None:
    with pytest.raises(SnapshotError, match="not the pinned"):
        vendor_ecc(ecc_source, tmp_path / "vendor" / "ecc", commit="b" * 40)


def test_missing_curated_skill_is_rejected(ecc_source: Path, tmp_path: Path) -> None:
    import shutil

    shutil.rmtree(ecc_source / "skills" / CURATED_SKILLS[0])

    with pytest.raises(SnapshotError, match="curated ECC skill"):
        _vendor(ecc_source, tmp_path / "vendor" / "ecc")
