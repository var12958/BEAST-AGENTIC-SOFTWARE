"""Normalized component metadata derived from ECC Markdown assets."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, JsonValue

from factory.schemas.common import Identifier, LongText, ShortText, StrictModel
from factory.schemas.enums import Capability


class AgentDefinition(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    name: Identifier
    description: ShortText
    role: Identifier
    capabilities: tuple[Capability, ...] = ()
    instructions: LongText
    declared_tools: tuple[str, ...] = ()
    model: str | None = Field(default=None, max_length=255)
    source_component_id: Identifier | None = None
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class SkillMetadata(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    name: Identifier
    description: ShortText
    version: str | None = Field(default=None, max_length=64)
    license: str | None = Field(default=None, max_length=128)
    capabilities: tuple[Capability, ...] = ()
    tags: tuple[str, ...] = ()
    source_component_id: Identifier | None = None
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class CommandMetadata(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    name: Identifier
    description: ShortText
    capabilities: tuple[Capability, ...] = ()
    allowed_tools: tuple[str, ...] = ()
    argument_hint: str | None = Field(default=None, max_length=512)
    source_component_id: Identifier | None = None
    metadata: dict[str, JsonValue] = Field(default_factory=dict)
