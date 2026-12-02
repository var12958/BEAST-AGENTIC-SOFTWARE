"""ECC agent and skill resolution tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from factory.ecc.agents import AgentCatalog
from factory.ecc.registry import EccRegistry
from factory.errors import ComponentNotFoundError
from factory.schemas.enums import Capability

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REAL_ECC = PROJECT_ROOT / "vendor" / "everything-claude-code"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _snapshot(tmp_path: Path) -> Path:
    root = tmp_path / "ecc"
    _write(
        root / "agents" / "coder.md",
        "---\n"
        "name: coder\n"
        "description: Writes implementation code.\n"
        'tools: ["Read", "Write", "Edit"]\n'
        "model: opus\n"
        "---\n\n"
        "You are a careful coder. Make the smallest correct change.\n",
    )
    _write(
        root / "agents" / "code-reviewer.md",
        "---\n"
        "name: code-reviewer\n"
        "description: Reviews code for defects.\n"
        'tools: ["Read", "Grep"]\n'
        "---\n\n"
        "Review the change and report concrete defects.\n",
    )
    _write(
        root / "skills" / "testing" / "SKILL.md",
        "---\n"
        "name: testing\n"
        "description: How to write focused tests.\n"
        "---\n\n"
        "Write one behavior per test.\n",
    )
    return root


def test_catalog_resolves_agents_and_aliases(tmp_path: Path) -> None:
    registry = EccRegistry.discover(_snapshot(tmp_path))
    catalog = AgentCatalog.from_registry(registry)

    assert set(catalog.agents) == {"coder", "code-reviewer"}
    assert catalog.resolve("coder").name == "coder"
    assert catalog.resolve("reviewer").name == "code-reviewer"
    assert catalog.resolve("code-reviewer").name == "code-reviewer"


def test_catalog_keeps_instructions_and_declared_model(tmp_path: Path) -> None:
    catalog = AgentCatalog.from_registry(EccRegistry.discover(_snapshot(tmp_path)))
    coder = catalog.resolve("coder")

    assert "smallest correct change" in coder.instructions
    assert coder.model == "opus"
    assert coder.source_component_id == "ecc:agent:coder"
    assert Capability.FILESYSTEM_READ in coder.capabilities
    assert Capability.FILESYSTEM_WRITE in coder.capabilities


def test_catalog_loads_skill_body(tmp_path: Path) -> None:
    catalog = AgentCatalog.from_registry(EccRegistry.discover(_snapshot(tmp_path)))
    skill = catalog.skill("testing")

    assert skill.metadata.name == "testing"
    assert "one behavior per test" in skill.instructions


def test_catalog_selects_requested_skill(tmp_path: Path) -> None:
    catalog = AgentCatalog.from_registry(EccRegistry.discover(_snapshot(tmp_path)))
    coder = catalog.resolve("coder")

    selected = catalog.select_skills(coder, ["testing"])
    assert [item.name for item in selected] == ["testing"]


def test_catalog_rejects_unknown_role(tmp_path: Path) -> None:
    catalog = AgentCatalog.from_registry(EccRegistry.discover(_snapshot(tmp_path)))
    with pytest.raises(ComponentNotFoundError) as caught:
        catalog.resolve("astronaut")
    assert caught.value.code == "component_not_found"


def test_catalog_rejects_unknown_requested_skill(tmp_path: Path) -> None:
    catalog = AgentCatalog.from_registry(EccRegistry.discover(_snapshot(tmp_path)))
    with pytest.raises(ComponentNotFoundError):
        catalog.select_skills(catalog.resolve("coder"), ["missing"])


@pytest.mark.skipif(not REAL_ECC.is_dir(), reason="real ECC snapshot is absent")
def test_real_snapshot_resolves_common_roles() -> None:
    catalog = AgentCatalog.from_registry(EccRegistry.discover(REAL_ECC))

    assert len(catalog.agents) >= 20
    assert catalog.resolve("planner").name == "planner"
    assert catalog.resolve("reviewer").name == "code-reviewer"
    assert catalog.resolve("coder").name == "tdd-guide"
    assert "planning" in catalog.resolve("planner").instructions.lower()
