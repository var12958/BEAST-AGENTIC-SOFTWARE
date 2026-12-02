"""Resolve vendored ECC agents and skills into runtime definitions.

The registry in :mod:`factory.ecc.registry` only records metadata. This module
reads the component body so an agent's instructions can be used as a system
prompt, and it applies a small, explicit role alias table so workflow roles such
as ``coder`` and ``reviewer`` map onto real ECC agents.

Nothing here chooses a model. ECC frontmatter often names a Claude model; that
value is preserved for inspection but the factory's per-role model policy is the
only routing authority.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Iterable, Mapping, Sequence

from factory.ecc.frontmatter import parse_component_file
from factory.ecc.models import ComponentKind, ComponentRecord
from factory.ecc.registry import EccRegistry
from factory.errors import ComponentError, ComponentNotFoundError, ComponentParseError
from factory.schemas.components import AgentDefinition, SkillMetadata
from factory.schemas.enums import Capability

#: Workflow roles are intentionally broader than ECC agent names. Every alias
#: points at a real component; an unknown role is an error, not a guess.
DEFAULT_ROLE_ALIASES: Mapping[str, str] = MappingProxyType(
    {
        "coder": "tdd-guide",
        "developer": "tdd-guide",
        "implementer": "tdd-guide",
        "tester": "tdd-guide",
        "reviewer": "code-reviewer",
        "code_reviewer": "code-reviewer",
        "security_reviewer": "security-reviewer",
        "documentation": "doc-updater",
        "docs": "docs-lookup",
        "planner": "planner",
        "architect": "architect",
        "e2e": "e2e-runner",
    }
)


@dataclass(frozen=True, slots=True)
class LoadedSkill:
    """A skill's normalized metadata plus the Markdown body."""

    metadata: SkillMetadata
    instructions: str
    relative_path: str

    @property
    def name(self) -> str:
        return self.metadata.name


@dataclass(frozen=True, slots=True)
class AgentCatalog:
    """Immutable map of role/agent names to resolved ECC definitions."""

    root: Path
    agents: Mapping[str, AgentDefinition]
    skills: Mapping[str, LoadedSkill]
    aliases: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "agents", MappingProxyType(dict(self.agents)))
        object.__setattr__(self, "skills", MappingProxyType(dict(self.skills)))
        object.__setattr__(self, "aliases", MappingProxyType(dict(self.aliases)))

    # ------------------------------------------------------------------ loading

    @classmethod
    def from_registry(
        cls,
        registry: EccRegistry,
        *,
        aliases: Mapping[str, str] | None = None,
    ) -> "AgentCatalog":
        agents: dict[str, AgentDefinition] = {}
        skills: dict[str, LoadedSkill] = {}

        for record in registry.by_kind(ComponentKind.AGENT):
            definition = _load_agent(registry.root, record)
            key = _normalize(definition.name)
            if key in agents:
                raise ComponentError(
                    "Two ECC agents normalize to the same name.",
                    context={
                        "name": definition.name,
                        "paths": [
                            agents[key].metadata.get("path", ""),
                            record.relative_path,
                        ],
                    },
                )
            agents[key] = definition

        for record in registry.by_kind(ComponentKind.SKILL):
            loaded = _load_skill(registry.root, record)
            skills[_normalize(loaded.name)] = loaded

        return cls(
            root=registry.root,
            agents=agents,
            skills=skills,
            aliases=aliases or DEFAULT_ROLE_ALIASES,
        )

    # ------------------------------------------------------------------ queries

    def resolve(self, role: str) -> AgentDefinition:
        """Resolve a workflow role to an ECC agent, or raise."""
        key = _normalize(role)
        if key in self.agents:
            return self.agents[key]
        alias = self.aliases.get(key)
        if alias is not None and _normalize(alias) in self.agents:
            return self.agents[_normalize(alias)]
        for agent in self.agents.values():
            if _normalize(agent.role) == key:
                return agent
        raise ComponentNotFoundError(
            "No ECC agent matches this role.",
            context={"role": role, "available": sorted(self.agents)},
        )

    def skill(self, name: str) -> LoadedSkill:
        key = _normalize(name)
        if key in self.skills:
            return self.skills[key]
        raise ComponentNotFoundError(
            "No ECC skill matches this name.",
            context={"name": name, "available": sorted(self.skills)},
        )

    def select_skills(
        self,
        agent: AgentDefinition,
        requested: Sequence[str] = (),
        *,
        limit: int = 3,
    ) -> tuple[LoadedSkill, ...]:
        """Return requested skills, or a small capability-matched set.

        The automatic selection is deterministic and conservative: a skill must
        share a name token with the agent and declare no capability the agent
        does not already hold. Requested skills are returned exactly as named
        and an unknown name is an error.
        """
        if requested:
            return tuple(self.skill(name) for name in requested)

        tokens = set(_tokens(agent.name)) | set(_tokens(agent.role))
        allowed = set(agent.capabilities)
        selected: list[LoadedSkill] = []
        for skill in sorted(self.skills.values(), key=lambda item: item.name):
            if not set(_tokens(skill.name)) & tokens:
                continue
            if not set(skill.metadata.capabilities) <= allowed:
                continue
            selected.append(skill)
            if len(selected) >= limit:
                break
        return tuple(selected)

    def summary(self) -> tuple[dict[str, str], ...]:
        """A prompt-safe list of agent names and descriptions."""
        return tuple(
            {"name": agent.name, "description": agent.description}
            for agent in sorted(self.agents.values(), key=lambda item: item.name)
        )


def _load_agent(root: Path, record: ComponentRecord) -> AgentDefinition:
    document = _parse(root, record)
    metadata = document.metadata
    name = _string(metadata.get("name")) or record.name
    description = (record.description or _first_line(document.body) or name)[:500]
    role = _string(metadata.get("role")) or name
    declared_model = _string(metadata.get("model"))
    return AgentDefinition(
        name=_identifier(name, record),
        description=description or name,
        role=_identifier(role, record),
        capabilities=_capabilities(record.capabilities),
        instructions=(document.body.strip() or description or name)[:100_000],
        declared_tools=record.declared_tools,
        model=declared_model[:255] if declared_model else None,
        source_component_id=record.id,
        metadata={
            "path": record.relative_path,
            "ecc_status": record.status.value,
            "compatibility": record.compatibility.value,
            "issues": list(record.issues),
            "has_frontmatter": document.has_frontmatter,
        },
    )


def _load_skill(root: Path, record: ComponentRecord) -> LoadedSkill:
    document = _parse(root, record)
    metadata = document.metadata
    name = _string(metadata.get("name")) or record.name
    description = (record.description or _first_line(document.body) or name)[:500]
    tags = _string_tuple(metadata.get("tags"))
    return LoadedSkill(
        metadata=SkillMetadata(
            name=_identifier(name, record),
            description=description or name,
            version=_optional_string(metadata.get("version"), 64),
            license=_optional_string(metadata.get("license"), 128),
            capabilities=_capabilities(record.capabilities),
            tags=tags,
            source_component_id=record.id,
            metadata={
                "path": record.relative_path,
                "ecc_status": record.status.value,
                "issues": list(record.issues),
            },
        ),
        instructions=document.body.strip(),
        relative_path=record.relative_path,
    )


def _parse(root: Path, record: ComponentRecord):
    path = root / record.relative_path
    try:
        return parse_component_file(path)
    except ComponentParseError:
        raise
    except OSError as exc:
        raise ComponentParseError(
            "ECC component could not be read.",
            context={"path": str(path)},
            cause=exc,
        ) from exc


def _capabilities(values: Iterable[str]) -> tuple[Capability, ...]:
    result: list[Capability] = []
    for value in values:
        try:
            capability = Capability(value)
        except ValueError:
            continue
        if capability not in result:
            result.append(capability)
    return tuple(result)


def _identifier(value: str, record: ComponentRecord) -> str:
    cleaned = value.strip().replace(" ", "-").replace("_", "-")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"component-{record.name}"
    return cleaned[:128]


def _string(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _optional_string(value: object, limit: int) -> str | None:
    text = _string(value)
    return text[:limit] if text else None


def _string_tuple(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        items: Iterable[object] = value.split(",")
    elif isinstance(value, (list, tuple)):
        items = value
    else:
        return ()
    result: list[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in result:
            result.append(text)
    return tuple(result)


def _first_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped:
            return stripped
    return ""


def _normalize(value: str) -> str:
    return "-".join(_tokens(value))


def _tokens(value: str) -> tuple[str, ...]:
    text = value.strip().lower()
    for separator in ("_", " ", ".", ":", "/", "\\"):
        text = text.replace(separator, "-")
    return tuple(part for part in text.split("-") if part)


__all__ = ["AgentCatalog", "DEFAULT_ROLE_ALIASES", "LoadedSkill"]
