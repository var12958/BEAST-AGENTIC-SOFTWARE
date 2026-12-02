"""YAML frontmatter parsing for ECC Markdown components."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

import yaml

from factory.errors import ComponentParseError

MAX_COMPONENT_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """A Markdown component split into frontmatter and body."""

    path: Path
    metadata: Mapping[str, Any]
    body: str
    has_frontmatter: bool
    sha256: str
    size_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "has_frontmatter": self.has_frontmatter,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "metadata": dict(self.metadata),
        }


def parse_markdown_text(text: str, *, source: str = "<text>") -> ParsedDocument:
    """Parse frontmatter from text without touching the filesystem."""
    if text.startswith("﻿"):
        text = text[1:]
    lines = text.splitlines(keepends=True)
    metadata: dict[str, Any] = {}
    body = text
    has_frontmatter = False

    if lines and lines[0].strip() == "---":
        closing = None
        for index in range(1, len(lines)):
            if lines[index].strip() == "---":
                closing = index
                break
        if closing is None:
            raise ComponentParseError(
                "Frontmatter block is not terminated.",
                context={"source": source},
            )
        yaml_text = "".join(lines[1:closing])
        try:
            loaded = yaml.safe_load(yaml_text)
        except yaml.YAMLError as exc:
            raise ComponentParseError(
                "Frontmatter is not valid YAML.",
                context={"source": source},
                cause=exc,
            ) from exc
        if loaded is None:
            metadata = {}
        elif isinstance(loaded, dict):
            metadata = loaded
        else:
            raise ComponentParseError(
                "Frontmatter must be a YAML mapping.",
                context={"source": source, "type": type(loaded).__name__},
            )
        body = "".join(lines[closing + 1 :])
        has_frontmatter = True

    encoded = text.encode("utf-8")
    return ParsedDocument(
        path=Path(source),
        metadata=MappingProxyType(metadata),
        body=body,
        has_frontmatter=has_frontmatter,
        sha256=hashlib.sha256(encoded).hexdigest(),
        size_bytes=len(encoded),
    )


def parse_component_file(path: Path | str) -> ParsedDocument:
    """Read and parse one component file, failing loudly on malformed input."""
    selected = Path(path)
    try:
        size = selected.stat().st_size
    except OSError as exc:
        raise ComponentParseError(
            "Component file could not be inspected.",
            context={"path": str(selected)},
            cause=exc,
        ) from exc
    if size > MAX_COMPONENT_BYTES:
        raise ComponentParseError(
            "Component file exceeds the supported size.",
            context={"path": str(selected), "size_bytes": size, "limit": MAX_COMPONENT_BYTES},
        )

    try:
        raw = selected.read_bytes()
    except OSError as exc:
        raise ComponentParseError(
            "Component file could not be read.",
            context={"path": str(selected)},
            cause=exc,
        ) from exc

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ComponentParseError(
            "Component file is not valid UTF-8.",
            context={"path": str(selected)},
            cause=exc,
        ) from exc

    parsed = parse_markdown_text(text, source=str(selected))
    return ParsedDocument(
        path=selected,
        metadata=parsed.metadata,
        body=parsed.body,
        has_frontmatter=parsed.has_frontmatter,
        sha256=hashlib.sha256(raw).hexdigest(),
        size_bytes=len(raw),
    )
