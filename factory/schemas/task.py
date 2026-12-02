"""Task envelope: the durable unit of scheduled work."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field, JsonValue, model_validator

from factory.schemas.common import Identifier, LongText, RelativePath, ShortText, StrictModel
from factory.schemas.enums import Capability, IsolationMode, TaskStatus


class WorkspaceSpec(StrictModel):
    workspace_id: Identifier
    path: RelativePath | None = None
    isolation: IsolationMode = IsolationMode.SHARED
    branch: str | None = Field(default=None, max_length=255)


class TaskEnvelope(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    task_id: Identifier
    workflow_id: Identifier
    title: ShortText
    description: LongText
    role: Identifier
    status: TaskStatus = TaskStatus.DRAFT
    depends_on: tuple[Identifier, ...] = ()
    capabilities: tuple[Capability, ...] = ()
    model_role: Identifier | None = None
    workspace: WorkspaceSpec | None = None
    max_attempts: int = Field(default=3, ge=1, le=10)
    attempt: int = Field(default=0, ge=0)
    timeout_seconds: float = Field(default=1800.0, gt=0, le=86_400)
    created_at: AwareDatetime
    updated_at: AwareDatetime
    metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_task(self) -> "TaskEnvelope":
        if self.updated_at < self.created_at:
            raise ValueError("updated_at must not precede created_at")
        if self.attempt > self.max_attempts:
            raise ValueError("attempt must not exceed max_attempts")
        if len(set(self.capabilities)) != len(self.capabilities):
            raise ValueError("capabilities must not contain duplicates")
        return self
