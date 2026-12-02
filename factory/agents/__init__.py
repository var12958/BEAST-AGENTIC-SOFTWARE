"""Agent composition: ECC catalog, prompts, handoffs, and model runtime."""

from __future__ import annotations

from factory.agents.handoff import build_handoff, read_handoffs
from factory.agents.prompt import (
    ExecutionProposal,
    FileAction,
    build_messages,
    parse_proposal,
)
from factory.agents.runtime import AgentRun, AgentRuntime

__all__ = [
    "AgentRun",
    "AgentRuntime",
    "ExecutionProposal",
    "FileAction",
    "build_handoff",
    "build_messages",
    "parse_proposal",
    "read_handoffs",
]
