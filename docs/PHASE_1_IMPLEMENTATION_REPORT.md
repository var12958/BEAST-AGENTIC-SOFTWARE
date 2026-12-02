# Phase 1 — Implementation Report

> Historical report from 2026-11-28. Its external BEAST source setting is no
> longer active; see the current [integration plan](UNIFIED_INTEGRATION_PLAN.md).

**Status:** PASS (with documented caveats)
**Date:** 2026-11-28
**Scope:** Foundation — project structure, configuration, logging, errors, ECC vendoring/registry, read-only BEAST adapter, versioned schemas, tests.
**Approval gates triggered:** None. No original ECC or BEAST source was modified, no destructive operation was performed, and nothing was committed or pushed.

---

## 1. Objective

Build the non-negotiable foundation for the Agentic Software Factory without rewriting BEAST, without executing ECC Markdown as if it were code, and without weakening the fail-closed security posture. Phase 1 deliberately stops before persistence, scheduling, and orchestration (Phase 2).

---

## 2. What was delivered

### 2.1 Project structure

```
Agentic-Software-Factory/
├── pyproject.toml                 # package, deps, CLI entry point, coverage config
├── README.md                      # Phase 1 status and Windows quick-start
├── .gitignore
├── config/
│   ├── factory.toml               # strict factory configuration
│   └── models.toml                # local-first per-role model policy
├── factory/
│   ├── __init__.py                # version 0.1.0
│   ├── __main__.py                # python -m factory
│   ├── cli.py                     # doctor / ecc / beast / config / schemas
│   ├── config.py                  # strict TOML loader + env overrides
│   ├── errors.py                  # structured error hierarchy
│   ├── logging.py                 # JSON logging + secret redaction
│   ├── ecc/
│   │   ├── __init__.py
│   │   ├── frontmatter.py         # YAML frontmatter parser
│   │   ├── models.py              # component kinds/status/capabilities
│   │   ├── registry.py            # ECC component discovery
│   │   ├── snapshot.py            # SHA-256 snapshot manifest + integrity
│   │   └── vendor.py              # pinned, read-only vendoring
│   ├── integrations/
│   │   ├── __init__.py
│   │   └── beast/
│   │       ├── __init__.py
│   │       ├── contracts.py       # signature + provenance verification
│   │       └── adapter.py         # read-only inspection/health
│   └── schemas/
│       ├── __init__.py            # model registry + JSON Schema export
│       ├── common.py              # strict base model, path/id validation
│       ├── enums.py               # capability, task, workflow, approval enums
│       ├── task.py
│       ├── result.py
│       ├── workflow.py
│       ├── handoff.py
│       ├── approval.py
│       ├── events.py
│       └── components.py
├── schemas/                       # 9 generated JSON Schema (2020-12) files
├── scripts/
│   ├── vendor_ecc.py              # vendoring CLI
│   └── generate_schemas.py        # generate / --check schema files
├── tests/                         # 93 tests
└── vendor/everything-claude-code/ # pinned, read-only ECC snapshot
```

No empty directories were created. Framework additions are limited to `pydantic` and `PyYAML` (both declared; no transitive orchestration/web framework).

### 2.2 Configuration and security baseline

- Strict TOML loading via stdlib `tomllib`; unknown sections and unknown keys are rejected.
- Environment overrides: `FACTORY_CONFIG`, `FACTORY_LOG_LEVEL`, `FACTORY_MAX_WORKERS`, `FACTORY_ECC_SNAPSHOT`, `FACTORY_BEAST_SOURCE`, `FACTORY_STATE_DIR`, `FACTORY_WORKSPACES_DIR`, `FACTORY_MODELS`.
- Validation at load time for log level, worker counts, paths, role coverage, timeouts, and fallbacks.
- A model whose name ends in `:cloud` is rejected unless the same role sets `allow_cloud = true`. Local-first is the only accepted policy; no implicit local→cloud switching path exists.
- Seven roles (`default`, `planner`, `architect`, `coder`, `reviewer`, `security_reviewer`, `documentation`) all resolve to local Ollama `qwen3:8b` with local fallbacks.
- Structured JSON logging with recursive redaction of keys matching secret patterns and redaction of token/API-key shapes in message text.
- Typed error hierarchy with stable machine codes and sanitized context; no exception is silently swallowed.

### 2.3 ECC vendoring and registry

- Vendored snapshot at commit `fce4513d58dc723177045dd7c3a3568d5c016407` (branch/remote captured in `SNAPSHOT.json`), 225 files.
- Included: LICENSE, README, `agents/`, `commands/`, curated `skills/` (12 selected skills), `rules/`, hook configuration and hook scripts, and manifests.
- `NOTICE` preserves MIT terms and upstream attribution; `SNAPSHOT.json` records commit, counts, curated skill list, and an exact per-file SHA-256 manifest.
- `verify_snapshot()` checks symlinks, missing files, size/digest drift, and unexpected files.
- Existing intact snapshots are reused. Replacement moves the previous snapshot to a timestamped backup and requires `--replace`; nothing is deleted.
- Snapshot import uses `sys.dont_write_bytecode = True`, so importing BEAST does not write `__pycache__` into its source tree.
- Registry discovers **172 components**: 25 agents, 57 commands, 12 skills, 49 rules, 1 hook configuration, 25 hook scripts, 3 manifests. 150 are `available`, 22 are `degraded` (unknown/unmapped tools or missing optional metadata), 0 are dropped.

### 2.4 Read-only BEAST adapter

- `verify_contracts()` confirms:
  - imported `beast` package provenance matches the configured source;
  - version `0.1.0` and git commit are readable;
  - exact constructor and method signatures for `Agent`, `AutonomousRunner`, `TaskPlanner`, `ValidationEngine`, `OllamaClient`, `ToolRegistry.default`, `Agent.run`, `AutonomousRunner.run`, `ValidationEngine.validate`;
  - required dataclass fields on `ToolContext`, `Workspace`, `ChangeTracker`.
- Health inspection builds a temporary `Workspace`, a `ToolContext` with `DenyAllApprover`, and the default registry. It performs **no model call and no command execution**.
- Reported tools (6): `edit_file:write`, `list_files:read`, `read_file:read`, `run_command:execute`, `search_files:read`, `write_file:write`.
- `NoopCommandRunner` raises on every invocation; `DenyAllApprover` refuses every request and records it. Both are fail-closed defaults for later phases.
- BEAST source tree was not modified. Its only working-tree entries remain the pre-existing untracked `Recording 2026-11-20 084817.mp4`, `example2/`, and `scripts/_check_example2.py`.

### 2.5 Versioned schemas

Nine envelope schemas at `schema_version = "1.0"`, each also exported as a JSON Schema 2020-12 document under `schemas/`:

| Schema | Enforcement highlights |
|---|---|
| `task-envelope` | timestamps ordered, attempts ≤ max, duplicate capabilities rejected, path-safe workspace |
| `result-envelope` | failure requires error, success forbids error, relative changed paths, digest format |
| `workflow-definition` | unique task IDs, known/acyclic dependencies, topological order |
| `handoff-envelope` | unique targets, no self-handoff |
| `approval-request` | fail-closed `pending` default, decision-consistency, expiry ordering |
| `execution-event` | monotonic sequence field, typed payload |
| `agent-definition` / `skill-metadata` / `command-metadata` | strict component metadata |

All models use `extra="forbid"`, frozen instances, whitespace-stripped strings, and sanitized validation errors. Path fields reject absolute paths, backslashes, and `..` traversal.

### 2.6 CLI

`asf` / `python -m factory` provides:

- `doctor [--json]` — Python, ECC snapshot, BEAST contracts/health, schema freshness, model policy.
- `ecc list [--kind] [--json]`, `ecc show <id> [--json]`.
- `beast inspect [--json]`.
- `config validate [--json]`.
- `schemas list|check|validate [--json]`.

---

## 3. Verification evidence

All commands were actually executed in this environment. No results are projected or fabricated.

### Factory tests

```
python -m pytest tests -q
93 passed
```

### Coverage (statement + branch)

```
python -m pytest tests -q --cov=factory --cov-report=term-missing --cov-branch
TOTAL  1832 stmts  213 miss  530 branch  114 partial  84%
```

Project-wide coverage is **84%**, above the 80% floor. Per-module gaps remain and are listed in §5.

### BEAST regression

```
python -m pytest tests -q --junitxml=...
exit=0   tests=576   failures=0   errors=0   skipped=2
```

This matches the Phase 0 baseline (574 passed, 2 skipped; 576 total). No BEAST regressions.

### CLI smoke checks

- `doctor --json` → `ok: true`
  - Python `3.14.7`
  - ECC snapshot `fce4513…`, 225 files, 172 components (150 available / 22 degraded)
  - BEAST `0.1.0`, commit `f4bc059…`, 0 contract failures, 6 tools
  - schemas 9 kinds, 0 stale
  - model policy `local_first`, 7 roles, 0 cloud opt-ins
- `schemas check --json` → `{"ok": true, "stale": []}`
- `ecc list --json` → 172 records with the kind distribution in §2.3.

### Repository integrity

- ECC `git status --porcelain` → only the two pre-existing untracked research artifacts (`ECC_RESEARCH_REPORT.zip`, `ECC_RESEARCH_REPORT/`). HEAD unchanged at `fce4513d58dc723177045dd7c3a3568d5c016407`.
- BEAST `git status --porcelain` → only the three pre-existing untracked entries. HEAD unchanged at `f4bc059`.
- The factory project root is **not** a Git repository; nothing was committed, pushed, staged, or initialized.

---

## 4. Phase 1 acceptance criteria

| Criterion | Result |
|---|---|
| ECC vendored correctly at pinned commit | PASS — `fce4513`, 225 files, verified manifest |
| Original ECC untouched | PASS — status/HEAD unchanged |
| Read-only BEAST adapter inspects components | PASS — contracts + health, 6 tools |
| Registry discovers components | PASS — 172 components, none dropped |
| Schemas validate valid and invalid payloads | PASS — 9 models + JSON Schema freshness check |
| Configuration works and fails closed | PASS — strict loader, cloud opt-in, env overrides |
| Unit tests pass | PASS — 93/93 |
| No BEAST regressions | PASS — 576 tests, 0 failures |
| Phase 1 report created | PASS — this document |

---

## 5. Caveats and known limitations

1. **No OS-level sandbox.** BEAST's approval and path checks are policy controls, not process isolation. Phase 1 performs no writes or command execution at all; later phases must keep this limitation explicit.
2. **ECC is data, not execution.** Phase 1 parses frontmatter, tools, and hook dependencies. It does not execute ECC hooks, commands, or skills. Any later execution must map tools to the capability model and pass through approvals.
3. **ECC hook dependencies remain unmapped.** Hook scripts are discovered but not executed; the ECC hooks validator still requires `ajv`, which was not installed (dependency installation was not authorized in Phase 0/1).
4. **Per-module coverage gaps.** Overall coverage is 84%, but `cli` (69%), `schemas/handoff.py` (59%), `schemas/approval.py` (70%), `ecc/snapshot.py` (76%), and `__main__` (0%) are below 80% individually. These are exercised indirectly; Phase 2 will add focused tests as these modules gain behavior.
5. **Curated skills only.** Twelve skills were vendored by design rather than all ECC skills, to keep the snapshot reviewable. The list is recorded in `SNAPSHOT.json`.
6. **No persistence, scheduler, or orchestrator yet.** Phase 1 intentionally implements none of these; the task/workflow/event/approval schemas are the contract Phase 2 will build against.
7. **Model runtime not exercised.** Phase 1 validates policy and contracts; it does not call Ollama. Model calls begin only when the Phase 2+ execution path is ready.

---

## 6. Deviations from the approved plan

None material. Phase 1 stayed inside the approved defaults:

- pinned ECC vendoring (no second clone, no source modification);
- read-only BEAST adapter (no BEAST source changes);
- per-role local-first models with explicit cloud opt-in;
- sequential execution posture (nothing parallel was introduced);
- fail-closed approvals (deny-all approver and no-op runner are the only execution defaults).

---

## 7. Approval-gate status

| Gate | Triggered? |
|---|---|
| Original ECC modification | No |
| BEAST source modification | No |
| Destructive operation | No — replacement path backs up rather than deletes |
| Dependency/network operation requiring consent | No — no packages installed, no network calls |
| External cloud model use | No — all roles remain local |
| Sensitive Git operation | No — no commit/push/branch changes |
| Material architecture change | No |
| Potential user-data overwrite | No |

---

## 8. Phase 2 readiness

Phase 1 provides everything Phase 2 needs: stable schemas, strict configuration, structured errors/logging, a verified BEAST contract surface, and a fail-closed execution posture.

Phase 2 will add, on top of this foundation:

- SQLite persistence (stdlib `sqlite3`) for runs, tasks, events, approvals, artifacts;
- the explicit task state machine and legal-transition enforcement;
- a dependency-aware DAG scheduler with bounded retries;
- orchestrator execution against the read-only BEAST adapter;
- an append-only event store and crash-recovery reconciliation;
- focused tests for persistence, transitions, scheduling, and recovery.

No Phase 2 work was started before this report was written, and no approval gate is currently blocking progress.
