"""Integration checks for the unified Factory and BEAST packages."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Mapping, Sequence

import httpx

from beast.ollama.client import OllamaClient
from beast.ollama.connection import default_base_url, probe
from factory.agents.runtime import AgentRuntime
from factory.config import ModelPolicy, ModelRoleConfig, load_config
from factory.cli import _beast_orchestrator
from factory.ecc.agents import AgentCatalog
from factory.ecc.registry import EccRegistry
from factory.integrations.beast.adapter import BeastAdapter
from factory.integrations.beast.autonomous import (
    BeastAutonomousExecutor,
    _handoff_context,
)
from factory.integrations.beast.contracts import load_beast_modules, verify_contracts
from factory.integrations.beast.executor import BeastExecutor
from factory.errors import ModelUnavailableError
from factory.models.client import MockModelClient, ModelClient, ModelResponse
from factory.models.ollama import OllamaModelClient
from factory.models.router import ModelRouter
from factory.schemas.task import TaskEnvelope
from factory.schemas.handoff import HandoffEnvelope
from factory.schemas.workflow import WorkflowDefinition
from factory.storage import Database, FactoryStore

_NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
_PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _task() -> TaskEnvelope:
    return TaskEnvelope.model_validate(
        {
            "task_id": "task.integration",
            "workflow_id": "wf.integration",
            "title": "Write an integrated file",
            "description": "Create a file using the integrated BEAST tools.",
            "role": "coder",
            "status": "ready",
            "capabilities": ["filesystem.read", "filesystem.write"],
            "workspace": {
                "workspace_id": "ws.integration",
                "isolation": "shared",
            },
            "attempt": 1,
            "created_at": _NOW.isoformat(),
            "updated_at": _NOW.isoformat(),
        }
    )


def _workflow() -> WorkflowDefinition:
    return WorkflowDefinition.model_validate(
        {
            "workflow_id": "wf.integration",
            "name": "Integrated execution",
            "description": "Exercise Factory execution through BEAST.",
            "tasks": [
                {
                    "task_id": "task.integration",
                    "title": "Write an integrated file",
                    "role": "coder",
                    "description": "Create a file using the integrated BEAST tools.",
                }
            ],
        }
    )


def test_factory_loads_the_integrated_beast_package() -> None:
    contracts = verify_contracts()
    health = BeastAdapter.inspect().health()

    assert contracts.ok
    assert contracts.source.is_relative_to(_PROJECT_ROOT)
    assert health.ok
    assert {"read_file", "write_file", "edit_file"} <= {
        tool.name for tool in health.tools
    }


def test_beast_model_discovery_uses_ollama_transport() -> None:
    payload = json.loads(
        (_PROJECT_ROOT / "tests" / "beast" / "data" / "tags_real.json").read_text(
            encoding="utf-8"
        )
    )
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json=payload)
    )

    async def discover() -> list:
        async with OllamaClient(transport=transport) as client:
            return await client.list_models()

    models = asyncio.run(discover())

    assert any(model.name == "qwen3:8b" for model in models)
    assert any(model.name.endswith(":cloud") and model.is_cloud for model in models)


def test_ollama_connection_failure_is_reported_without_raising() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    status = asyncio.run(
        probe(transport=httpx.MockTransport(fail))
    )

    assert status.is_running is False
    assert status.failure == "connect"
    assert "Could not reach" in (status.error or "")


def test_factory_and_beast_share_ollama_endpoint_precedence(
    monkeypatch,
) -> None:
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11435")
    monkeypatch.setenv("BEAST_OLLAMA_URL", "http://127.0.0.1:11436")

    assert OllamaModelClient().base_url == "http://127.0.0.1:11435"
    assert default_base_url() == "http://127.0.0.1:11435"


def test_factory_invokes_beast_tools_in_its_workspace(tmp_path: Path) -> None:
    policy = ModelPolicy(
        default_policy="local_first",
        roles={
            "default": ModelRoleConfig(
                role="default", provider="ollama", model="coder:8b"
            ),
            "coder": ModelRoleConfig(
                role="coder", provider="ollama", model="coder:8b"
            ),
        },
    )
    model = MockModelClient(
        {
            "coder:8b": json.dumps(
                {
                    "summary": "Created the integrated file.",
                    "actions": [
                        {
                            "op": "write",
                            "path": "output/integrated.txt",
                            "content": "written by BEAST\n",
                        }
                    ],
                }
            )
        }
    )
    executor = BeastExecutor(
        AgentRuntime(ModelRouter(policy, model)),
        tmp_path,
    )

    result = asyncio.run(executor.execute(_task(), _workflow()))

    assert result.status.value == "succeeded"
    assert (tmp_path / "output" / "integrated.txt").read_text(encoding="utf-8") == (
        "written by BEAST\n"
    )
    assert result.changed_files == ("output/integrated.txt",)


def test_factory_model_router_uses_configured_fallback() -> None:
    class FallbackClient(ModelClient):
        async def complete(
            self,
            model: str,
            messages: Sequence[Mapping[str, str]],
            *,
            timeout: float = 300.0,
        ) -> ModelResponse:
            if model == "missing:8b":
                raise ModelUnavailableError("Model is unavailable.")
            return ModelResponse("ok", model, self.name)

    policy = ModelPolicy(
        default_policy="local_first",
        roles={
            "default": ModelRoleConfig(
                role="default", provider="ollama", model="missing:8b"
            ),
            "coder": ModelRoleConfig(
                role="coder",
                provider="ollama",
                model="missing:8b",
                fallbacks=("available:8b",),
            ),
        },
    )

    result = asyncio.run(
        ModelRouter(policy, FallbackClient()).complete("coder", [])
    )

    assert result.response.model == "available:8b"
    assert result.usage.fallback_used is True


def test_beast_role_routing_allows_only_configured_cloud_models() -> None:
    policy = ModelPolicy(
        default_policy="local_first",
        roles={
            "default": ModelRoleConfig(
                role="default", provider="ollama", model="local:8b"
            ),
            "coder": ModelRoleConfig(
                role="coder",
                provider="ollama",
                model="kimi:cloud",
                allow_cloud=True,
            ),
        },
    )

    class AvailableModels:
        async def list_models(self) -> list[SimpleNamespace]:
            return [SimpleNamespace(name="kimi:cloud", is_cloud=True, supports_tools=True)]

    executor = object.__new__(BeastAutonomousExecutor)
    executor.model_policy = policy
    executor.model_candidates = ()
    executor.allow_cloud = False

    selected = asyncio.run(executor._select_model(AvailableModels(), _task()))

    assert selected == ("kimi:cloud", True)


def test_factory_agent_instructions_reach_beast_agent_context() -> None:
    catalog = AgentCatalog.from_registry(
        EccRegistry.discover(_PROJECT_ROOT / "vendor" / "everything-claude-code")
    )
    executor = object.__new__(BeastAutonomousExecutor)
    executor.catalog = catalog

    role_context, agent_name, _ = executor._agent_context(_task())
    instructions = catalog.resolve("coder").instructions[:12_000]
    autonomous_system = load_beast_modules()["beast.core.autonomy"].AUTONOMOUS_SYSTEM
    system_prompt = autonomous_system + "\n\nFactory-selected ECC agent:\n" + role_context

    assert agent_name == catalog.resolve("coder").name
    assert instructions in role_context
    assert instructions in system_prompt


def test_factory_handoff_context_is_forwarded_to_beast() -> None:
    handoff = HandoffEnvelope.model_validate(
        {
            "handoff_id": "handoff.integration",
            "workflow_id": "wf.integration",
            "from_task_id": "task.plan",
            "to_task_ids": ["task.integration"],
            "from_role": "planner",
            "to_roles": ["coder"],
            "summary": "Keep the API backward compatible.",
            "context": {"files_to_preserve": ["src/api.py"]},
            "created_at": _NOW.isoformat(),
        }
    )

    context = _handoff_context((handoff,))

    assert "Keep the API backward compatible." in context
    assert "src/api.py" in context


def test_integrated_configuration_has_no_external_beast_path(
    factory_project: Path,
) -> None:
    config = load_config(factory_project)

    assert not (factory_project / "BEAST").exists()
    assert "beast_source" not in config.to_dict()


def test_factory_workflow_selects_the_integrated_autonomous_executor(
    tmp_path: Path,
) -> None:
    store = FactoryStore(Database(tmp_path / "factory.db"))
    store.initialize()
    config = load_config()

    orchestrator = _beast_orchestrator(store, config, str(tmp_path))

    assert isinstance(orchestrator.executor, BeastAutonomousExecutor)
    assert orchestrator.executor.model_policy is config.model_policy
    assert orchestrator.executor._modules is None
