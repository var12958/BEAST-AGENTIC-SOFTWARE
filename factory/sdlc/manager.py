"""Persist and gate the major stages of a complete SDLC."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Sequence

from factory.errors import ExecutionError, StateTransitionError, StorageError
from factory.sdlc.artifacts import (
    ArchitectureArtifact,
    DecompositionArtifact,
    RequirementsArtifact,
    ReviewFinding,
    SecurityFinding,
)
from factory.schemas.enums import EventType
from factory.storage.store import ArtifactRecord, FactoryStore

Clock = Callable[[], datetime]
IdFactory = Callable[[str], str]


class SdlcManager:
    """Durable requirements, design, decomposition, review, and security state."""

    def __init__(
        self,
        store: FactoryStore,
        *,
        clock: Clock | None = None,
        id_factory: IdFactory | None = None,
    ) -> None:
        self.store = store
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._id_factory = id_factory or (
            lambda prefix: f"{prefix}-{__import__('uuid').uuid4().hex}"
        )

    def save_requirements(
        self,
        workflow_id: str,
        *,
        description: str,
        functional: Sequence[str] = (),
        non_functional: Sequence[str] = (),
        constraints: Sequence[str] = (),
        assumptions: Sequence[str] = (),
        ambiguities: Sequence[str] = (),
        risks: Sequence[str] = (),
        clarification_questions: Sequence[str] = (),
        revision: int = 1,
        status: str = "draft",
    ) -> ArtifactRecord:
        now = self._now()
        payload = RequirementsArtifact(
            artifact_id=self._id_factory("req"),
            workflow_id=workflow_id,
            revision=revision,
            status=status,
            description=description,
            functional=tuple(functional),
            non_functional=tuple(non_functional),
            constraints=tuple(constraints),
            assumptions=tuple(assumptions),
            ambiguities=tuple(ambiguities),
            risks=tuple(risks),
            clarification_questions=tuple(clarification_questions),
            created_at=now,
            updated_at=now,
        )
        return self._save(payload, workflow_id, "requirements", status, now, revision)

    def approve_requirements(
        self,
        workflow_id: str,
        *,
        artifact_id: str,
        approved: bool,
        actor: str,
        comment: str = "",
    ) -> ArtifactRecord:
        record = self.store.get_artifact(artifact_id)
        if record.kind != "requirements":
            raise StateTransitionError("Artifact is not a requirements document.")
        payload = dict(record.payload)
        target = "approved" if approved else "rejected"
        payload["status"] = target
        payload["updated_at"] = self._now().isoformat()
        updated = self._save_payload(record, payload)
        self.store.append_event(
            workflow_id=workflow_id,
            event_type=EventType.REQUIREMENTS_APPROVED,
            timestamp=self._now(),
            payload={"approved": approved, "actor": actor, "comment": comment},
        )
        return updated

    def save_architecture(
        self,
        workflow_id: str,
        *,
        summary: str,
        components: Sequence[dict[str, object]] = (),
        interfaces: Sequence[dict[str, object]] = (),
        data_models: Sequence[dict[str, object]] = (),
        dependencies: Sequence[str] = (),
        technology_choices: Sequence[str] = (),
        security_considerations: Sequence[str] = (),
        deployment_requirements: Sequence[str] = (),
        revision: int = 1,
        status: str = "draft",
    ) -> ArtifactRecord:
        now = self._now()
        payload = ArchitectureArtifact(
            artifact_id=self._id_factory("arch"),
            workflow_id=workflow_id,
            revision=revision,
            status=status,
            summary=summary,
            components=tuple(components),
            interfaces=tuple(interfaces),
            data_models=tuple(data_models),
            dependencies=tuple(dependencies),
            technology_choices=tuple(technology_choices),
            security_considerations=tuple(security_considerations),
            deployment_requirements=tuple(deployment_requirements),
            created_at=now,
            updated_at=now,
        )
        return self._save(payload, workflow_id, "architecture", status, now, revision)

    def approve_architecture(
        self,
        workflow_id: str,
        *,
        artifact_id: str,
        approved: bool,
        actor: str,
        comment: str = "",
    ) -> ArtifactRecord:
        record = self.store.get_artifact(artifact_id)
        if record.kind != "architecture":
            raise StateTransitionError("Artifact is not an architecture document.")
        payload = dict(record.payload)
        payload["status"] = "approved" if approved else "rejected"
        payload["updated_at"] = self._now().isoformat()
        updated = self._save_payload(record, payload)
        self.store.append_event(
            workflow_id=workflow_id,
            event_type=EventType.ARCHITECTURE_APPROVED,
            timestamp=self._now(),
            payload={"approved": approved, "actor": actor, "comment": comment},
        )
        return updated

    def save_decomposition(
        self,
        workflow_id: str,
        *,
        tasks: Sequence[Any],
        max_parallel: int = 1,
        revision: int = 1,
    ) -> ArtifactRecord:
        now = self._now()
        payload = DecompositionArtifact(
            artifact_id=self._id_factory("dag"),
            workflow_id=workflow_id,
            revision=revision,
            status="draft",
            tasks=tuple(tasks),
            max_parallel=max_parallel,
            created_at=now,
            updated_at=now,
        )
        payload.validate_dag()
        record = self._save(payload, workflow_id, "decomposition", "draft", now, revision)
        self.store.append_event(
            workflow_id=workflow_id,
            event_type=EventType.TASK_DAG_CREATED,
            timestamp=now,
            payload={"task_count": len(payload.tasks), "revision": revision},
        )
        return record

    def save_review_findings(
        self,
        workflow_id: str,
        findings: Sequence[ReviewFinding],
    ) -> tuple[ArtifactRecord, ...]:
        return self._save_findings(workflow_id, "review", findings)

    def save_security_findings(
        self,
        workflow_id: str,
        findings: Sequence[SecurityFinding],
    ) -> tuple[ArtifactRecord, ...]:
        return self._save_findings(workflow_id, "security", findings)

    def save_test_run(
        self,
        workflow_id: str,
        *,
        command_result: Any,
        stage: str = "validation",
    ) -> ArtifactRecord:
        now = self._now()
        payload = dict(command_result.to_dict())
        payload["stage"] = stage
        record = self.store.save_artifact(
            artifact_id=self._id_factory("test"),
            workflow_id=workflow_id,
            kind="test_run",
            status="passed" if command_result.exit_code == 0 else "failed",
            payload=payload,
            created_at=now,
        )
        self.store.append_event(
            workflow_id=workflow_id,
            event_type=EventType.TEST_RUN_COMPLETED,
            timestamp=now,
            payload={
                "exit_code": command_result.exit_code,
                "timed_out": command_result.timed_out,
                "duration_seconds": command_result.duration_seconds,
            },
        )
        return record

    def save_documentation(
        self,
        workflow_id: str,
        *,
        summary: str,
        files: Sequence[str] = (),
        known_limitations: Sequence[str] = (),
    ) -> ArtifactRecord:
        now = self._now()
        payload = {
            "summary": summary,
            "files": list(files),
            "known_limitations": list(known_limitations),
            "created_at": now.isoformat(),
        }
        record = self.store.save_artifact(
            artifact_id=self._id_factory("docs"),
            workflow_id=workflow_id,
            kind="documentation",
            status="complete",
            payload=payload,
            created_at=now,
        )
        self.store.append_event(
            workflow_id=workflow_id,
            event_type=EventType.DOCUMENTATION_COMPLETED,
            timestamp=now,
            payload={"file_count": len(files)},
        )
        return record

    def record_final_approval(
        self,
        workflow_id: str,
        *,
        approved: bool,
        actor: str,
        comment: str = "",
    ) -> ArtifactRecord:
        now = self._now()
        payload = {
            "approved": approved,
            "actor": actor,
            "comment": comment,
            "decided_at": now.isoformat(),
        }
        record = self.store.save_artifact(
            artifact_id=self._id_factory("final"),
            workflow_id=workflow_id,
            kind="final_approval",
            status="approved" if approved else "rejected",
            payload=payload,
            created_at=now,
        )
        return record

    def _save_findings(
        self,
        workflow_id: str,
        kind: str,
        findings: Sequence[Any],
    ) -> tuple[ArtifactRecord, ...]:
        now = self._now()
        records = []
        with self.store.transaction() as connection:
            for finding in findings:
                record = self.store.save_artifact(
                    artifact_id=getattr(finding, "finding_id", self._id_factory(kind)),
                    workflow_id=workflow_id,
                    kind=kind,
                    status="open",
                    payload=finding.model_dump(mode="json"),
                    created_at=now,
                    revision=1,
                    connection=connection,
                )
                records.append(record)
            self.store.append_event(
                workflow_id=workflow_id,
                event_type=(
                    EventType.SECURITY_REVIEW_COMPLETED
                    if kind == "security"
                    else EventType.REVIEW_COMPLETED
                ),
                timestamp=now,
                payload={"finding_count": len(findings), "kind": kind},
                connection=connection,
            )
        return tuple(records)

    def require_no_blocking_findings(
        self,
        workflow_id: str,
        *,
        security: bool = True,
        accepted: bool = True,
    ) -> None:
        kinds = ("review", "security") if security else ("review",)
        blocking: list[dict[str, object]] = []
        for kind in kinds:
            for record in self.store.list_artifacts(workflow_id, kind=kind):
                payload = record.payload
                if payload.get("accepted") is True:
                    continue
                if payload.get("severity") in {"high", "critical"}:
                    blocking.append(
                        {"finding_id": payload.get("finding_id"), "severity": payload.get("severity")}
                    )
        if blocking and not accepted:
            raise ExecutionError(
                "Blocking review or security findings remain unresolved.",
                context={"blocking": blocking},
            )

    def _save(
        self,
        payload: Any,
        workflow_id: str,
        kind: str,
        status: str,
        now: datetime,
        revision: int,
    ) -> ArtifactRecord:
        record = self.store.save_artifact(
            artifact_id=payload.artifact_id,
            workflow_id=workflow_id,
            kind=kind,
            status=status,
            payload=payload.model_dump(mode="json"),
            created_at=now,
            revision=revision,
        )
        return record

    def _save_payload(
        self, record: ArtifactRecord, payload: dict[str, object]
    ) -> ArtifactRecord:
        updated_at = datetime.fromisoformat(str(payload["updated_at"]))
        return self.store.update_artifact(
            record.artifact_id,
            status=str(payload["status"]),
            payload=payload,
            updated_at=updated_at,
        )

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ExecutionError("The SDLC clock must return an aware datetime.")
        return now


__all__ = ["SdlcManager"]
