"""CLI behavior tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from factory.cli import main


def _json_output(captured: str) -> object:
    return json.loads(captured)


def test_doctor_reports_ok(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["doctor", "--json"]) == 0
    payload = _json_output(capsys.readouterr().out)

    assert payload["ok"] is True
    names = {check["name"] for check in payload["checks"]}
    assert {"python", "ecc_snapshot", "beast_contracts", "schemas", "model_policy"} <= names


def test_ecc_list_returns_components(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["ecc", "list", "--json"]) == 0
    records = _json_output(capsys.readouterr().out)

    assert len(records) == 172
    assert all("id" in record for record in records)


def test_ecc_list_filters_by_kind(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["ecc", "list", "--kind", "skill", "--json"]) == 0
    records = _json_output(capsys.readouterr().out)

    assert len(records) == 12
    assert all(record["kind"] == "skill" for record in records)


def test_agent_dashboard_uses_configured_registry_and_model_policy(
    factory_project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main(
            [
                "--project-root",
                str(factory_project),
                "agents",
                "dashboard",
                "--json",
            ]
        )
        == 0
    )
    payload = _json_output(capsys.readouterr().out)

    assert payload["registered_agents"] == 0
    assert payload["ollama"]["configured_default"] == "qwen3:8b"
    assert payload["active_executions"] == []


def test_ecc_show_returns_metadata(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["ecc", "show", "ecc:agent:planner", "--json"]) == 0
    record = _json_output(capsys.readouterr().out)

    assert record["id"] == "ecc:agent:planner"
    assert record["status"] == "available"
    assert "metadata" in record


def test_ecc_show_unknown_component_fails(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["ecc", "show", "ecc:agent:absent", "--json"]) == 1
    payload = _json_output(capsys.readouterr().err)
    assert payload["ok"] is False


def test_beast_inspect_reports_tools(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["beast", "inspect", "--json"]) == 0
    payload = _json_output(capsys.readouterr().out)

    assert payload["ok"] is True
    assert {tool["name"] for tool in payload["tools"]} >= {"read_file", "write_file"}


def test_beast_launch_uses_the_integrated_cli(
    factory_project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: dict[str, object] = {}

    def run(**options: object) -> int:
        calls.update(options)
        return 0

    monkeypatch.setattr("beast.main.run", run)

    assert main(
        [
            "--project-root",
            str(factory_project),
            "beast",
            "launch",
            "--workspace",
            str(tmp_path),
            "--model",
            "qwen3:8b",
            "--auto",
            "Add a health endpoint.",
        ]
    ) == 0
    assert calls == {
        "workspace_path": tmp_path,
        "model_name": "qwen3:8b",
        "base_url": None,
        "list_models": False,
        "project_summary": False,
        "auto": "Add a health endpoint.",
        "debug": False,
    }


def test_config_validate_prints_resolved_config(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["config", "validate", "--json"]) == 0
    payload = _json_output(capsys.readouterr().out)

    assert payload["ok"] is True
    assert payload["config"]["model_policy"]["default_policy"] == "local_first"


def test_schemas_list_and_check(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["schemas", "list", "--json"]) == 0
    kinds = _json_output(capsys.readouterr().out)
    assert "task-envelope" in kinds

    assert main(["schemas", "check", "--json"]) == 0
    check = _json_output(capsys.readouterr().out)
    assert check == {"ok": True, "stale": []}


def test_schemas_validate_accepts_a_valid_payload(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = {
        "task_id": "task.one",
        "workflow_id": "workflow.one",
        "title": "Do it",
        "description": "Do the work.",
        "role": "coder",
        "created_at": "2026-01-01T12:00:00+00:00",
        "updated_at": "2026-01-01T12:00:00+00:00",
    }
    path = tmp_path / "task.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    assert main(["schemas", "validate", "task-envelope", str(path), "--json"]) == 0
    result = _json_output(capsys.readouterr().out)
    assert result["ok"] is True
    assert result["payload"]["status"] == "draft"


def test_schemas_validate_rejects_an_invalid_payload(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "task.json"
    path.write_text(json.dumps({"task_id": "task.one"}), encoding="utf-8")

    assert main(["schemas", "validate", "task-envelope", str(path), "--json"]) == 1
    result = _json_output(capsys.readouterr().err)
    assert result["error"] == "schema_validation_error"


def test_no_command_prints_help_and_fails(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert "usage:" in capsys.readouterr().out.lower()


def test_version_flag_exits() -> None:
    with pytest.raises(SystemExit) as caught:
        main(["--version"])
    assert caught.value.code == 0


def _write_workflow(path: Path, capabilities: list[str] | None = None) -> Path:
    payload = {
        "workflow_id": "wf.cli",
        "name": "CLI workflow",
        "description": "A workflow driven through the CLI.",
        "tasks": [
            {
                "task_id": "task.a",
                "title": "First task",
                "role": "coder",
                "description": "Do the first thing.",
                "capabilities": capabilities or ["filesystem.read"],
            },
            {
                "task_id": "task.b",
                "title": "Second task",
                "role": "reviewer",
                "description": "Do the second thing.",
                "depends_on": ["task.a"],
            },
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_workflow_create_run_show(
    factory_project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    definition = _write_workflow(tmp_path / "workflow.json")
    root = ["--project-root", str(factory_project)]

    assert main([*root, "workflow", "create", str(definition), "--json"]) == 0
    created = _json_output(capsys.readouterr().out)
    assert created["workflow_id"] == "wf.cli"
    assert created["status"] == "draft"
    assert len(created["tasks"]) == 2

    assert main([*root, "workflow", "run", "wf.cli", "--json"]) == 0
    report = _json_output(capsys.readouterr().out)
    assert report["status"] == "completed"
    assert report["executed"] == ["task.a", "task.b"]

    assert main([*root, "workflow", "show", "wf.cli", "--json"]) == 0
    shown = _json_output(capsys.readouterr().out)
    assert {task["status"] for task in shown["tasks"]} == {"completed"}

    assert main([*root, "workflow", "list", "--json"]) == 0
    workflows = _json_output(capsys.readouterr().out)
    assert [item["workflow_id"] for item in workflows] == ["wf.cli"]


def test_workflow_approval_flow_through_cli(
    factory_project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    definition = _write_workflow(
        tmp_path / "workflow.json", capabilities=["filesystem.write"]
    )
    root = ["--project-root", str(factory_project)]

    assert main([*root, "workflow", "create", str(definition), "--json"]) == 0
    created = _json_output(capsys.readouterr().out)
    assert created["status"] == "awaiting_approval"

    assert main([*root, "approvals", "list", "--json"]) == 0
    approvals = _json_output(capsys.readouterr().out)
    assert len(approvals) == 1
    assert approvals[0]["status"] == "pending"

    approval_id = approvals[0]["approval_id"]
    assert (
        main(
            [
                *root,
                "approvals",
                "decide",
                approval_id,
                "--approve",
                "--by",
                "tester",
                "--json",
            ]
        )
        == 0
    )
    decided = _json_output(capsys.readouterr().out)
    assert decided["status"] == "approved"

    assert main([*root, "workflow", "run", "wf.cli", "--json"]) == 0
    assert _json_output(capsys.readouterr().out)["status"] == "completed"


def test_workflow_recover_and_cancel(
    factory_project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    definition = _write_workflow(
        tmp_path / "workflow.json", capabilities=["filesystem.write"]
    )
    root = ["--project-root", str(factory_project)]
    assert main([*root, "workflow", "create", str(definition), "--json"]) == 0
    capsys.readouterr()

    assert main([*root, "workflow", "run", "wf.cli", "--json"]) == 2
    partial = _json_output(capsys.readouterr().out)
    assert partial["status"] == "awaiting_approval"

    assert main([*root, "workflow", "recover", "wf.cli", "--json"]) == 0
    recovered = _json_output(capsys.readouterr().out)
    assert recovered[0]["workflow_id"] == "wf.cli"

    assert main([*root, "workflow", "cancel", "wf.cli", "--reason", "stop", "--json"]) == 0
    cancelled = _json_output(capsys.readouterr().out)
    assert cancelled["status"] == "cancelled"


def test_sdlc_validate_accepts_dash_prefixed_command_arguments(
    factory_project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = ["--project-root", str(factory_project)]
    definition = _write_workflow(tmp_path / "workflow.json")
    assert main([*root, "workflow", "create", str(definition), "--json"]) == 0
    capsys.readouterr()

    assert (
        main(
            [
                *root,
                "sdlc",
                "validate",
                "wf.cli",
                "--target",
                str(tmp_path),
                "--json",
                "--command-json",
                json.dumps([sys.executable, "-c", "print('ok')"]),
            ]
        )
        == 0
    )
    payload = _json_output(capsys.readouterr().out)
    assert payload["result"]["exit_code"] == 0
    assert payload["result"]["stdout"].strip() == "ok"


def test_workflow_create_rejects_invalid_definition(
    factory_project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"workflow_id": "wf.bad"}), encoding="utf-8")

    assert (
        main(
            [
                "--project-root",
                str(factory_project),
                "workflow",
                "create",
                str(path),
                "--json",
            ]
        )
        == 1
    )
    payload = _json_output(capsys.readouterr().err)
    assert payload["error"] == "schema_validation_error"
