"""Versioned factory schemas and schema registry."""

from __future__ import annotations

from typing import Any, Mapping

from pydantic import BaseModel

from factory.schemas.approval import ApprovalRequest
from factory.schemas.common import SCHEMA_VERSION, SchemaValidationError, validate_payload
from factory.schemas.components import AgentDefinition, CommandMetadata, SkillMetadata
from factory.schemas.events import ExecutionEvent
from factory.schemas.handoff import HandoffEnvelope
from factory.schemas.result import Artifact, ErrorInfo, ResultEnvelope, ValidationOutcome
from factory.schemas.task import TaskEnvelope, WorkspaceSpec
from factory.schemas.workflow import TaskDefinition, WorkflowDefinition
SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "agent-definition": AgentDefinition,
    "skill-metadata": SkillMetadata,
    "command-metadata": CommandMetadata,
    "task-envelope": TaskEnvelope,
    "result-envelope": ResultEnvelope,
    "handoff-envelope": HandoffEnvelope,
    "approval-request": ApprovalRequest,
    "execution-event": ExecutionEvent,
    "workflow-definition": WorkflowDefinition,
}


def model_for(kind: str) -> type[BaseModel]:
    try:
        return SCHEMA_MODELS[kind]
    except KeyError as exc:
        raise SchemaValidationError(
            "Unknown schema kind.", context={"kind": kind, "known": sorted(SCHEMA_MODELS)}
        ) from exc


def validate_document(kind: str, payload: Mapping[str, Any]) -> BaseModel:
    return validate_payload(kind, payload, model_for(kind))


JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"


def json_schema(kind: str) -> dict[str, Any]:
    document = model_for(kind).model_json_schema()
    return {"$schema": JSON_SCHEMA_DIALECT, **document}


__all__ = [
    "AgentDefinition",
    "ApprovalRequest",
    "Artifact",
    "CommandMetadata",
    "ErrorInfo",
    "ExecutionEvent",
    "HandoffEnvelope",
    "JSON_SCHEMA_DIALECT",
    "ResultEnvelope",
    "SCHEMA_MODELS",
    "SCHEMA_VERSION",
    "SkillMetadata",
    "TaskDefinition",
    "TaskEnvelope",
    "ValidationOutcome",
    "WorkflowDefinition",
    "WorkspaceSpec",
    "json_schema",
    "model_for",
    "validate_document",
    "validate_payload",
]
