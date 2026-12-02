# Unified Agentic Software Factory Integration Plan

**Audit date:** 2026-12-02  
**Repositories audited:** `Agentic-Software-Factory` and `BEAST`  
**Status:** Source and test audit complete; implementation follows this plan.

## Audit findings

### Factory

- The installable package is `factory*`, with the `asf = factory.cli:entrypoint`
  command and Python 3.11+ support.
- Factory owns persisted workflows, agent/role selection, handoffs, dependency
  scheduling, approvals, workspaces/worktrees, review/merge decisions, and
  audit events.
- Its ECC snapshot currently provides **25 agent definitions**. The dashboard
  reports persisted Factory task states; it does not claim that agents run
  simultaneously.
- `factory.integrations.beast` currently imports BEAST modules by temporarily
  adding a configured sibling source directory to `sys.path`. That path is
  `../BEAST` by default and is required by config validation and the CLI.
- Factory has a non-streaming Ollama client and a proposal-based
  `BeastExecutor`. It also already contains `BeastAutonomousExecutor`, which
  composes BEAST's `AutonomousRunner`, `Agent`, task planner, tool registry,
  change tracker, validation, and Factory-selected ECC instructions. The CLI
  currently selects the proposal-based executor rather than this autonomous
  executor.
- Factory settings live in `config/factory.toml` and `config/models.toml`;
  per-role model routing is explicit and cloud roles require opt-in.

### BEAST

- BEAST is a Python 3.11+ package with **46 Python modules** under `beast/`.
- Its source includes the streaming Ollama client and local/cloud Ollama model
  discovery, Textual UI, bounded autonomous planner/runner, task graph,
  project intelligence, read/write/shell tools, approval interfaces,
  validation, change tracking, and workspace protections.
- Its entry point is `asap = beast.entrypoint:main`; its package data includes
  `beast.ui/styles.tcss`.
- BEAST's tests comprise 34 test modules and fixture data. Its own checkout
  has pre-existing local changes in `beast/core/autonomy.py`,
  `tests/test_autonomy.py`, and untracked demo/recording files. These are
  preserved in the source checkout and the package snapshot will include the
  audited working-tree implementation.
- BEAST uses `httpx`, `typer`, `rich`, and `textual`; it also shares Pydantic,
  pytest, and pytest-cov requirements with Factory. The declared constraints
  are compatible. `requirements.txt` has a broader Textual floor than
  `pyproject.toml`; the unified project will honor the stricter declared
  `textual>=8,<9` constraint.
- BEAST is MIT-licensed. Its license and attribution must ship with the
  integrated source.

### Overlap and boundaries

- Both systems have model access, agents, workspace controls, and approval
  concepts. Factory's durable workflow store and scheduler remain the outer
  control plane; BEAST's in-memory task graph and bounded autonomous runner
  remain the inner coding/execution engine.
- Factory's model router remains responsible for role-specific model policy.
  BEAST's Ollama client remains responsible for its streaming/tool-call API
  and model discovery. These APIs are complementary rather than duplicates.
- Factory workspaces/worktrees provide task isolation. BEAST's Workspace,
  tools, and change tracker operate inside the selected Factory workspace.
- Factory approval records remain authoritative. BEAST's tool approval seam
  will continue to consult those records; shell execution remains restricted
  to separately allowlisted and approved validation commands.

## Integration plan

1. **Package layout and provenance:** Copy the actual `beast/` package into
   the Factory repository at its existing top-level import name. Include the
   Textual stylesheet and the MIT license. Keep the BEAST source checkout
   untouched.
2. **Unified distribution:** Update the existing Factory `pyproject.toml` to
   discover both `factory*` and `beast*`, include BEAST runtime dependencies
   and package data, and retain `asf` as the sole installed CLI command.
   Bring BEAST's existing tests and fixture data into the Factory test tree so
   the integrated test suite no longer needs the sibling checkout.
3. **Internal imports:** Replace the external-source loader in active Factory
   integrations with imports of the installed internal `beast` package.
   Preserve the contract/health API where useful, but report the integrated
   package location rather than requiring a source path.
4. **Configuration and model routing:** Remove the sibling BEAST path from
   Factory configuration, defaults, environment overrides, and active
   documentation. Use Factory's existing settings and explicit role policy
   for integrated execution; retain local-first behavior and explicit cloud
   opt-in. Preserve compatible BEAST environment overrides where they remain
   part of BEAST runtime behavior.
5. **Execution composition:** Make the Factory workflow's BEAST executor use
   BEAST's actual bounded `AutonomousRunner`, under Factory's scheduler,
   workspace, approval records, and audit trail. Pass the selected ECC
   agent's instructions and task context into BEAST's agent/planner contexts.
   Preserve the proposal-based executor API for existing callers and tests.
6. **Unified CLI:** Retain existing Factory commands and expose BEAST's model
   discovery, project summary, autonomous launch, and interactive UI through
   `asf`; do not install a second console-script entry point.
7. **Verification:** Run Factory and BEAST tests from the unified repository;
   add focused tests for integrated package loading, model discovery and
   Ollama failures, tool registration, Factory-to-BEAST invocation, agent
   instruction propagation, workspace writes, model routing, sibling-path
   independence, and existing workflow behavior.
8. **Documentation and final audit:** Rewrite the root README for the unified
   product, retain historical reports, update active BEAST installation/path
   instructions, perform editable-install and CLI checks, and search active
   code/configuration for external sibling references.

## Safety and compatibility

- No files in the original BEAST checkout are to be changed or deleted.
- No Factory state, credentials, or user configuration is to be overwritten.
- Factory remains the outer workflow scheduler; BEAST runs one bounded
  autonomous task as its inner execution loop. Parallel execution is described
  only where the scheduler and isolation model actually permit it.
- The integrated package keeps the established `beast.*` import paths and
  APIs where they do not depend on the removed external-source configuration.
- Historical audit and implementation reports remain historical evidence;
  active setup instructions must no longer require a separate BEAST checkout.
