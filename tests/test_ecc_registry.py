"""ECC component discovery tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from factory.ecc.models import ComponentKind, ComponentStatus, Compatibility
from factory.ecc.registry import EccRegistry
from factory.errors import ComponentNotFoundError, SnapshotError
from tests.conftest import REAL_ECC, write_text


@pytest.fixture
def ecc_tree(tmp_path: Path) -> Path:
    root = tmp_path / "ecc"
    write_text(
        root / "agents" / "planner.md",
        "---\nname: planner\ndescription: Plans work\ntools: [Read, Grep]\n---\n\nBody\n",
    )
    write_text(
        root / "agents" / "docs-lookup.md",
        "---\nname: docs-lookup\ndescription: Looks up docs\n"
        "tools: [Read, mcp__context7__resolve-library-id]\n---\n\nBody\n",
    )
    write_text(root / "agents" / "broken.md", "---\nname: broken\n")
    write_text(
        root / "commands" / "plan.md",
        "---\ndescription: Plan a feature\nallowed-tools: Read, Write\n---\n\n# Plan\n",
    )
    write_text(root / "commands" / "bare.md", "# Bare Command\n\nNo frontmatter.\n")
    write_text(
        root / "skills" / "tdd-workflow" / "SKILL.md",
        "---\nname: tdd-workflow\ndescription: Test-first workflow\n---\n\n# TDD\n",
    )
    write_text(root / "rules" / "README.md", "# Rules\n")
    write_text(root / "rules" / "common" / "testing.md", "# Testing Rules\n\n- Do tests.\n")
    write_text(
        root / "hooks" / "hooks.json",
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "node scripts/hooks/check.js",
                                }
                            ],
                        }
                    ]
                }
            }
        ),
    )
    write_text(root / "scripts" / "hooks" / "check.js", "console.log('ok')\n")
    write_text(root / "manifests" / "install.json", json.dumps({"components": []}))
    return root


def test_discovers_all_component_kinds(ecc_tree: Path) -> None:
    registry = EccRegistry.discover(ecc_tree)
    summary = registry.summary()

    assert summary.total == 10
    assert summary.by_kind == {
        "agent": 3,
        "command": 2,
        "skill": 1,
        "rule": 1,
        "hook": 1,
        "hook_script": 1,
        "manifest": 1,
    }


def test_ids_and_statuses(ecc_tree: Path) -> None:
    registry = EccRegistry.discover(ecc_tree)

    planner = registry.get("ecc:agent:planner")
    assert planner.status is ComponentStatus.AVAILABLE
    assert planner.compatibility is Compatibility.FULL
    assert planner.capabilities == ("filesystem.read",)

    docs = registry.get("ecc:agent:docs-lookup")
    assert docs.status is ComponentStatus.DEGRADED
    assert docs.compatibility is Compatibility.PARTIAL
    assert "mcp__context7__resolve-library-id" in docs.issues[0]

    broken = registry.get("ecc:agent:broken")
    assert broken.status is ComponentStatus.UNAVAILABLE
    assert broken.compatibility is Compatibility.NONE
    assert broken.issues

    bare = registry.get("ecc:command:bare")
    assert bare.status is ComponentStatus.DEGRADED
    assert "missing frontmatter" in bare.issues
    assert bare.description == "Bare Command"

    command = registry.get("ecc:command:plan")
    assert command.declared_tools == ("Read", "Write")
    assert command.capabilities == ("filesystem.read", "filesystem.write")


def test_rules_readme_is_not_registered(ecc_tree: Path) -> None:
    registry = EccRegistry.discover(ecc_tree)

    assert registry.get("ecc:rule:common.testing").description == "Testing Rules"
    with pytest.raises(ComponentNotFoundError):
        registry.get("ecc:rule:README")


def test_hook_dependencies_are_resolved(ecc_tree: Path) -> None:
    registry = EccRegistry.discover(ecc_tree)
    hook = registry.get("ecc:hook:hooks")

    assert hook.dependencies == ("ecc:hook-script:check",)
    assert hook.metadata["events"] == ["PreToolUse"]


def test_hook_script_and_manifest_records(ecc_tree: Path) -> None:
    registry = EccRegistry.discover(ecc_tree)

    script = registry.get("ecc:hook-script:check")
    assert script.kind is ComponentKind.HOOK_SCRIPT
    assert script.status is ComponentStatus.AVAILABLE

    manifest = registry.get("ecc:manifest:install")
    assert manifest.kind is ComponentKind.MANIFEST


def test_search_and_by_kind(ecc_tree: Path) -> None:
    registry = EccRegistry.discover(ecc_tree)

    assert [record.id for record in registry.search("planner")] == [
        "ecc:agent:planner",
    ]
    assert len(registry.by_kind(ComponentKind.COMMAND)) == 2
    assert registry.search("") == registry.components


def test_missing_root_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(SnapshotError, match="does not exist"):
        EccRegistry.discover(tmp_path / "absent")


def test_real_snapshot_counts() -> None:
    registry = EccRegistry.discover(REAL_ECC, verify=True)
    summary = registry.summary()

    assert summary.total == 172
    assert summary.by_kind["agent"] == 25
    assert summary.by_kind["command"] == 57
    assert summary.by_kind["skill"] == 12
    assert summary.by_kind["rule"] == 49
    assert summary.by_kind["hook"] == 1
    assert summary.by_kind["hook_script"] == 25


def test_every_real_agent_has_a_description_and_source_file() -> None:
    registry = EccRegistry.discover(REAL_ECC, verify=True)

    for record in registry.by_kind(ComponentKind.AGENT):
        assert record.description
        assert (REAL_ECC / record.relative_path).is_file()
