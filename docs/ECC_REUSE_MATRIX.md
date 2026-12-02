# ECC Reuse Matrix

**Date:** 2026-11-28
**Purpose:** Decide, component by component, what the Agentic Software Factory reuses from Everything Claude Code (ECC), how it is adapted, and in what order.

**ECC snapshot audited:** `C:\Users\Varun\Desktop\everything-claude-code` at `fce4513`
**License:** MIT, Copyright (c) 2026 Affaan Mustafa

---

## 1. Strategy definitions

| Strategy | Meaning |
|---|---|
| **Direct** | Use the asset essentially as-is: copy the Markdown/JSON data or import the code without behavioral change. |
| **Adapter** | Reuse the asset behind a factory-owned boundary that translates formats, tool names, or lifecycle contracts. |
| **Modify** | Reuse the idea or code structure but change behavior or port it to Python/Windows. No ECC source is edited; a new implementation is written in the factory. |
| **Reject** | Do not use in the factory. Recorded so the decision is explicit and does not get re-litigated. |

**Priority**

| Priority | Meaning |
|---|---|
| **P0** | Required for the first useful vertical slice (Phase 1–2). |
| **P1** | Required for the isolated write/review/merge workflow (Phase 3–4). |
| **P2** | Valuable after the core loop works (Phase 5+). |
| **P3** | Optional or evaluative. |

---

## 2. Reuse matrix

### 2.1 Agent and role assets

| Component | Existing source | Strategy | Required adaptation | Priority |
|---|---|---|---|---|
| Agent catalog (25 roles) | `agents/*.md` | **Direct** (content) + **Adapter** (loading) | Load YAML frontmatter and body; validate `name`, `description`, `tools`, `model`; map ECC tool names to factory capabilities; compile body into a BEAST `system_prompt`; add task envelope and handoff contract. Do not assume ECC's declared tools exist. | P0 |
| Planner role | `agents/planner.md` | **Adapter** | Read-only planning role. Inject repository context and the factory task schema. Require structured output that the factory can parse into phase/task envelopes. Human plan gate follows. | P0 |
| TDD guide role | `agents/tdd-guide.md` | **Adapter** | Map to an implementation role; require RED/GREEN evidence where the project supports tests. The factory records test commands and results rather than trusting the prompt's claim. | P0 |
| Code reviewer role | `agents/code-reviewer.md` | **Adapter** | Review runs on a captured diff in a worktree; output must be severity-tagged findings that the factory can gate on. | P0 |
| Security reviewer role | `agents/security-reviewer.md` | **Adapter** | Map to a mandatory review gate for sensitive changes; pair prompt with `rules/common/security.md` and `skills/security-review/`. Findings become first-class artifacts. | P0 |
| Language reviewers (TypeScript, Python, Go, Rust, Java, Kotlin, C++, F#, PHP, etc.) | `agents/*-reviewer.md` | **Adapter** | Select by detected project language; validate that the referenced toolchain exists before scheduling; otherwise fall back to general review. | P1 |
| Build resolvers | `agents/*-build-resolver.md` | **Adapter** | Use inside a bounded fix loop with validation evidence. Do not let a resolver run commands outside the worktree policy. | P1 |
| `doc-updater`, `refactor-cleaner`, `e2e-runner`, `database-reviewer`, `architect`, etc. | `agents/*.md` | **Adapter** | Register as optional role templates. Only enable roles whose required tools are available. | P2 |
| `chief-of-staff` and other non-SDLC roles | `agents/chief-of-staff.md` | **Reject** (for factory) | Depends on email/Slack/LINE/Messenger tooling unrelated to software delivery. Keep out of the initial catalog. | P3 |

### 2.2 Commands and workflows

| Component | Existing source | Strategy | Required adaptation | Priority |
|---|---|---|---|---|
| Command catalog (57 prompts) | `commands/*.md` | **Adapter** | Parse frontmatter/body; convert `$ARGUMENTS` and free-form steps into typed workflow templates; map named agents to factory roles; reject steps that assume Claude Code-only tools. | P1 |
| `/orchestrate` | `commands/orchestrate.md` | **Modify** (concept) | Its chain (`planner -> tdd-guide -> code-reviewer -> security-reviewer`) becomes one built-in factory workflow definition with real state, gates, and retries. The Markdown is not executed. | P0 |
| `/plan` | `commands/plan.md` | **Adapter** | Becomes the planning phase template. Output is normalized into factory task envelopes, not free-form Markdown only. | P0 |
| `/tdd` | `commands/tdd.md` | **Adapter** | Becomes the implementation workflow with test-first evidence requirements. | P0 |
| `/code-review`, `/verify`, `/quality-gate` | `commands/*.md` | **Adapter** | Become review/validation gate templates with machine-checkable outputs. | P0 |
| `/multi-*` commands | `commands/multi-*.md` | **Reject** (initial) | Depend on external Codex/Gemini/ace-tool services not in scope. Revisit only if those providers are configured. | P3 |
| `/devfleet` | `commands/devfleet.md` | **Reject** | External DevFleet MCP service; its planner/DAG behavior is not auditable locally. | P3 |
| `/loop-*`, `/checkpoint`, `/aside`, session commands | `commands/*.md` | **Modify** (concept) | Loop safety and checkpoint ideas inform factory run recovery. The prompts themselves are host-specific. | P2 |
| `/harness-audit`, `/skill-health`, `/update-codemaps` | `commands/*.md` + `scripts/` | **Modify** (concept) | Useful diagnostics later; not part of the delivery pipeline. | P3 |

### 2.3 Skills and knowledge

| Component | Existing source | Strategy | Required adaptation | Priority |
|---|---|---|---|---|
| Skill catalog (108) | `skills/*/SKILL.md` | **Direct** (content) + **Adapter** (selection) | Index by name, description, stack, and origin. Inject selected skills into role prompts. Do not assume a runtime loader exists. | P1 |
| TDD / verification / security skills | `skills/tdd-workflow/`, `skills/verification-loop/`, `skills/security-review/` | **Direct** (content) | Attach to the corresponding roles and gates; the factory, not the skill, enforces evidence. | P0 |
| Language/framework skills | `skills/python-*`, `skills/golang-*`, `skills/rust-*`, etc. | **Adapter** | Select by project detection; keep prompts within model context limits; deduplicate overlapping guidance. | P1 |
| Agent-engineering / orchestration skills | `skills/agentic-engineering/`, `skills/autonomous-loops/`, `skills/team-builder/`, etc. | **Modify** (reference) | Use as design input for the control plane, not as runtime dependencies. | P2 |
| Skills with executable support files | `skills/continuous-learning-v2/`, `skills/skill-stocktake/`, `skills/videodb/`, etc. | **Reject** (initial) | Their scripts depend on host hooks, APIs, or external services. Revisit case by case. | P3 |
| Host-specific mirrors | `.agents/`, `.cursor/`, `.opencode/`, `.codex/` | **Reject** | Subsets/translations, not canonical sources; they add drift risk. Use root assets only. | — |

### 2.4 Rules, review standards, and security

| Component | Existing source | Strategy | Required adaptation | Priority |
|---|---|---|---|---|
| Common rules | `rules/common/*.md` | **Direct** (content) | Load into reviewer and security prompts; convert checklists into gate criteria where machine-checkable. | P0 |
| Code review standard | `rules/common/code-review.md` | **Adapter** | Severity levels (CRITICAL/HIGH/MEDIUM/LOW), review triggers, and approval criteria become factory review policy. | P0 |
| Security standard | `rules/common/security.md` | **Adapter** | Secret checks, input validation, injection/XSS/CSRF checks become security gate checks and prompt content. | P0 |
| Testing standard | `rules/common/testing.md` | **Adapter** | 80% coverage target and AAA/TDD guidance become workflow policy, not an automatic pass/fail unless coverage tooling exists. | P1 |
| Coding style | `rules/common/coding-style.md` | **Direct** (content) | Inject into implementation/review prompts; enforce only what linters can verify. | P1 |
| Language rules | `rules/{python,typescript,golang,...}/*.md` | **Adapter** | Select by detected language; map to available formatters/linters. | P1 |
| Git workflow | `rules/common/git-workflow.md` | **Adapter** | Commit format and PR guidance inform the merge phase; factory never pushes without an explicit gate. | P2 |
| Web/react-native/arkts/etc. rule packs | `rules/*/` | **Adapter** | Enable only for matching projects. | P2 |

### 2.5 Hooks and lifecycle automation

| Component | Existing source | Strategy | Required adaptation | Priority |
|---|---|---|---|---|
| Hook catalog (21 entries) | `hooks/hooks.json` | **Modify** (concept) | Re-express as factory lifecycle events: `run.started`, `task.started`, `tool.requested`, `tool.finished`, `validation.finished`, `gate.requested`, `run.finished`. Do not use Claude Code's stdin JSON contract. | P1 |
| Hook runner / profile gating | `scripts/hooks/run-with-flags.js`, `scripts/lib/hook-flags.js` | **Modify** (concept) | Port the enable/disable-by-ID and profile idea into a Python policy/feature-flag layer. Keep fail-closed for security-critical hooks. | P1 |
| Hook scripts (cost, session, compact, reminders, quality gate) | `scripts/hooks/*.js` | **Reject** (direct execution) / **Modify** (ideas) | Node scripts assume Claude Code payloads and paths. Cost tracking and session markers may be reimplemented later. | P3 |
| Fail-open behavior | hook implementations | **Reject** | Factory audit/security hooks must fail closed or emit a visible error; silent pass-through is not acceptable for gates. | P0 |

### 2.6 State, sessions, and memory

| Component | Existing source | Strategy | Required adaptation | Priority |
|---|---|---|---|---|
| SQLite state store | `scripts/lib/state-store/index.js` | **Reject** (direct) | Requires `sql.js`; schema is session/skill/install/governance-oriented, not a task DAG. Factory uses Python `sqlite3` with its own schema. | P0 |
| Governance event idea | `scripts/lib/state-store/schema.js` | **Modify** (concept) | Adopt append-only governance events for approvals, policy decisions, and gate outcomes. | P0 |
| Canonical session schema | `scripts/lib/session-adapters/canonical-session.js` | **Modify** (concept) | Borrow versioned snapshot and worker-aggregate ideas for run/worker views. Do not adopt the schema wholesale. | P2 |
| Session adapters / CLI | `scripts/lib/session-adapters/`, `scripts/sessions-cli.js` | **Reject** (initial) | Host-specific. The factory owns its own run/session events. | P3 |
| Memory and context guidance | `ECC_RESEARCH_REPORT/MEMORY_AND_CONTEXT_ARCHITECTURE.md`, memory-related skills | **Modify** (concept) | Factory memory is explicit: project index, task artifacts, run events, and curated skills. No implicit host memory. | P2 |
| Continuous learning / instincts | `skills/continuous-learning*`, `scripts/claw.js` | **Reject** (initial) | Valuable later, but not required for a reliable SDLC pipeline. | P3 |

### 2.7 Orchestration and worktree utilities

| Component | Existing source | Strategy | Required adaptation | Priority |
|---|---|---|---|---|
| tmux + worktree launcher | `scripts/lib/tmux-worktree-orchestrator.js` | **Modify** (concept-port) | Port to Python using `git worktree` and subprocesses. Keep per-worker branch/worktree, task/handoff/status artifacts, seed-path overlay. Drop tmux and pane management. Replace force cleanup with archive-then-remove. | P1 |
| Worker artifact layout | same file, `buildWorkerArtifacts` | **Adapter** | Reuse the task/handoff/status file idea as durable artifact records; store paths in SQLite and content in a run artifact directory. | P1 |
| Worktree cleanup | `cleanupExisting` | **Reject** (behavior) | No `--force` deletion or branch force-delete without an explicit, logged gate. Preserve failed worktrees for inspection. | P0 |
| Orchestration status view | `scripts/orchestration-status.js` | **Modify** (concept) | Reimplement as factory `status` command backed by SQLite. | P1 |
| Install/manifest machinery | `scripts/install-*`, `manifests/` | **Reject** (runtime) | Not needed to run the factory. Manifests may inform vendoring lists but are not a runtime dependency. | — |
| Package-manager detection | `scripts/lib/package-manager.js` | **Modify** (concept) | Useful for validation command discovery; BEAST already has broader language detection, so prefer BEAST. | P3 |
| Codemap scripts | `scripts/codemaps/` | **Reject** (initial) | Not required for the core pipeline. | P3 |

### 2.8 MCP and external integrations

| Component | Existing source | Strategy | Required adaptation | Priority |
|---|---|---|---|---|
| MCP server catalog (24) | `mcp-configs/` | **Direct** (reference) | Keep as a catalog of optional integrations. Do not enable by default. Each server needs an explicit capability and security review. | P3 |
| External multi-model commands | `commands/multi-*.md` | **Reject** (initial) | Provider and credential assumptions outside current scope. | P3 |

---

## 3. Tool-name mapping (ECC prompt vocabulary to factory capabilities)

ECC prompts refer to host tool names. The factory must translate them explicitly, and must never silently grant a capability a prompt assumes.

| ECC name | Factory capability | BEAST implementation | Policy notes |
|---|---|---|---|
| `Read` | `read_file` | `ReadFileTool` | Workspace-contained; size-limited |
| `Write` | `write_file` | `WriteFileTool` | Approval or scoped policy; snapshots original |
| `Edit` | `edit_file` | `EditFileTool` | Approval or scoped policy; exact-match edit |
| `Grep` | `search_files` | `SearchFilesTool` | Read-only |
| `Glob` | `list_files` | `ListFilesTool` | Read-only |
| `Bash` | `run_command` | `RunCommandTool` | Approval/policy; timeout; output cap; no shell sandbox |
| (none) | `project_info` | `ProjectInfoTool` | Read-only; available when intelligence is enabled |
| `Task` / subagent spawn | factory task dispatch | factory scheduler | ECC has no such tool; do not emulate it inside a prompt |
| `WebFetch` / `WebSearch` | not enabled initially | — | Separate capability and approval model required |
| MCP tools | per-server adapter | — | Opt-in only; not part of Phase 1–3 |

**Rule:** if an ECC role references a tool that the factory has not mapped, the compiler marks the role as degraded and records the missing capability. It does not silently drop the instruction.

---

## 4. Attribution and vendoring policy

1. **Pin the snapshot.** Vendor ECC at commit `fce4513` (or a later approved commit) into `third_party/ecc/`.
2. **Preserve the license.** Include ECC's MIT `LICENSE` verbatim and a `NOTICE` file stating the source repository, commit, date, and that the snapshot is unmodified.
3. **Read-only.** The factory never writes to `third_party/ecc/`. Local extensions live in factory-owned directories.
4. **No re-clone.** Do not clone ECC again. Refresh by copying a reviewed snapshot and updating the pin.
5. **No relicensing.** The factory's own license does not override ECC's MIT terms for the vendored subset.
6. **Record derivations.** If a concept is ported (for example the worktree launcher), note the source file in the new module's header and in this matrix.

If the project owner prefers runtime reference over vendoring, the same rules apply with `ECC_ROOT` configured and a recorded commit check. Vendoring is recommended because it makes runs reproducible.

---

## 5. What not to reuse, and why

| Rejected item | Reason |
|---|---|
| tmux runtime | Not portable to Windows; factory uses direct subprocesses and Git worktrees. |
| `sql.js` state store | Node-only dependency; wrong schema for task DAGs and gates. |
| Claude Code hook stdin contract | Host-specific; factory event bus is the integration point. |
| Fail-open hooks | Unacceptable for security/audit gates. |
| Prompt-only orchestration as scheduler | No durable state, retries, gates, or merge semantics. |
| ECC install/update machinery | Solves a different problem (installing ECC into hosts). |
| Host-specific mirrors | Duplicated subsets with drift risk. |
| Yolo/auto-approve profiles | Unsafe default for unattended code execution. |
| `chief-of-staff` and non-SDLC roles | Out of scope for a software factory. |

---

## 6. Minimum viable ECC subset for the first vertical slice

Phase 1–3 should vendor only what is needed, then expand:

**Roles (8):** `planner`, `tdd-guide`, `code-reviewer`, `security-reviewer`, `build-error-resolver`, `doc-updater`, `refactor-cleaner`, `architect`.

**Workflow templates (4):** plan, implement/TDD, review, verify/quality-gate.

**Skills (6):** `tdd-workflow`, `verification-loop`, `security-review`, `python-patterns` or the matching language skill, `python-testing` or the matching test skill, `agentic-engineering` (design reference).

**Rules (5):** `common/coding-style.md`, `common/testing.md`, `common/code-review.md`, `common/security.md`, `common/git-workflow.md`.

**Concepts (2):** worktree launcher layout, profile-gated lifecycle events.

This subset is intentionally small. Every additional asset must justify model-context cost and maintenance.

---

## 7. Decision summary

- **Reuse as data:** agents, commands, skills, rules, MCP catalog.
- **Reuse through adapters:** role compilation, workflow templates, tool mapping, review/security gates.
- **Port concepts to Python:** lifecycle events, profile gating, worktree orchestration, governance events.
- **Reject:** tmux runtime, `sql.js` store, hook scripts as-is, host mirrors, external multi-model commands, fail-open behavior, force cleanup.

The ECC contribution is mostly **knowledge and structure**, not runtime. The factory's value is the durable, gated, auditable control plane that ECC deliberately does not provide.
