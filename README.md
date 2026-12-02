# Agentic Software Factory

An orchestrated, auditable software factory built from two existing systems:

- **Everything Claude Code (ECC)** — reusable agents, skills, commands, rules, hooks, and workflow knowledge.
- **BEAST** — the local-first coding engine: Ollama model access, tools, project intelligence, validation, change tracking, and bounded autonomy.

The factory adds what neither system provides: a durable control plane, dependency-aware scheduling, explicit task state, human approval gates, isolated worktrees, review and merge workflow, and an append-only audit trail.

**Status:** Phases 0–9 implemented and documented. Real-model repository implementation remains separately gated and explicitly reported.

See `docs/PHASE_0_SOURCE_AUDIT.md` for the evidence-based architecture and `docs/PHASE_1_IMPLEMENTATION_REPORT.md` for the current phase report.

## Quick start (Windows PowerShell)

```powershell
cd C:\Users\Varun\Desktop\Agentic-Software-Factory
python -m pip install -e ".[dev]"
python -m factory doctor
python -m factory ecc list
python -m factory agents dashboard
python -m factory beast inspect
python -m pytest
```

The agent dashboard reads the configured ECC snapshot and model policy at
runtime. It separates registered agent definitions from Factory tasks recorded
as running or validating.

The factory does not modify the original ECC or BEAST repositories. ECC is vendored as read-only data with its MIT license and attribution; BEAST is imported from its configured source path.
