"""Frontmatter parsing tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from factory.ecc.frontmatter import parse_component_file, parse_markdown_text
from factory.errors import ComponentParseError


def test_parses_simple_frontmatter() -> None:
    document = parse_markdown_text(
        "---\nname: planner\ndescription: Plans work\ntools: [Read, Grep]\n---\n\n# Body\n",
        source="planner.md",
    )

    assert document.has_frontmatter is True
    assert document.metadata["name"] == "planner"
    assert document.metadata["tools"] == ["Read", "Grep"]
    assert document.body.startswith("\n# Body")


def test_parses_folded_scalar() -> None:
    document = parse_markdown_text(
        "---\ndescription: >\n  A long description\n  over two lines.\n---\nbody\n",
        source="folded.md",
    )

    assert document.metadata["description"] == "A long description over two lines.\n"


def test_document_without_frontmatter_is_returned_intact() -> None:
    document = parse_markdown_text("# Heading\n\nText\n", source="plain.md")

    assert document.has_frontmatter is False
    assert document.metadata == {}
    assert document.body == "# Heading\n\nText\n"


def test_empty_frontmatter_is_allowed() -> None:
    document = parse_markdown_text("---\n---\nbody\n", source="empty.md")

    assert document.has_frontmatter is True
    assert document.metadata == {}
    assert document.body == "body\n"


def test_unterminated_frontmatter_is_rejected() -> None:
    with pytest.raises(ComponentParseError, match="not terminated"):
        parse_markdown_text("---\nname: broken\n", source="broken.md")


def test_invalid_yaml_is_rejected() -> None:
    with pytest.raises(ComponentParseError, match="not valid YAML"):
        parse_markdown_text("---\ndescription: [unclosed\n---\nbody\n", source="bad.md")


def test_non_mapping_frontmatter_is_rejected() -> None:
    with pytest.raises(ComponentParseError, match="YAML mapping"):
        parse_markdown_text("---\n- one\n- two\n---\nbody\n", source="list.md")


def test_file_hash_matches_bytes(tmp_path: Path) -> None:
    path = tmp_path / "agent.md"
    raw = b"---\nname: agent\n---\nbody\n"
    path.write_bytes(raw)

    document = parse_component_file(path)

    import hashlib

    assert document.sha256 == hashlib.sha256(raw).hexdigest()
    assert document.size_bytes == len(raw)


def test_missing_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(ComponentParseError, match="inspected"):
        parse_component_file(tmp_path / "absent.md")
