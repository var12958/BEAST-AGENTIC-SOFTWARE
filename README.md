# Agentic Software Factory- BEAST

**An Autonomous, Multi-Agent Software Development Lifecycle Platform**

Agentic Software Factory is an AI-powered software engineering platform designed to automate and orchestrate the software development lifecycle through specialised AI agents, autonomous coding capabilities, and intelligent workflow management.

It brings multiple software engineering agents together under a unified control plane, enabling them to collaborate across planning, architecture, development, testing, code review, security analysis, and documentation.

## Core Concept

The platform combines two major capabilities:

- **Specialised AI Agents** — A collection of purpose-built software engineering agents designed to handle different stages of the software development lifecycle.
- **BEAST** — The autonomous coding engine that provides Ollama model integration, development tools, project intelligence, code operations, validation, change tracking, and bounded autonomy.

Agentic Software Factory provides the orchestration layer that connects these capabilities into a unified development system.

It introduces:

- Centralised agent registry and discovery.
- Dependency-aware task scheduling.
- Multi-agent workflow orchestration.
- Persistent task state and execution tracking.
- Human-in-the-loop approval gates.
- Isolated worktree-based execution.
- Agent handoffs and collaboration.
- Code review and merge workflows.
- Failure handling and recovery.
- Append-only execution audit trails.

## Specialised AI Agent Ecosystem

The platform currently includes **25 registered specialised agents**, organised across software engineering disciplines.

| Category | Agents |
|---|---:|
| Planning and Requirements | 1 |
| Software Architecture | 1 |
| Development and Implementation | 7 |
| Testing and QA | 2 |
| Code Review | 8 |
| Security Review | 1 |
| Documentation | 2 |
| Cross-cutting Operations | 3 |
| **Total** | **25** |

The agents are designed to perform specialised responsibilities rather than relying on a single general-purpose coding assistant.

## Technology Stack

- **Python** — Core platform and orchestration.
- **BEAST** — Autonomous coding and execution engine.
- **Ollama** — Local-first LLM inference.
- **Pydantic** — Data validation and structured models.
- **PyYAML / TOML** — Configuration management.
- **Pytest** — Automated testing.
- **Git Worktrees** — Isolated development workflows.

## Quick Start (Windows PowerShell)

Clone the repository and navigate into the project:

```powershell
git clone https://github.com/var12958/BEAST-AGENTIC-SOFTWARE.git
cd BEAST-AGENTIC-SOFTWARE
```

Install dependencies:

```powershell
python -m pip install -e ".[dev]"
```

Run the system diagnostics:

```powershell
python -m factory doctor
```

View registered agents:

```powershell
python -m factory agents dashboard
```

View the dashboard in JSON format:

```powershell
python -m factory agents dashboard --json
```

Inspect BEAST integration:

```powershell
python -m factory beast inspect
```

Run the test suite:

```powershell
python -m pytest
```

## Project Architecture

```text
                 AGENTIC SOFTWARE FACTORY
                           |
                    CONTROL PLANE
                           |
          +----------------+----------------+
          |                |                |
     Agent Registry   Workflow Engine   Task Scheduler
          |                |                |
          +----------------+----------------+
                           |
                 SPECIALISED AI AGENTS
                           |
       +---------+---------+---------+---------+
       |         |         |         |         |
     Planner  Architect  Developer  Reviewer  Security
       |         |         |         |         |
       +---------+---------+---------+---------+
                           |
                    BEAST ENGINE
                           |
             +-------------+-------------+
             |             |             |
          Ollama         Tools       Project
           Models      & Execution  Intelligence
             |             |             |
             +-------------+-------------+
                           |
                 SOFTWARE WORKSPACE
                           |
              Code • Tests • Reviews
                 Validation • Audit
```

## Development Status

**Phases 0–9: Implemented and documented.**

The platform includes its core orchestration architecture, specialised agent registry, task management, scheduling, approval workflows, execution integration, and audit capabilities.

Real-model repository implementation remains separately gated and explicitly reported. Task completion and successful code validation are treated as distinct outcomes.

## Project Documentation

Detailed technical documentation is available in the `docs/` directory, including:

- Source architecture audit.
- Phase implementation reports.
- Software development lifecycle reports.
- Agent integration and capability mapping.
- Execution and orchestration design.

## Vision

Our vision is to move beyond single-agent coding assistants and build an autonomous software engineering environment where specialised AI agents collaborate, execute tasks, validate changes, and coordinate the software development lifecycle under controlled human supervision.

**One platform. Multiple specialised agents. An autonomous software development lifecycle.**
