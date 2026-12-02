"""Append-only execution event envelope."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field, JsonValue

from factory.schemas.common import Identifier, StrictModel
from factory.schemas.enums import EventType


class ExecutionEvent(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    event_id: Identifier
    workflow_id: Identifier
    task_id: Identifier | None = None
    sequence: int = Field(ge=0)
    event_type: EventType
    timestamp: AwareDatetime
    payload: dict[str, JsonValue] = Field(default_factory=dict)
