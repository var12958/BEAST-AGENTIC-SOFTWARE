# Phase 7 — User Interface

**Status:** PASS for the persisted CLI dashboard; a graphical interface is not implemented.

## Delivered

- `FactoryDashboard` reads persisted workflows, tasks, approvals, and statuses.
- CLI `asf dashboard` emits text or JSON.
- Dashboard includes active/recent workflows and pending approval count.
- No fake progress or disconnected mock backend: snapshot data comes from `FactoryStore`.

## Known limitation

This phase delivered a functional CLI dashboard rather than a web or desktop UI. Advanced DAG and artifact views require a later presentation layer.
