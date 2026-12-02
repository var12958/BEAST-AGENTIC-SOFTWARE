# Agentic Software Factory

**An Autonomous Multi-Agent Software Development Platform**

Agentic Software Factory combines a durable software-delivery control plane
with the integrated BEAST coding and execution engine. It is installed and
operated as one Python application from this repository; a separate BEAST
checkout is not required.

## Unified architecture

- **Factory control plane:** persists workflows, tasks, dependencies,
  approvals, handoffs, execution events, review/merge decisions, and recovery
  state. Its scheduler assigns work only when dependencies and gates permit.
- **BEAST execution engine:** the `beast` package is included in this
  repository. It provides Ollama chat and tool calling, local/cloud model
  discovery, project intelligence, planning, filesystem and shell tools,
  validation, change tracking, and bounded autonomous runs.
- **Agent ecosystem:** Factory discovers the vendored ECC snapshot's
  **25 registered agent definitions** across planning and requirements,
  architecture, implementation, testing, code review, security review,
  documentation, and cross-cutting work. The chosen agent's instructions and
  selected skills are passed into BEAST's execution context.
- **Safety and isolation:** Factory's persisted approvals remain authoritative.
  BEAST writes are gated by task capabilities; shell execution is limited to
  allowlisted validation commands with a separate exact-command approval.
  Worktree tasks are isolated. Shared-workspace tasks run sequentially;
  independent worktree tasks can run concurrently when a workflow requests
  parallelism.

Factory remains the outer scheduler and durable source of task state. BEAST's
bounded planner and runner execute one implementation task at a time; they do
not replace the Factory workflow scheduler or its approval and merge gates.

The BEAST implementation is integrated with its existing `beast.*` package
names. Its MIT license is included at
[`licenses/BEAST-LICENSE.txt`](licenses/BEAST-LICENSE.txt). Historical source
audits and phase reports remain in `docs/`; the current integration plan and
audit findings are recorded in
[`docs/UNIFIED_INTEGRATION_PLAN.md`](docs/UNIFIED_INTEGRATION_PLAN.md).

## Requirements

- Python 3.11 or newer
- Git for worktree isolation and review/merge workflows
- Ollama for model-backed execution; install and start Ollama separately
- At least one installed chat model; tool-capable models are required for
  BEAST autonomous coding
- Ollama Cloud sign-in (`ollama signin`) only when explicitly configured
  cloud models are used

BEAST discovers installed models from Ollama. It does not download models or
store Ollama credentials. Local models remain the default. Cloud models require
`allow_cloud = true` for the relevant role in `config/models.toml`.

## Installation

From the repository root, create/activate a virtual environment as appropriate
for your platform, then install the unified application and development tools:

```powershell
python -m pip install -e ".[dev]"
```

This installs both `factory` and `beast`, their shared dependencies, the BEAST
Textual UI stylesheet, and one console command: `asf`.

## Configuration

- [`config/factory.toml`](config/factory.toml): Factory name, logging, worker
  defaults, ECC snapshot, state, and workspace locations.
- [`config/models.toml`](config/models.toml): per-role Ollama models,
  fallbacks, timeouts, local-first policy, and explicit cloud opt-in.
- `FACTORY_CONFIG`, `FACTORY_LOG_LEVEL`, `FACTORY_MAX_WORKERS`,
  `FACTORY_ECC_SNAPSHOT`, `FACTORY_STATE_DIR`, `FACTORY_WORKSPACES_DIR`, and
  `FACTORY_MODELS` override Factory settings.
- `OLLAMA_HOST` configures the Ollama endpoint for both Factory and BEAST.
  `BEAST_OLLAMA_URL` remains supported for compatibility; `--ollama-url`
  overrides it for a BEAST launch.
- BEAST runtime bounds and cache/log locations can be tuned with its documented
  `BEAST_MAX_*`, `BEAST_TASK_TIMEOUT`, `BEAST_COMMAND_TIMEOUT`,
  `BEAST_CACHE_DIR`, and `BEAST_LOG_DIR` environment settings. The bounded
  defaults remain in effect when these are unset.

Configuration contains no API keys. Ollama Cloud uses the user's Ollama sign-in
and does not expose account credentials to Factory.

## CLI

```powershell
asf --help
asf doctor
asf config validate
asf agents list --json
asf agents dashboard
asf beast inspect
asf beast launch --list-models
asf beast launch --project-summary
asf beast launch --workspace .\my-project
asf beast launch --model qwen3:8b --auto "Add a health endpoint."
```

Factory workflows can use the BEAST autonomous executor after their approval
gates are satisfied:

```powershell
asf workflow create .\workflow.json
asf workflow run <workflow-id> --executor beast --target .\my-project
```

Without `--executor beast`, workflow execution uses the explicitly labelled
dry-run executor. `asf beast launch --auto` starts BEAST's interactive
application directly; each write and command still requires approval.

For BEAST help and debugging:

```powershell
asf beast launch --help
asf beast launch --debug
```

## Testing

Both Factory tests and the BEAST regression suite are included in one test
tree. Run them together:

```powershell
python -m pytest
```

To run either suite separately:

```powershell
python -m pytest tests
python -m pytest tests\beast
```

The unified suite includes integration checks for internal package loading,
Ollama model discovery and connectivity failures, tool registration, Factory
execution in a workspace, agent instruction propagation, model routing, and
the absence of a sibling BEAST path.

## Development

```powershell
python -m pip install -e ".[dev]"
python -m pytest
python -m factory doctor
python -m factory beast inspect
```

Make code changes, tests, and documentation in this repository. Do not edit the
former BEAST checkout to develop the integrated product.

## Deployment

Deploy one Python environment containing this project and its dependencies.
The deployment target must also provide Git when workflows use worktrees and
an accessible Ollama service with the configured models. Keep Factory state
and workspace roots on storage with the required persistence and permissions.
No remote model account or API credential is required for local models.
