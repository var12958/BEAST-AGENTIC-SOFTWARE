# Phase 0 — Source Audit

> Historical report from 2026-11-28. Its sibling-checkout layout was replaced
> by the internal BEAST package; see the current
> [unified integration plan](UNIFIED_INTEGRATION_PLAN.md).

**Date:** 2026-11-28
**Workspace:** `C:\Users\Varun\Desktop\Agentic-Software-Factory`
**Status:** Phase 0 discovery complete. No implementation code written. No ECC or BEAST source modified.

---

## 1. Purpose and scope

This audit establishes an evidence-based baseline for an Agentic Software Factory that integrates:

- **Everything Claude Code (ECC)** — reusable agents, skills, commands, hooks, rules, memory concepts, and orchestration utilities.
- **BEAST** — a local-first Python/Textual coding agent running against Ollama, with tool execution, project intelligence, autonomous planning, validation, change tracking, and approval handling.

Phase 0 answers six questions from source inspection rather than from documentation claims:

1. Where are the two codebases, and what state are they in?
2. What assets and executable components actually exist?
3. Which ECC research-report claims are confirmed, and where are the discrepancies?
4. What integration surfaces does BEAST expose, and which are stable enough to reuse?
5. What are the real baseline test results?
6. What architecture minimizes new code while preserving safety, auditability, and Windows portability?

**Constraints honored in this phase**

- ECC was not cloned again.
- ECC's Git history, working tree, and local untracked research artifacts were preserved.
- BEAST source was not overwritten or refactored.
- No dependency installation was performed.
- No real model calls were made.
- No destructive operations were run.
- No files were created inside either source repository.

---

## 2. Source locations and repository state

### 2.1 Everything Claude Code

| Property | Verified value |
|---|---|
| Path | `C:\Users\Varun\Desktop\everything-claude-code` |
| Git branch | `main` |
| HEAD | `fce4513 fix: sync documentation counts with catalog (25 agents, 108 skills, 57 commands)` |
| Working tree | Clean except two untracked items: `ECC_RESEARCH_REPORT.zip`, `ECC_RESEARCH_REPORT/` |
| Package name/version | `ecc-universal` `1.8.0` (`package.json`) |
| `VERSION` file | `0.1.0` (**drift** from `package.json`) |
| License | MIT, Copyright (c) 2026 Affaan Mustafa |
| `node_modules` | Absent |

The untracked research report directory is the source of the ten reports supplied with the project. It was treated as read-only.

### 2.2 BEAST

| Property | Verified value |
|---|---|
| Path | `C:\Users\Varun\Desktop\BEAST` |
| Git branch | `main` |
| HEAD | `f4bc059 BEAST AI Coding Agent - Initial Release` |
| Working tree | Clean except untracked `Recording 2026-11-20 084817.mp4`, `example2/`, and `scripts/_check_example2.py` |
| Package name/version | `beast-agent` `0.1.0` |
| Python requirement | `>=3.11` |
| Runtime dependencies | `httpx>=0.27`, `pydantic>=2.6`, `typer>=0.12`, `rich>=13.7`, `textual>=8,<9` |
| Dev dependencies | `pytest>=8`, `pytest-asyncio>=0.23`, `pytest-mock>=3.12`, `pytest-cov>=5` |
| Console entry point | `asap = beast.entrypoint:main` |
| License | MIT |
| Python modules under `beast/` | 46 files, 13,468 lines |
| Test files | 35 files (34 `test_*.py` + `conftest.py`), 7,953 lines |

BEAST is tracked as a single initial-release commit. Its history contains no earlier integration work, so all factory changes must live outside the BEAST tree or be contributed upstream explicitly.

### 2.3 New workspace

`C:\Users\Varun\Desktop\Agentic-Software-Factory` was created for Phase 0 documentation only. At the time of writing it contains:

```
docs/
  PHASE_0_SOURCE_AUDIT.md
  ECC_REUSE_MATRIX.md
  BEAST_INTEGRATION_AUDIT.md
  BASELINE_TEST_REPORT.md
```

No `src/`, package manifest, or runtime code exists yet.

---

## 3. Environment baseline

| Tool | Verified version |
|---|---|
| OS | Windows 11 Home Single Language 10.0.26300 (win32) |
| Shell | PowerShell 5.1 primary; Git Bash available |
| Python | 3.14.7 |
| pytest | 9.1.1 |
| httpx | 0.28.1 |
| pydantic | 2.13.5 |
| textual | 8.2.8 |
| Ollama | 0.33.2 |
| Node.js | v25.2.1 |
| npm | 11.6.0 |
| Git | 2.52.0.windows.1 |

**Ollama model inventory (`ollama list`)**

| Model | Size | Notes |
|---|---|---|
| `qwen3:8b` | 5.2 GB | Local; tool-capable; failed BEAST's real-model Phase 4 demo A |
| `qwen3:1.7b` | 1.4 GB | Local; small/fast |
| `nomic-embed-text:latest` | 274 MB | Embedding model |
| `deepseek-v4.1-flash:cloud` | — | Cloud |
| `deepseek-v4-pro:cloud` | — | Cloud |
| `kimi-k2.7-code:cloud` | — | Cloud |

The environment can run both the existing BEAST test suite and real-model smoke tests. Real-model tests were **not** run in Phase 0 because they are nondeterministic and require explicit scope; they belong in a later evaluation phase.

---

## 4. ECC — what actually exists

### 4.1 Verified inventory

| Asset | Count | Notes |
|---|---|---|
| Agents | 25 | `agents/*.md`; YAML frontmatter + Markdown instruction body |
| Commands | 57 | `commands/*.md`; prompt templates, mostly using `$ARGUMENTS` |
| Skills | 108 | `skills/*/SKILL.md`; 137 files total including 29 supporting files |
| Rules | 50 | `rules/**/*.md`; common plus language-specific packages |
| Tests | 53 | `tests/**/*.test.js` discovered by glob |
| Hook entries | 21 | `hooks/hooks.json`: 7 PreToolUse, 1 PreCompact, 1 SessionStart, 7 PostToolUse, 4 Stop, 1 SessionEnd |
| Hook runner scripts | under `scripts/hooks/` | `hooks/` itself contains only `hooks.json` and `README.md` |
| Optional MCP catalog | 24 | `mcp-configs/` |

The research report claimed 54 test files; the current glob finds **53**. This is a minor count drift, not a functional defect. The report also stated "25 hook scripts"; the scripts are located under `scripts/hooks/`, not under `hooks/`, so the report's wording is imprecise even if its count is plausible. Neither discrepancy affects the reuse decision.

### 4.2 What is executable versus instructional

ECC is predominantly a **prompt-and-configuration library**, not an agent runtime.

- **Instructional:** agents, commands, skills, rules, memory prompts, most orchestration commands.
- **Executable utilities:** hook runners, install/validation scripts, session CLI and adapters, state store, tmux/worktree launcher, codemap and skill-health scripts.
- **Host-dependent:** agent invocation, tool execution, model routing, skill loading. The repository does not contain one universal runtime that interprets every Markdown asset.

This distinction is central: ECC agents can be reused as **role prompts**, but ECC cannot be dropped in as the **execution engine**.

### 4.3 Directory map relevant to integration

```
agents/                25 role definitions
commands/              57 workflow prompts
skills/                108 skill packages
rules/                 50 policy/checklist documents
hooks/hooks.json       21 lifecycle hook entries (Claude Code contract)
scripts/hooks/         hook implementation scripts
scripts/lib/           hook flags, state store, session adapters,
                       tmux/worktree orchestrator
scripts/ci/            validators for agents/commands/rules/skills/hooks
tests/                 53 Node test files
mcp-configs/           optional MCP server catalog
manifests/             selective install manifests
```

### 4.4 Key ECC mechanisms verified in source

**Agent definitions.** `agents/planner.md` declares `name: planner`, read/search-only tools (`Read`, `Grep`, `Glob`), and `model: opus`. The body is a system prompt. There is no spawn or mailbox tool in the agent catalog. Agent-to-agent handoff is host-mediated context transfer.

**Commands.** `commands/orchestrate.md` expresses chains such as `planner -> tdd-guide -> code-reviewer -> security-reviewer` as prose. It does not contain a scheduler, dependency graph, retry policy, or merge protocol.

**Hooks.** `hooks/hooks.json` uses the Claude Code hook contract. Entries invoke `node scripts/hooks/run-with-flags.js` with a hook ID, target script, and profile. The wrapper reads JSON from stdin, checks profile/disabled state and a path-traversal guard, then runs the hook in-process or as a child. Most hooks are fail-open. Hooks are lifecycle automation, **not a security sandbox**.

**State store.** `scripts/lib/state-store/index.js` requires `sql.js`. Its entities cover sessions, skill runs, skill versions, decisions, install state, and governance events. It does **not** model a durable task DAG, approvals queue, or merge gates.

**Worktree orchestration.** `scripts/lib/tmux-worktree-orchestrator.js` builds one Git worktree and branch per worker, writes task/handoff/status artifacts, creates a tmux session with panes, and supports `replaceExisting` cleanup using `git worktree remove --force` and branch force-deletion. It has **no DAG scheduling, retry policy, or merge stage**, and tmux is not available on Windows by default.

**Session schema.** `scripts/lib/session-adapters/canonical-session.js` defines `ecc.session.v1` and `ecc.session.recording.v1` snapshots with worker aggregates and validation. This is useful as schema inspiration for run/worker events, but it is not a task-state store.

**Test harness.** `tests/run-all.js` glob-discovers `tests/**/*.test.js` and runs them with Node built-ins plus local modules. Some suites require `sql.js` and therefore fail without `node_modules`.

### 4.5 Research-report verification

All ten reports were read. The table records whether their material claims survive source inspection.

| Report | Claim | Status |
|---|---|---|
| `ARCHITECTURE.md` | ECC is prompt/config-heavy; a durable control plane is missing | **Confirmed** |
| `AGENT_ARCHITECTURE.md` | Agents are instruction payloads; no spawn tool | **Confirmed** |
| `COMPLETE_REPOSITORY_INVENTORY.md` | ~1,198 files; detailed inventory | **Partially verified** — counts of agents/commands/skills/rules match; total file count not independently recomputed |
| `HOOKS_AND_AUTOMATION_ANALYSIS.md` | 21 hooks, profile-gated, fail-open; not a sandbox | **Confirmed**, with location wording corrected (`scripts/hooks/`, not `hooks/`) |
| `SKILLS_AND_COMMANDS_ANALYSIS.md` | 108 skills / 57 commands; many commands are prompt-only | **Confirmed** |
| `MULTI_AGENT_ORCHESTRATION.md` | Three layers; local launcher has no DAG/merge/retry | **Confirmed** |
| `MEMORY_AND_CONTEXT_ARCHITECTURE.md` | Multiple memory mechanisms; canonical-session mismatch and JSON fallback | **Confirmed** |
| `SDLC_CAPABILITY_MAPPING.md` | Most SDLC stages are partial or host-mediated; no end-to-end pipeline | **Confirmed** |
| `SECURITY_AND_TECHNICAL_STACK.md` | Node/TS/Python/shell/Markdown; `sql.js`; yolo profile, force-delete worktree, fail-open risks | **Confirmed** |
| `EXECUTIVE_SUMMARY.md` | Reuse prompts/checklists; add a small durable control plane; BEAST as execution engine | **Confirmed as a recommendation**, not as existing implementation |

Additional discrepancies found:

- `package.json` says `1.8.0`; `VERSION` says `0.1.0`.
- Test count is 53, not the reported 54.
- Hook implementations live under `scripts/hooks/`; `hooks/` is configuration-only.
- Full ECC test execution is blocked or incomplete in this environment (see baseline report).

---

## 5. BEAST — what actually exists

### 5.1 Module map

```
beast/
  main.py                 CLI/launch, discovery, error rendering
  entrypoint.py           console-script entry
  cli.py                  Typer application
  core/
    agent.py              THINK -> ACT -> OBSERVE loop over Ollama
    autonomy.py           plan -> task graph -> execute -> validate -> correct
    planner.py            structured plan parsing, validation, revision
    task_manager.py       immutable Task model, DAG, retries, blocking
    validation.py         syntax checks + project command discovery/execution
    changes.py            ChangeTracker, diff, rollback, GitInspector
    conversation.py       message history
    events.py             19 typed events consumed by UI
  tools/
    base.py               Permission, ApprovalRequest, Approver, ToolContext
    registry.py           ToolRegistry, BUILTIN_TOOLS
    filesystem.py         list/read/write/edit/search
    shell.py              approval-gated command execution
    project.py            project_info tool
    schemas.py            tool argument models
  intelligence/
    project_detector.py   language/framework detection
    structure_analyzer.py project layout
    code_analyzer.py      AST symbols
    dependency_analyzer.py imports/dependencies
    context_builder.py    context bundles for prompts
    index_manager.py      incremental JSON index cache
  workspace/
    manager.py            root containment via Workspace.resolve
    scanning.py           bounded scans, junctions, ignored dirs
    secrets.py            sensitive-path filtering
  ollama/
    client.py             HTTP client, model listing, streaming chat, tools
    connection.py         connectivity checks
    models.py             model inventory types
  ui/
    app.py, screens.py, widgets.py, commands.py, branding.py
```

### 5.2 Verified execution entry points

| Surface | Location | Behavior |
|---|---|---|
| `Agent.__init__` | `beast/core/agent.py:129` | Accepts client, model, `system_prompt`, `options`, `tools`, `max_iterations`, `context_provider` |
| `Agent.run` | `beast/core/agent.py:207` | Async iterator of `AgentEvent`; drives tool loop |
| `AutonomousRunner.__init__` | `beast/core/autonomy.py:296` | Accepts workspace, approver, intelligence, tracker, limits, planner, command runner, agent factory, context provider, tool support flag, clock |
| `AutonomousRunner.run` | `beast/core/autonomy.py:372` | Yields plan/task/validation/debug/change/run-finished events |
| `TaskManager` | `beast/core/task_manager.py:137` | In-memory immutable task DAG with acyclicity check, retry, revision, blocking |
| `ValidationEngine` | `beast/core/validation.py:281` | Syntax checks plus discovered test/build/lint commands |
| `ChangeTracker` | `beast/core/changes.py:230` | File snapshots, diff, rollback, command/approval/failure records |
| `ToolRegistry.default` | `beast/tools/registry.py:67` | Six built-in tools plus `project_info` when intelligence is present |
| `Approver` Protocol | `beast/tools/base.py:54` | `async approve(ApprovalRequest) -> bool` |
| `Workspace.resolve` | `beast/workspace/manager.py:75` | Rejects path escape; path check, not an OS sandbox |
| `OllamaClient.stream_chat` | `beast/ollama/client.py:280` | Streaming chat, native tool definitions |
| `IndexManager` | `beast/intelligence/index_manager.py:153` | Incremental project index, JSON cache in user cache dir |

The UI proves these components compose: `beast/ui/screens.py:646` constructs `AutonomousRunner(self.beast.client, model, workspace=..., approver=self.beast, intelligence=..., tracker=..., context_provider=..., supports_tools=True)`. That is the strongest evidence that BEAST can be driven from a non-BEAST front end without modifying core code.

### 5.3 What BEAST does **not** provide

| Missing capability | Evidence |
|---|---|
| Non-interactive task CLI/API | `beast/main.py` `launch()` requires an interactive terminal; `--auto` still starts the Textual app |
| Persistent run/task state | `AutonomousRunner` keeps tasks in memory; `TaskManager` has no serialization; core grep found no SQLite/pickle/save-state path |
| Resume after process restart | No checkpoint or run-store code |
| Multi-agent orchestration | One `AutonomousRunner` and one `Agent` per run; no role registry or handoff bus |
| Worktree isolation | Single configured workspace |
| Human gates between phases | One approval callback for writes/commands; no plan/merge gate queue |
| Review/merge stage | Validation exists; code review and merge are absent |
| Service API | No HTTP server or job queue |
| OS-level sandbox | Approval and path checks only; BEAST docs explicitly say approval is not an OS sandbox |

### 5.4 Honest state of BEAST's own Phase 4 demos

`docs/phase4-dod/README.md` states the demos use a "scripted model, real runtime". It also records that a real `qwen3:8b` demo A failed and does **not** claim it as passing. This is a material input to the architecture: BEAST's autonomous loop is a working primitive, but end-to-end reliability with a small local model is unproven.

### 5.5 BEAST security properties verified in source

- Writes and commands require approval through `Approver`.
- `run_command` requires approval **for every command**, runs with the workspace as cwd, uses `asyncio`, enforces a timeout, terminates the process tree, caps output, and closes stdin.
- `Workspace.resolve` blocks relative/absolute paths that escape the root, including symlink-aware resolution.
- `beast/workspace/secrets.py` filters sensitive paths from scans/context.
- `ChangeTracker` snapshots original bytes to a private temp directory and refuses to roll back files the user changed after BEAST wrote them.
- `ChangeTracker` and `GitInspector` never commit or push.

These are good primitives, but none of them constitutes a process/network sandbox.

---

## 6. Integration-relevant design facts

1. **BEAST is importable and injectable.** `Agent`, `AutonomousRunner`, `ToolRegistry`, `ValidationEngine`, `TaskManager`, `ChangeTracker`, and `ProjectIntelligence` are ordinary Python objects with constructor injection. No fork is required for in-process reuse.
2. **BEAST's event model is rich enough to persist.** `beast/core/events.py` defines 19 event types covering text, context, tool activity, approvals, planning, task transitions, validation, debugging, change summaries, and run completion.
3. **BEAST's `TaskManager` is a good intra-unit DAG, not a factory scheduler.** It is in-memory, has no external task envelope, no phase gates, and no cross-worktree merge model.
4. **ECC's assets are data.** Agent, command, skill, and rule Markdown can be loaded and compiled into prompts without executing ECC code.
5. **ECC's orchestration utilities are concept sources, not portable runtime.** The tmux launcher and sql.js state store depend on non-Windows tooling and Node-specific libraries.
6. **The factory must own durable state.** Neither system provides the required run/task/event/approval persistence with restart recovery.
7. **The factory must own policy.** ECC's hook profiles and BEAST's per-action approval callback can be reused as enforcement points, but the policy decision belongs to the factory.

---

## 7. Recommended target architecture (proposal only)

### 7.1 Shape

```
+-------------------------------------------------------------+
|  Interfaces: CLI (first), HTTP API (later), TUI (later)      |
+-------------------------------+-----------------------------+
                                |
+-------------------------------v-----------------------------+
|  Factory Control Plane (Python)                              |
|  - RunService            run lifecycle and recovery          |
|  - Workflow/Scheduler    phase DAG, dependency-aware queue   |
|  - StateMachine          explicit task transitions           |
|  - GateService           plan/review/merge approvals         |
|  - PolicyEngine          tool and path/command policy        |
|  - EventBus              append-only audit stream            |
|  - ArtifactStore         plans, diffs, reports, handoffs     |
+-------------------------------+-----------------------------+
                                |
+-------------------------------v-----------------------------+
|  Worker Adapters (per worktree / per role)                   |
|  - ECC role compiler     Markdown -> system prompt + checks  |
|  - BEAST Agent           tool loop over Ollama               |
|  - BEAST ToolRegistry    policy-wrapped built-in tools       |
|  - BEAST ValidationEngine quality gates                      |
|  - BEAST ChangeTracker   diff / rollback / audit              |
|  - BEAST ProjectIntel    context bundles and index           |
+-------------------------------+-----------------------------+
                                |
+-------------------------------v-----------------------------+
|  Substrate                                                   |
|  - SQLite (stdlib)       runs/tasks/attempts/events/gates    |
|  - Git worktrees         one writer per isolated worktree    |
|  - Vendored ECC snapshot read-only, pinned, attributed       |
|  - BEAST installed/imported unchanged                        |
+-------------------------------------------------------------+
```

### 7.2 Core decisions

1. **The factory, not `AutonomousRunner`, is the outer scheduler.** BEAST's runner is reused as an executor behind a `TaskExecutor` interface. This avoids overloading a single-request autonomy loop with SDLC phases, persistence, gates, and merge.
2. **One durable state machine.** Proposed states: `draft -> awaiting_approval -> ready -> running -> validating -> reviewing -> awaiting_merge -> completed`, with `failed`, `cancelled`, and `blocked` as terminal or side states. Every transition is persisted with actor, timestamp, reason, and correlation ID.
3. **SQLite via Python's standard library.** Do not port ECC's `sql.js` store. Adopt only its governance-event idea. The factory owns tables for runs, tasks, attempts, events, approvals, artifacts, worktrees, validations, and reviews.
4. **Worktrees for every writer.** The factory creates a branch/worktree per implementation task, runs BEAST inside it, captures diff and validation evidence, then routes to review and merge gates. Parallel writes are opt-in; sequential is the default.
5. **ECC assets are vendored as data.** Copy a pinned ECC snapshot into `third_party/ecc/` with the original MIT license and a NOTICE file recording commit `fce4513`. Never edit the vendored copy; never edit the original repository.
6. **Prompts are compiled, not interpreted.** A compiler loads an ECC agent definition, appends selected skills/rules, injects the task envelope and handoff contract, and produces a BEAST `system_prompt`. This keeps ECC useful without pretending its Markdown is executable.
7. **Policy is explicit and auditable.** Read-only tools can run under a declared policy; writes and commands cross an approval gate or a narrowly scoped auto-approval rule. No "yolo" mode by default. Every decision is an event.
8. **Windows-first.** No tmux dependency. Use Python subprocesses, Git worktrees, and PowerShell-compatible commands. Treat ECC's tmux launcher as a design reference only.

### 7.3 Proposed phase sequence (not started)

| Phase | Scope | Reuse |
|---|---|---|
| 1 | Control-plane skeleton, SQLite store, state machine, fake executor, CLI `run/status/resume` | New code; ECC session-schema ideas |
| 2 | Read-only BEAST adapter: Ollama client, project intelligence, read tools, validation engine | BEAST direct |
| 3 | Isolated write execution: worktrees, approval gates, change tracking, diff/rollback, merge gate | BEAST direct + new worktree manager |
| 4 | ECC asset ingestion and role-prompt compiler; workflow templates from commands; rules as review checklists | ECC direct as data |
| 5 | Parallel DAG scheduling, retries, crash recovery, HTTP API | New code |
| 6 | Real-model evaluations, hardening, packaging, documentation | Both |

Phase 1 should not begin until this audit and the recommended architecture are approved.

---

## 8. Risks and open questions

| Risk | Impact | Mitigation |
|---|---|---|
| Small local models produce unreliable plans/JSON | Failed runs, wasted retries | Structured-output validation, bounded retries, model routing, human plan gate |
| ECC assets reference tools/agents the factory does not expose | Confusing or broken prompts | Compile-time validation; explicit tool capability map |
| Approval-per-command blocks unattended execution | Stalls | Policy engine with narrow allowlists and explicit auto-approve rules |
| Worktree merge conflicts | Lost work | Per-task branches, merge gate, conflict report, no force cleanup |
| Windows path/junction behavior | Escape or indexing bugs | Reuse BEAST `Workspace.resolve` and scanning; add factory-level tests |
| Vendored ECC snapshot drifts | Stale guidance | Pin commit, record NOTICE, provide refresh procedure |
| BEAST upstream changes break adapter | Maintenance cost | Adapter boundary, contract tests, no edits to BEAST core |
| No OS sandbox | Local command risk | Explicit approvals, command allowlists, timeouts, workspace containment, audit log |

**Open questions for approval**

1. Should Phase 1 use only a fake executor, or include a read-only BEAST adapter immediately?
2. Is vendoring an ECC snapshot acceptable, or should the factory reference the existing ECC path at runtime?
3. Which model is the default for factory roles: `qwen3:8b`, a cloud model, or configurable per role?
4. Should parallel worktree execution be in scope for Phase 3 or deferred to Phase 5?
5. What is the required approval policy for commands in unattended runs?

---

## 9. Phase 0 conclusion

The source evidence supports a **reuse-first, control-plane-centric** design:

- Reuse BEAST in-process for model access, tool execution, project intelligence, validation, change tracking, and intra-task planning.
- Reuse ECC as a curated library of role prompts, workflow templates, skills, and review/security checklists.
- Build only what neither system provides: durable SDLC state, phase scheduling, human gates, worktree isolation, review/merge workflow, and an audit trail.
- Do not run ECC's tmux launcher or port its sql.js store.
- Do not treat BEAST's `AutonomousRunner` as the factory scheduler.
- Do not claim production readiness from BEAST's scripted Phase 4 demos; real-model reliability must be measured.

Detailed component decisions are in `ECC_REUSE_MATRIX.md`. BEAST's adapter contract and gaps are in `BEAST_INTEGRATION_AUDIT.md`. Test evidence is in `BASELINE_TEST_REPORT.md`.
