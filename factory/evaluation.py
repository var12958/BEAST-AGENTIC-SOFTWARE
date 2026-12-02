"""Deterministic and real-model evaluation metrics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping


@dataclass(frozen=True, slots=True)
class EvaluationMetrics:
    mode: str
    total_tasks: int
    completed_tasks: int
    failed_tasks: int
    retried_tasks: int
    validation_successes: int
    validation_failures: int
    review_findings: int
    security_findings: int
    duration_seconds: float
    model_usage: Mapping[str, int]

    @property
    def completion_rate(self) -> float:
        return self.completed_tasks / self.total_tasks if self.total_tasks else 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "total_tasks": self.total_tasks,
            "completed_tasks": self.completed_tasks,
            "failed_tasks": self.failed_tasks,
            "retried_tasks": self.retried_tasks,
            "validation_successes": self.validation_successes,
            "validation_failures": self.validation_failures,
            "review_findings": self.review_findings,
            "security_findings": self.security_findings,
            "duration_seconds": self.duration_seconds,
            "model_usage": dict(self.model_usage),
            "completion_rate": self.completion_rate,
        }


def aggregate_metrics(
    *,
    mode: str,
    task_statuses: Iterable[str],
    retried_tasks: int = 0,
    validation_results: Iterable[str] = (),
    review_findings: int = 0,
    security_findings: int = 0,
    duration_seconds: float = 0.0,
    model_usage: Mapping[str, int] | None = None,
) -> EvaluationMetrics:
    statuses = tuple(task_statuses)
    validations = tuple(validation_results)
    return EvaluationMetrics(
        mode=mode,
        total_tasks=len(statuses),
        completed_tasks=sum(status == "completed" for status in statuses),
        failed_tasks=sum(status in {"failed", "blocked", "cancelled"} for status in statuses),
        retried_tasks=max(0, retried_tasks),
        validation_successes=sum(status == "passed" for status in validations),
        validation_failures=sum(status != "passed" for status in validations),
        review_findings=max(0, review_findings),
        security_findings=max(0, security_findings),
        duration_seconds=max(0.0, duration_seconds),
        model_usage=dict(model_usage or {}),
    )


__all__ = ["EvaluationMetrics", "aggregate_metrics"]
