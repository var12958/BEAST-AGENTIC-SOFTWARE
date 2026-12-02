"""Read-only BEAST adapter and contract tests."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from factory.errors import (
    BeastIntegrationError,
    ContractViolationError,
)
from factory.integrations.beast.adapter import (
    BeastAdapter,
    DenyAllApprover,
    NoopCommandRunner,
)
from factory.integrations.beast.contracts import (
    BeastContracts,
    ContractCheck,
    load_beast_modules,
    verify_contracts,
)
from tests.conftest import REAL_BEAST


def test_real_beast_satisfies_contracts() -> None:
    contracts = verify_contracts(REAL_BEAST)

    assert contracts.ok is True
    assert contracts.version == "0.1.0"
    assert contracts.commit is not None
    assert contracts.failures == ()


def test_adapter_health_lists_standard_tools() -> None:
    adapter = BeastAdapter.inspect(REAL_BEAST)
    health = adapter.health()

    assert health.ok is True
    names = {tool.name for tool in health.tools}
    assert {"read_file", "write_file", "edit_file", "run_command"} <= names
    permissions = {tool.name: tool.permission for tool in health.tools}
    assert permissions["read_file"] == "read"
    assert permissions["write_file"] == "write"
    assert permissions["run_command"] == "execute"


def test_deny_all_approver_records_and_refuses() -> None:
    approver = DenyAllApprover()
    request = object()

    assert asyncio.run(approver.approve(request)) is False
    assert approver.requests == [request]


def test_noop_command_runner_fails_closed() -> None:
    with pytest.raises(BeastIntegrationError, match="disabled"):
        asyncio.run(NoopCommandRunner().run("echo hi", timeout=1.0))


def test_missing_beast_source_is_reported(tmp_path: Path) -> None:
    with pytest.raises(BeastIntegrationError, match="does not contain the beast package"):
        verify_contracts(tmp_path)


def test_import_from_wrong_source_is_a_contract_violation(tmp_path: Path) -> None:
    verify_contracts(REAL_BEAST)  # ensure the real package is already imported
    (tmp_path / "beast").mkdir()
    (tmp_path / "beast" / "__init__.py").write_text("__version__ = '0.0.0'\n", encoding="utf-8")

    with pytest.raises(ContractViolationError, match="does not come from"):
        load_beast_modules(tmp_path)


def test_failed_contracts_raise_with_details() -> None:
    contracts = BeastContracts(
        source=Path("C:/fake/BEAST"),
        version="0.1.0",
        commit=None,
        branch=None,
        checks=(
            ContractCheck("Agent.__init__", False, "client, model", "missing client"),
        ),
    )

    assert contracts.ok is False
    with pytest.raises(ContractViolationError) as caught:
        contracts.assert_ok()
    assert caught.value.context["failures"][0]["name"] == "Agent.__init__"
