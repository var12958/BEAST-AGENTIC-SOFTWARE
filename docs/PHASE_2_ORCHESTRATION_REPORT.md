# Phase 2 — Persistent Orchestration Report

**Status:** PASS (Phase 2 acceptance criteria met; real AI execution is explicitly out of scope)
**Date:** 2026-11-28
**Scope:** SQLite persistence, task/workflow state machine, fail-closed approvals, deterministic DAG scheduling, sequential orchestration, append-only events, crash recovery, CLI control surface, tests.
**Approval gates triggered:** None. No original ECC or BEAST source was modified. No destructive operation, no network call, no cloud model, no Git mutation.

---

## 1. Recovery starting point

The interrupted session left Phase 2 source present but unverified. Recovery found:

- `factory/storage/{schema,database,store}.py` present and compiling.
- `factory/domain/{transitions,policy,scheduler,executor,orchestrator}.py` present and compiling.
- `tests/test_transitions.py`, `test_scheduler.py`, `test_policy.py` present.
- `tests/test_storage.py`, `test_orchestrator.py`, `test_recovery.py` **missing**.
- 1 failing scheduler test (`RUNNING` tasks were reported as `waiting`).
- No database file or runtime state directory existed.

Full recovery detail is in `docs/CONTINUATION_RECOVERY_REPORT.md`. No file was recreated wholesale; defects were repaired in place.

---

## 2. What was delivered / verified

### 2.1 SQLite storage (`factory/storage/`)

- `Database` opens short-lived connections with `foreign_keys = ON`, WAL journaling, `synchronous = NORMAL`, and a 30 s busy timeout.
- `transaction()` uses `BEGIN IMMEDIATE`, commits on success, rolls back on any exception.
- Schema version is stored in `schema_meta`; newer or older versions are rejected with `StorageError` (no silent migration).
- Tables: `workflows`, `tasks`, `results`, `approvals`, `events`.
- Foreign keys on tasks/results/approvals → workflow, results/approvals/events → task, events → workflow.
- Unique constraints: task id, workflow id, `(task_id, attempt)` results, event id, `(workflow_id, sequence)`.
- `events_append_only_update` and `events_append_only_delete` triggers abort `UPDATE`/`DELETE` with `RAISE(ABORT, 'events are append-only')`.
- Optimistic concurrency: tasks carry a `version` column; updates require `expected_version`, workflow status updates optionally require `expected_status`.
- Payloads are validated Pydantic envelopes serialized as canonical JSON and re-validated on read.

### 2.2 Store facade (`factory/storage/store.py`)

Verified public operations:

- workflows: `insert_workflow`, `update_workflow_status`, `get_workflow`, `list_workflows`
- tasks: `insert_task`, `update_task`, `get_task`, `list_tasks`
- results: `save_result`, `get_result`, `list_results`
- approvals: `insert_approval`, `get_approval`, `list_approvals` (workflow/task/status filters), `decide_approval`, `expire_approval`
- events: `append_event` (monotonic per-workflow sequence), `list_events` (with `after_sequence`)
- transaction passthrough via `FactoryStore.transaction()`

Error behavior is explicit: duplicate records, missing rows, version conflicts, non-pending decisions, invalid stored JSON, and FK violations all raise `StorageError`. Pagination is not implemented and is not claimed.

### 2.3 State machine (`factory/domain/transitions.py`)

- Explicit task transition table including retry (`RUNNING → READY`) and failure/block/cancel paths.
- Terminal states (`completed`, `failed`, `blocked`, `cancelled`) have no outgoing transitions, so a completed task cannot be restarted.
- Workflow transitions: `draft → awaiting_approval|running|cancelled`, `awaiting_approval → running|failed|cancelled`, `running → completed|failed|cancelled`; terminal workflows are frozen.
- Repair made during recovery: `READY → FAILED` is now legal so an exhausted attempt budget can be recorded instead of raising an illegal-transition error.
- All persisted status changes flow through `transition_task`; the orchestrator has no direct status writes.

### 2.4 Approval policy (`factory/domain/policy.py`)

- Default auto-approved capability set is exactly `filesystem.read`.
- Every other capability (write, shell, tests, git read/branch/commit/merge, network, dependency install) requires a persisted approval.
- Denied or expired approvals block the task; pending approvals keep it gated; an agent cannot grant itself a capability.
- Approval kinds map network/dependency/merge to dedicated kinds; all others use `capability`.
- Approvals expire only when an explicit `expires_at` is present; expiry is persisted and emits an event.

### 2.5 DAG scheduler (`factory/domain/scheduler.py`)

- Deterministic ordering by workflow topological order, then task id.
- `max_parallel` bounds the number of ready tasks; Phase 2 still executes them sequentially.
- Dependencies must be `completed`; failed/blocked/cancelled/missing dependencies block the dependent with a machine reason.
- Running/validating tasks consume a slot and are **not** reported as waiting (fixed during recovery).
- Empty workflows and empty plans are handled without error.
- `workflow_outcome` only decides once every task is terminal.

### 2.6 Orchestrator (`factory/domain/orchestrator.py`)

Verified paths:

- workflow creation, task creation from definitions, dependency persistence, approval request creation in the same transaction;
- `draft → running` or `draft → awaiting_approval` reconciliation;
- sequential execution through a `TaskExecutor` protocol;
- result contract validation (task id and attempt must match);
- success → `validating` → `completed` / `reviewing` / `awaiting_merge`;
- retryable failure → `ready` with bounded attempts; exhausted budget → `failed`;
- validation failures and missing/skipped required validations → `failed`;
- executor exception → recorded `executor_error` result and `failed` task;
- blocked/cancelled executor results map to the matching task state;
- human review (`submit_review`) and merge (`submit_merge`) gates;
- cancellation of all open tasks and the workflow;
- fail-fast cancellation of remaining tasks;
- approval decisions, denial, expiry, and workflow finalization;
- `run_workflow` stall detection and `max_steps` safety bound;
- recovery of interrupted `running`/`validating` tasks;
- `recover_all` skipping terminal workflows.

The orchestrator is the sole writer of persisted task/workflow transitions. It never calls the transition table bypass path and never claims real AI execution.

### 2.7 Dry-run executor (`factory/domain/executor.py`)

`DryRunExecutor` is explicitly named and labelled: it returns a deterministic success result with `metadata.dry_run = true` and makes no repository changes, no model calls, and no command execution. It exists to exercise the control plane.

### 2.8 CLI control surface (`factory/cli.py`)

Added (previously absent):

```
asf workflow create <definition.json>
asf workflow list | show <id> | run <id> [--max-steps N]
asf workflow cancel <id> --reason ... | recover [<id>]
asf workflow review <task_id> --approve|--reject --by ...
asf workflow merge  <task_id> --merged|--rejected --by ...
asf approvals list [--workflow-id] [--task-id] [--status]
asf approvals decide <approval_id> --approve|--deny --by ...
```

State lives under `config.paths.state` (`state/factory.db` by default), which is git-ignored.

---

## 3. Verification evidence

All commands were executed in this environment. No result is projected.

### Factory suite

```
python -m pytest tests
242 tests collected
242 passed
```

### Coverage (statement + branch)

```
TOTAL  2868 stmts  271 miss  804 branch  141 partial  87%
```

Key modules:

| Module | Coverage |
|---|---|
| `domain/orchestrator.py` | 95% |
| `domain/scheduler.py` | 96% |
| `domain/transitions.py` | 96% |
| `domain/policy.py` | 93% |
| `storage/store.py` | 91% |
| `storage/database.py` | 89% |
| `cli.py` | 75% |

### BEAST regression

```
python -m pytest tests -q --junitxml=...
exit=0  tests=576  failures=0  errors=0  skipped=2
```

Matches the Phase 0 baseline. No BEAST changes.

### Repository integrity

- ECC `git status --porcelain` → only the two pre-existing untracked research artifacts. HEAD `fce4513` unchanged.
- BEAST `git status --porcelain` → only the three pre-existing untracked entries. HEAD `f4bc059` unchanged.
- Factory root remains not a Git repository; nothing was committed or pushed.

---

## 4. Defects found and repaired during recovery

| Defect | Repair |
|---|---|
| `plan()` reported `running`/`validating` tasks as `waiting` | executing statuses are now excluded; test expectations corrected |
| `READY → FAILED` was illegal although the orchestrator used it for an exhausted attempt budget | transition added; regression test covers the guard |
| `events` had no foreign key to workflow/task | FKs added; storage tests prove missing-workflow events are rejected |
| `tests/test_storage.py` missing | created, 23 tests |
| `tests/test_orchestrator.py` missing | created, 38 tests |
| `tests/test_recovery.py` missing | created, 11 tests |
| No CLI access to persisted workflows | `workflow` and `approvals` command groups added with 5 tests |

---

## 5. Phase 2 acceptance criteria

| Criterion | Result |
|---|---|
| SQLite persistence works | PASS — schema, CRUD, round-trip, WAL, FK, transactions |
| Database integrity constraints work | PASS — PK/unique/FK/version tests |
| State transitions are enforced | PASS — valid/invalid/terminal/retry tests |
| DAG dependencies work | PASS — ordering, failed/missing dependency blocking, cycle rejection via schema |
| Approval policy is fail-closed | PASS — only `filesystem.read` auto-approved; deny/expire block |
| Sequential task execution works | PASS — one task at a time, bounded by `max_parallel` |
| Events are append-only | PASS — triggers abort update/delete; sequence monotonic |
| Recovery works | PASS — interrupted attempts requeued or failed; no auto-execution |
| Retries are bounded | PASS — attempt budget enforced; retryable flag respected |
| Cancellation works | PASS — task + workflow cancellation, idempotent |
| Tests pass | PASS — 242/242 |
| No Phase 1 regressions | PASS — full suite green; BEAST 576/0/2 |

---

## 6. Known limitations (explicit, not hidden)

1. **No real AI execution.** Phase 2 ships only `DryRunExecutor`. No model was called. Real execution starts in Phase 3.
2. **No parallel execution.** `max_parallel` limits ready selection, but tasks are executed one at a time by design.
3. **No OS-level sandbox.** Capability approvals and path validation are policy controls, not process isolation.
4. **No schema migration engine.** Version mismatch is rejected; an explicit migration must be written when the schema changes.
5. **No pagination.** Store list methods return all matching rows; acceptable for the current scale, not for large histories.
6. **Event task FK is strict.** Events that reference a task must reference an existing task; workflow-level events use `task_id = NULL`.
7. **`max_steps` raises instead of pausing.** Hitting the bound is treated as an error, not a checkpoint.
8. **Approval expiry requires an explicit `expires_at`.** The orchestrator does not invent expiry deadlines.
9. **Factory is not a Git repository.** No version-control checkpoint exists; reports and files on disk are the record.

---

## 7. Readiness for Phase 3

Phase 2 provides the durable control plane Phase 3 needs: persisted workflows/tasks/approvals/results/events, a frozen state machine, fail-closed approvals, deterministic scheduling, recovery, and a CLI. Phase 3 can now add an ECC-aware agent runtime and a BEAST-backed executor behind the existing `TaskExecutor` protocol without changing persistence semantics.

No approval gate is currently blocking progress.
