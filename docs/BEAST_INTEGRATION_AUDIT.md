# BEAST Integration Audit

> Historical audit of the external-source adapter. That architecture is
> superseded by the integrated package described in
> [UNIFIED_INTEGRATION_PLAN.md](UNIFIED_INTEGRATION_PLAN.md); no separate BEAST
> checkout is needed to install or run the product.

**Date:** 2026-11-28
**BEAST snapshot audited:** `C:\Users\Varun\Desktop\BEAST` at `f4bc059`
**Status:** Source audit complete. No BEAST code modified. No adapter implemented.

---

## 1. Verdict

BEAST is a strong **execution substrate** and a weak **SDLC control plane**.

Reuse it in-process for:

- Ollama model access and streaming chat,
- the THINK -> ACT -> OBSERVE tool loop,
- native tool definitions and tool execution,
- project detection, indexing, context retrieval, and symbol/dependency analysis,
- syntax checks and project-specific test/build/lint validation,
- change tracking, diffs, rollback, and read-only Git inspection,
- approval callbacks,
- bounded autonomous execution as an **inner loop** for one implementation task.

Do **not** use it as:

- the durable run/task store,
- the phase scheduler,
- the approval/gate queue,
- the worktree/merge manager,
- the multi-agent message bus,
- a headless service API.

Those are factory responsibilities.

---

## 2. Verified component contracts

### 2.1 `Agent` — single role/tool loop

**Source:** `beast/core/agent.py:126`

```python
class Agent:
    def __init__(
        self,
        client: ChatStreamer,
        model: str,
        *,
        system_prompt: str | None = None,
        options: Mapping[str, Any] | None = None,
        tools: ToolRegistry | None = None,
        max_iterations: int = MAX_ITERATIONS,   # 12
        context_provider: ContextProvider | None = None,
    ) -> None: ...

    async def run(self, prompt: str) -> AsyncIterator[AgentEvent]: ...
```

**Properties:** `model`, `conversation`, `tools`, `context_provider`; `reset()` clears history but keeps configuration.

**Integration use:** the factory can construct one `Agent` per role step, with a compiled ECC role prompt, a policy-wrapped `ToolRegistry`, and an optional context provider. This is the recommended executor for read-only planning and review roles.

**Constraints:**

- `MAX_ITERATIONS = 12`; a role that needs more tool turns must raise it deliberately.
- The default system prompt changes depending on whether tools are supplied.
- Conversation state is per-instance and not persisted by BEAST.

### 2.2 `AutonomousRunner` — bounded inner autonomous loop

**Source:** `beast/core/autonomy.py:293`

```python
class AutonomousRunner:
    def __init__(
        self,
        client: object,
        model: str,
        *,
        workspace: Workspace,
        approver: Approver,
        intelligence: ProjectIntelligence | None = None,
        tracker: ChangeTracker | None = None,
        limits: AutonomyLimits | None = None,
        planner: TaskPlanner | None = None,
        command_runner: CommandRunner | None = None,
        agent_factory: AgentFactory | None = None,
        context_provider: ContextProvider | None = None,
        supports_tools: bool | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None: ...

    async def run(
        self, request: str, *, context: str = ""
    ) -> AsyncIterator[AgentEvent]: ...
```

**Also exposed:** `changes`, `limits`, `finished`, `request_stop()`.

**What it does internally:**

1. asks `TaskPlanner` for a plan,
2. creates a `TaskManager` from the plan,
3. executes one task at a time with a fresh `Agent`,
4. validates the task's changed files with `ValidationEngine`,
5. feeds failures back for bounded debugging,
6. optionally revises the unfinished plan,
7. yields typed events and a final `RunSummary`.

**Integration use:** wrap one `AutonomousRunner.run()` call as the executor for a factory implementation task inside a worktree. The factory keeps the outer state, gates, persistence, and merge decision.

**Constraints:**

- One run is scoped to one request and one workspace.
- `TaskManager` is in memory; nothing survives process exit.
- The runner creates its own `ToolContext` and `ToolRegistry` unless an `agent_factory` supplies a different `Agent`. Validation commands still use the runner's internally created `ToolContext`.
- Approval is required for writes and every validation command.
- There is no pause/resume or external task injection mid-run; `request_stop()` is cooperative.

### 2.3 `AutonomyLimits` — bounded execution policy

**Source:** `beast/core/autonomy.py:150`

| Limit | Default | Environment override |
|---|---|---|
| `max_tasks` | 12 | `BEAST_MAX_TASKS` |
| `max_agent_iterations` | 12 | `BEAST_MAX_AGENT_ITERATIONS` |
| `max_debug_attempts` | 2 | `BEAST_MAX_DEBUG_ATTEMPTS` |
| `max_task_attempts` | 2 | `BEAST_MAX_TASK_ATTEMPTS` |
| `max_plan_revisions` | 2 | `BEAST_MAX_PLAN_REVISIONS` |
| `max_run_seconds` | 900 | `BEAST_MAX_RUN_SECONDS` |
| `task_timeout_seconds` | 300 | `BEAST_TASK_TIMEOUT` |
| `command_timeout_seconds` | 120 | `BEAST_COMMAND_TIMEOUT` |

`validation_limits()` caps validation at 3 commands per task.

**Integration use:** the factory should treat these as **floor and ceiling**, not as its whole budget. A factory run also needs limits for total tasks, parallel workers, model calls, cost, wall clock, and gate wait time.

### 2.4 `TaskManager` — immutable intra-unit DAG

**Source:** `beast/core/task_manager.py:137`
**Task:** `beast/core/task_manager.py:60`

```python
@dataclass(frozen=True, slots=True)
class Task:
    id: str
    title: str
    description: str = ""
    depends_on: tuple[str, ...] = ()
    status: TaskStatus = TaskStatus.PENDING
    attempts: int = 0
    max_attempts: int = 1
    detail: str = ""
    verified: bool | None = None
```

**Statuses:** `PENDING`, `IN_PROGRESS`, `COMPLETED`, `FAILED`, `BLOCKED`, `CANCELLED`.

**Capabilities:** acyclicity validation, dependency-ready selection, retry, plan revision protection for completed IDs, unreachable-task blocking, progress reporting.

**Integration use:** reuse for the inner task graph of one autonomous implementation unit. Do **not** use as the factory's cross-phase store: it has no serialization, no external actor/approver fields, no gate states, and no artifact references.

### 2.5 `Approver` — the policy seam

**Source:** `beast/tools/base.py:43`

```python
@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    tool: str
    permission: Permission      # READ | WRITE | EXECUTE
    target: str
    action: str
    detail: str = ""

class Approver(Protocol):
    async def approve(self, request: ApprovalRequest) -> bool: ...
```

**Integration use:** the factory implements `Approver` as a policy engine plus gate queue:

1. classify the request (tool, permission, resolved path, command),
2. apply explicit allow/deny rules,
3. if human approval is required, persist a gate record and await a decision with a timeout,
4. log the decision and the actor,
5. return `True` only on explicit approval.

This is also where "approval per command" becomes workable for unattended runs: narrow, auditable auto-approval rules rather than a global yolo flag.

### 2.6 `ToolRegistry` and built-in tools

**Source:** `beast/tools/registry.py:35`, `beast/tools/registry.py:66`

`ToolRegistry.default(context)` returns:

| Tool | Permission | Notes |
|---|---|---|
| `list_files` | read | bounded traversal, ignores common noise |
| `read_file` | read | size-limited |
| `search_files` | read | text search |
| `write_file` | write | approval; snapshots previous content |
| `edit_file` | write | approval; exact-match edit |
| `run_command` | execute | approval for every command; timeout; process-tree kill; output cap |
| `project_info` | read | only when `ToolContext.intelligence` is present |

**Integration use:** reuse directly behind the factory approver. If finer-grained policy is needed, wrap each `Tool` or construct a custom registry. The registry is small and has no global state.

**Important:** ECC prompts use different names (`Read`, `Write`, `Edit`, `Grep`, `Glob`, `Bash`). The role compiler must translate them. A missing capability must degrade the role visibly, not silently.

### 2.7 `ValidationEngine` — evidence-producing quality gate

**Source:** `beast/core/validation.py:281`

- Syntax checks: Python (`compile`), JSON, TOML.
- Discovers project commands for Python, Node, Go, Rust, Java/Maven, Gradle, .NET, Ruby, PHP, and Make.
- Runs at most 3 commands per validation by default; each command goes through the approved shell tool.
- Produces `ValidationReport` with syntax results, command outcomes, failure evidence, a stable failure signature, and a `verified` flag.

**Integration use:** this is the factory's first real quality gate. The factory should persist the report, attach it to the task, and use `failure_evidence()` / `signature()` for retry decisions.

**Limitation:** `verified` means "the repository's discovered commands passed or no commands existed". It is not proof of correctness, coverage, or security.

### 2.8 `ChangeTracker` and `GitInspector` — audit and rollback

**Source:** `beast/core/changes.py:230`, `beast/core/changes.py:595`

- Captures original bytes before writes into a private temp directory.
- Records created/modified/deleted files, commands, approvals, and failures.
- Produces `ChangeReport`, unified diffs, rollback, and discard.
- Refuses to roll back a file the user changed after BEAST wrote it.
- `GitInspector` reads status/diff; it never commits or pushes.

**Integration use:** give each worktree its own `ChangeTracker`. Persist the report and diff as artifacts. Use rollback only on explicit decision; preserve failed worktrees for inspection.

**Limitation:** backups live in a temp directory. If the process dies, the tracker is gone. The factory must persist diffs/artifacts independently for durability.

### 2.9 `ProjectIntelligence` — context and indexing

**Source:** `beast/intelligence/__init__.py:75`

**Public API:**

- `refresh(force=True) -> IndexUpdate`
- `context_for(query) -> ContextBundle`
- `overview(include_dependencies=True) -> str`
- `profile`, `detection()`, `structure()`, `dependencies()`
- `file_analysis(relative)`, `symbols(relative=None)`, `search(query, limit=20)`
- `invalidate()`, `close()`

**Cache:** a single JSON index under `~/.beast/cache/` by default (`BEAST_CACHE_DIR` overrides). The filename is `index-v{INDEX_VERSION}-{fingerprint}.json`; the fingerprint covers scan limits and analyzer version, **not the workspace root**. Loading rejects a snapshot whose stored root differs from the current root, so correctness is preserved, but multiple worktrees can contend for the same cache file and repeatedly rebuild.

**Integration use:** one `ProjectIntelligence` per worktree, with an explicit per-run/per-worktree `cache_dir`. This avoids cache thrash and cross-run confusion.

### 2.10 `OllamaClient`

**Source:** `beast/ollama/client.py:160`

- `list_models()`, `check_cloud_auth()`, `stream_chat(...)`.
- Supports native tool definitions.
- Distinguishes cloud and local model failures.
- Used by both `Agent` and `TaskPlanner`.

**Integration use:** create one client per factory run or worker; close it deterministically. The factory should record model ID, response metadata where available, timeouts, and failures per attempt.

### 2.11 `Workspace` and secrets handling

**Source:** `beast/workspace/manager.py:22`, `beast/workspace/secrets.py`

- `Workspace.resolve()` rejects escaping paths.
- Scans ignore common noise and sensitive files.
- Junctions/symlinks are handled in scanning.

**Integration use:** instantiate `Workspace` on the worktree root. Keep a separate factory-level path policy for artifacts and gate files.

---

## 3. Proof of composability

The BEAST UI already composes every major component without touching core:

```python
# beast/ui/screens.py:646
self._runner = AutonomousRunner(
    self.beast.client,
    self._model.identifier,
    workspace=self._workspace,
    approver=self.beast,
    intelligence=self._intelligence,
    tracker=self._changes,
    context_provider=self._intelligence,
    supports_tools=True,
)
```

This is the integration precedent. A factory worker can do the same from Python, with a different approver and workspace.

The UI also builds a custom agent path:

```python
# beast/ui/screens.py:454
def _make_agent(self, model: OllamaModel) -> Agent:
    ...
```

The exact body is UI-specific, but the constructor surface confirms that `Agent` accepts a `ToolRegistry` and `context_provider` from outside.

---

## 4. Execution modes for the factory

### Mode A — Direct `Agent` step (recommended for read-only roles)

```
Factory task -> compile role prompt -> Agent.run(prompt) -> collect events -> artifact
```

**Use for:** planning, architecture, review, security review, documentation, test-gap analysis.

**Pros:** maximum control; no BEAST planner noise; easy to bound; tools can be read-only.

**Cons:** the factory must handle tool loops, retries, and output parsing itself.

### Mode B — `AutonomousRunner` per implementation task (recommended for write roles)

```
Factory implementation task
  -> create worktree
  -> ProjectIntelligence(worktree)
  -> ChangeTracker(worktree)
  -> AutonomousRunner(..., approver=factory_policy, agent_factory=role_agent)
  -> stream events into factory event store
  -> validation evidence + diff artifacts
  -> review gate -> merge gate
```

**Use for:** a bounded implementation task that benefits from BEAST's plan/execute/validate/fix loop.

**Pros:** reuses the strongest BEAST behavior; keeps the factory's outer state and gates.

**Cons:** BEAST's inner plan may be misaligned with the factory task; approval per validation command must be handled by policy; `RunSummary` is coarser than factory needs.

### Mode C — Whole-request `AutonomousRunner` (prototype only)

```
Factory run -> AutonomousRunner.run(user_request) -> one large run
```

**Use for:** early smoke tests, not the production pipeline.

**Pros:** fastest path to a demo.

**Cons:** collapses planning, implementation, validation, and review into one opaque loop; no phase gates; no per-phase artifacts; hard to retry or resume.

**Recommendation:** Mode A for roles that only read; Mode B for implementation; avoid Mode C except as a throwaway smoke test.

---

## 5. Event mapping

BEAST events are frozen dataclasses in `beast/core/events.py`. The factory should persist a normalized event record and keep the raw BEAST payload for debugging.

| BEAST event | Factory event | Persisted fields |
|---|---|---|
| `TextDelta` | `agent.delta` | run_id, task_id, attempt, text |
| `AnalysisEvent` | `analysis.progress` | stage, message, detail |
| `ContextReady` | `context.ready` | bundle summary, file refs |
| `ToolStarted` | `tool.started` | tool, arguments (redacted), permission |
| `ApprovalPending` | `approval.pending` | tool, action, target |
| `ToolFinished` | `tool.finished` | ok, summary, rejected, exit_code, timed_out |
| `PlanStarted` | `plan.started` | request, model |
| `PlanReady` | `plan.ready` | plan, tasks |
| `PlanRevised` | `plan.revised` | reason, revision, tasks |
| `TaskStarted` | `task.started` | task, progress |
| `TaskCompleted` | `task.completed` | task, progress, verified |
| `TaskFailed` | `task.failed` | task, progress, detail |
| `TaskBlocked` | `task.blocked` | task, reason |
| `TaskRetryScheduled` | `task.retry` | task, attempt, max_attempts |
| `ValidationStarted` | `validation.started` | task_id, files |
| `ValidationFinished` | `validation.finished` | report summary, status, evidence ref |
| `DebugAttempt` | `debug.attempt` | attempt, signature, evidence |
| `ChangeSummary` | `change.summary` | change report summary |
| `RunFinished` | `run.finished` | RunSummary verdict, duration, counts |

**Serialization note:** several events carry nested dataclasses (`Task`, `Plan`, `ValidationReport`, `ChangeReport`, `ContextBundle`). A custom encoder is required; `json.dumps(..., default=...)` alone is insufficient because of `StrEnum` and `Path` fields. Persist a compact normalized projection plus a JSON-safe raw payload where useful.

---

## 6. State mapping (do not conflate BEAST completion with factory completion)

| BEAST task status | Factory interpretation |
|---|---|
| `PENDING` | Factory task `ready` or `blocked` depending on dependencies |
| `IN_PROGRESS` | Factory task `running` or `validating` |
| `COMPLETED` | Implementation and BEAST validation finished. Factory task moves to **`reviewing`**, not `completed`. |
| `FAILED` | Factory task `failed` or scheduled for retry within budget |
| `BLOCKED` | Factory task `blocked` |
| `CANCELLED` | Factory task `cancelled` |

BEAST's `verified` field:

- `True`: BEAST's discovered validation commands passed.
- `False`: validation failed.
- `None`: could not be checked (no commands, rejected approval, or no changes).

Factory review and merge gates are separate from `verified`. A task can be BEAST-verified and still fail review or merge.

---

## 7. Persistence boundary

BEAST persists only:

- the project index cache (JSON, user cache directory),
- change backups (temp directory, process-lifetime),
- nothing else relevant to a run.

The factory must persist:

| Record | Purpose |
|---|---|
| `runs` | Run ID, request, status, timestamps, model policy, workspace root |
| `tasks` | Factory task envelope, phase, state, dependencies, worktree, attempts |
| `attempts` | Per-executor attempt, model, limits, outcome, error class |
| `events` | Append-only normalized event stream with sequence numbers |
| `approvals` | Gate type, requested action, decision, actor, timestamp, reason |
| `artifacts` | Plan, handoff, diff, validation report, review findings, logs |
| `worktrees` | Path, branch, base commit, status, cleanup state |
| `validations` | Commands, exit codes, output refs, verified flag |
| `reviews` | Reviewer role, findings, severity counts, verdict |
| `policy_decisions` | Allow/deny, rule ID, request fingerprint |

SQLite with WAL is sufficient for a single-machine factory. Use Python's standard library `sqlite3`; no new runtime dependency.

---

## 8. Security analysis

### 8.1 What BEAST enforces

- Approval callback for writes and commands.
- Workspace path containment.
- Command timeout, process-tree termination, output caps.
- Sensitive-path filtering in scans.
- No package install, commit, or push in the autonomy path.
- Rollback safety checks against user edits.

### 8.2 What BEAST does not enforce

- OS-level process isolation.
- Network egress control.
- Filesystem read restrictions outside the workspace (a command can read anything the OS user can read).
- Command allowlisting; the approver sees the command, but BEAST itself does not classify it.
- Protection against a malicious model that persuades a human to approve a harmful command.
- Multi-tenant isolation.

### 8.3 Factory obligations

1. **Policy before approval.** Parse and classify commands; enforce allowlists/denylists; resolve paths; reject shell metacharacter abuse where possible.
2. **Least-privilege tools per role.** Planning/review roles get read-only tools. Only implementation roles get write/execute tools.
3. **Worktree containment.** Run every writer in its own worktree; validate that the resolved path is inside it.
4. **Gate durability.** Persist approval requests before waiting; time out safely; never default to allow.
5. **Audit everything.** Model, prompt hash, tool arguments, decision, output, diff, validation, review.
6. **No secrets in prompts/events.** Redact environment variables, tokens, and sensitive file content.
7. **Fail closed.** A crash in the policy engine denies the action.
8. **No implicit network.** Web tools and MCP servers are opt-in capabilities with separate approval.

**Do not describe this design as a sandbox.** It is a policy-and-approval system running with the user's OS privileges.

---

## 9. Testing strategy for the adapter

The factory adapter must be testable without Ollama and without modifying BEAST.

| Layer | Test approach |
|---|---|
| Role prompt compiler | Unit tests over Markdown fixtures; assert tool mapping, missing-capability warnings, prompt hash stability |
| Event normalization | Feed synthetic BEAST event dataclasses; assert persisted projection and ordering |
| Approver/policy | Unit tests for allow/deny/gate/timeout; assert fail-closed behavior |
| Executor adapter | Fake `AgentLike` and fake `ChatStreamer`; assert event streaming, cancellation, timeout |
| Worktree manager | Temp Git repos; assert branch/worktree creation, diff capture, cleanup safety |
| State machine | Table-driven transition tests; illegal transitions rejected; restart recovery |
| Persistence | SQLite integration tests; crash/restart replay |
| BEAST contract | Small set of tests that import BEAST and assert the signatures/behaviors the adapter relies on; skip if BEAST is unavailable |

BEAST's own suite (576 tests) remains the upstream regression baseline. The factory should not fork or patch BEAST tests.

---

## 10. Risks specific to BEAST integration

| Risk | Evidence | Mitigation |
|---|---|---|
| BEAST inner plan diverges from factory task | `AutonomousRunner` plans from the request string | Pass a task-scoped request; include explicit scope and "do not implement later tasks" instructions (BEAST already has such a rule in `AUTONOMOUS_SYSTEM`) |
| Approval fatigue from validation commands | `ToolCommandRunner` runs every validation command through the approved shell tool | Policy allowlist for discovered test/build/lint commands, scoped to the worktree, with audit |
| Cache contention across worktrees | Cache fingerprint excludes root; load rejects mismatched root | Per-worktree `cache_dir` |
| Process death loses task state and change backups | In-memory `TaskManager`; temp backup directory | Persist events/diffs continuously; treat BEAST run as an attempt that can be retried |
| Small model fails real tasks | BEAST's own Phase 4 real-model demo A failed | Human plan gate, model routing, bounded retries, evaluation harness |
| UI coupling | `AutonomousRunner` created inside Textual screen | Drive it headlessly from the factory; do not import UI |
| Tool-name mismatch with ECC prompts | ECC uses host tool names | Explicit mapping table; degrade roles with missing tools |
| No review/merge semantics | BEAST stops at validation | Factory review and merge gates own this |
| `RunSummary` too coarse | One summary per run | Persist the event stream, not just the summary |
| Windows symlink behavior | Two BEAST tests skip on Windows | Add Windows-specific tests for worktrees and path containment |

---

## 11. Recommended adapter boundary (design only)

The factory should define narrow interfaces and keep BEAST imports behind them:

```python
class TaskExecutor(Protocol):
    async def execute(
        self,
        envelope: TaskEnvelope,
        context: ExecutionContext,
    ) -> AsyncIterator[FactoryEvent]: ...

class ExecutorFactory(Protocol):
    def for_task(self, envelope: TaskEnvelope, worktree: Path) -> TaskExecutor: ...
```

Two implementations:

- `AgentStepExecutor` — Mode A, read-only roles.
- `AutonomousTaskExecutor` — Mode B, wraps `AutonomousRunner` for implementation tasks.

Both translate BEAST events into factory events and persist them. Neither leaks BEAST types into the scheduler or store.

**Contract tests** should pin the BEAST API surface used by the adapter:

- `Agent.__init__` keyword arguments,
- `Agent.run` event types,
- `AutonomousRunner.__init__` keyword arguments,
- `AutonomousRunner.run(request, *, context)`,
- `ToolRegistry.default(context)`,
- `Approver.approve(request)`,
- `ProjectIntelligence.context_for`, `refresh`, `overview`,
- `ValidationEngine.validate`,
- `ChangeTracker` report/diff/rollback,
- `Workspace.resolve`.

If BEAST changes any of these, the contract test fails before the factory does.

---

## 12. Recommendation

1. **Reuse BEAST in-process; do not fork it.**
2. **Use Mode A for planning and review; Mode B for implementation.**
3. **Keep the outer scheduler, persistence, gates, and worktrees in the factory.**
4. **Treat BEAST validation as evidence, not as final approval.**
5. **Run every writer in a worktree with a dedicated index cache.**
6. **Implement the `Approver` as a policy engine with persisted gates and fail-closed behavior.**
7. **Pin the BEAST commit and maintain a small contract test suite.**

This gives the factory BEAST's real strengths — local models, tools, project intelligence, validation, change tracking — without inheriting its single-run, in-memory, UI-oriented architecture.
