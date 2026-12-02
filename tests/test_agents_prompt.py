"""Prompt construction and proposal parsing tests."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from factory.agents.prompt import build_messages, parse_proposal
from factory.errors import SchemaValidationError
from factory.schemas.components import AgentDefinition
from factory.schemas.enums import Capability, IsolationMode
from factory.schemas.handoff import HandoffEnvelope
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import TaskDefinition, WorkflowDefinition

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def _task(**overrides) -> TaskEnvelope:
    payload = {
        "task_id": "task.a",
        "workflow_id": "wf.test",
        "title": "Implement the parser",
        "description": "Add a strict parser and its tests.",
        "role": "coder",
        "status": "ready",
        "capabilities": ["filesystem.read", "filesystem.write"],
        "created_at": NOW.isoformat(),
        "updated_at": NOW.isoformat(),
    }
    payload.update(overrides)
    return TaskEnvelope.model_validate(payload)


def _workflow(**overrides) -> WorkflowDefinition:
    payload = {
        "workflow_id": "wf.test",
        "name": "Test workflow",
        "description": "A workflow for prompt tests.",
        "tasks": [
            {
                "task_id": "task.a",
                "title": "Implement the parser",
                "role": "coder",
                "description": "Add a strict parser and its tests.",
            }
        ],
    }
    payload.update(overrides)
    return WorkflowDefinition.model_validate(payload)


def _agent() -> AgentDefinition:
    return AgentDefinition(
        name="coder",
        description="Writes code.",
        role="coder",
        capabilities=(Capability.FILESYSTEM_READ, Capability.FILESYSTEM_WRITE),
        instructions="Make the smallest correct change.",
    )


def _handoff() -> HandoffEnvelope:
    return HandoffEnvelope.model_validate(
        {
            "handoff_id": "handoff-1",
            "workflow_id": "wf.test",
            "from_task_id": "task.z",
            "to_task_ids": ["task.a"],
            "from_role": "planner",
            "to_roles": ["coder"],
            "summary": "The plan is ready.",
            "context": {"changed_files": ["docs/plan.md"]},
            "created_at": NOW.isoformat(),
        }
    )


def test_messages_include_agent_task_and_handoff() -> None:
    messages = build_messages(
        _agent(), _task(), _workflow(), handoffs=(_handoff(),)
    )

    assert [item["role"] for item in messages] == ["system", "user"]
    system, user = messages[0]["content"], messages[1]["content"]
    assert "Make the smallest correct change." in system
    assert "filesystem.write" in system
    assert "Add a strict parser and its tests." in user
    assert "The plan is ready." in user
    assert "docs/plan.md" in user


def test_parse_plain_json_proposal() -> None:
    proposal = parse_proposal(
        '{"summary": "Wrote the parser.", "actions": [{"op": "write", '
        '"path": "src/parser.py", "content": "x = 1\\n"}], "notes": "ok"}'
    )

    assert proposal.summary == "Wrote the parser."
    assert len(proposal.actions) == 1
    assert proposal.actions[0].op == "write"
    assert proposal.actions[0].path == "src/parser.py"


def test_parse_fenced_json_with_surrounding_prose() -> None:
    text = (
        "Here is my plan.\n\n```json\n"
        '{"summary": "No change needed.", "actions": []}\n'
        "```\nDone."
    )
    proposal = parse_proposal(text)
    assert proposal.summary == "No change needed."
    assert proposal.actions == ()


def test_parse_ignores_extra_keys_and_derives_missing_summary() -> None:
    proposal = parse_proposal(
        '{"notes": "Reasoned about it.", "reasoning": "hidden", '
        '"actions": [{"op": "write", "path": "a.txt", "content": "x", '
        '"confidence": 0.9}]}'
    )
    assert proposal.summary == "Reasoned about it."
    assert len(proposal.actions) == 1


def test_parse_rejects_write_without_content() -> None:
    with pytest.raises(SchemaValidationError):
        parse_proposal(
            '{"summary": "x", "actions": [{"op": "write", "path": "a.txt"}]}'
        )


def test_parse_rejects_edit_without_old_text() -> None:
    with pytest.raises(SchemaValidationError):
        parse_proposal(
            '{"summary": "x", "actions": [{"op": "edit", "path": "a.txt", '
            '"new_text": "y"}]}'
        )


def test_parse_rejects_path_traversal() -> None:
    with pytest.raises(SchemaValidationError):
        parse_proposal(
            '{"summary": "x", "actions": [{"op": "write", '
            '"path": "../escape.txt", "content": "y"}]}'
        )


def test_parse_rejects_non_json_response() -> None:
    with pytest.raises(SchemaValidationError) as caught:
        parse_proposal("I have changed the file successfully.")
    assert "valid JSON" in caught.value.message


def test_parse_rejects_empty_response() -> None:
    with pytest.raises(SchemaValidationError):
        parse_proposal("   ")


def test_parse_rejects_unknown_operation() -> None:
    with pytest.raises(SchemaValidationError):
        parse_proposal(
            '{"summary": "x", "actions": [{"op": "delete", "path": "a.txt"}]}'
        )
