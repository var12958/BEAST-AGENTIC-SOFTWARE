"""Handoff envelope passed between agent roles."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field, JsonValue, model_validator

from factory.schemas.common import Identifier, LongText, ShortText, StrictModel
from factory.schemas.result import Artifact


class HandoffEnvelope(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    handoff_id: Identifier
    workflow_id: Identifier
    from_task_id: Identifier
    to_task_ids: tuple[Identifier, ...] = Field(min_length=1)
    from_role: Identifier
    to_roles: tuple[Identifier, ...] = Field(min_length=1)
    summary: LongText
    context: dict[str, JsonValue] = Field(default_factory=dict)
    artifacts: tuple[Artifact, ...] = ()
    created_at: AwareDatetime

    @model_validator(mode="after")
    def _validate_handoff(self) -> "HandoffEnvelope":
        if len(set(self.to_task_ids)) != len(self.to_task_ids):
            raise ValueError("to_task_ids must not contain duplicates")
        if self.from_task_id in self.to_task_ids:
            raise ValueError("a task cannot hand off to itself")
        if len(set(self.to_roles)) != len(self.to_roles):
            raise ValueError("to_roles must not contain duplicates")
        return self
