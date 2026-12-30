"""Serialization helpers shared by the REST API and the CLI (single source of truth)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from codesentinel.core.redaction import redact, redact_obj
from codesentinel.storage.models import (
    AgentExecution,
    AuditReport,
    AuditTask,
    EventLog,
    Finding,
    FindingHistory,
    Patch,
    Project,
    RepairAttempt,
    TestExecution,
    WorkflowExecution,
)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()


def project_to_dict(project: Project, *, audit_count: int | None = None) -> dict[str, Any]:
    profile = project.profile_json or {}
    return {
        "id": project.id,
        "name": project.name,
        "root_path": project.root_path,
        "primary_language": profile.get("primary_language"),
        "languages": profile.get("languages", []),
        "ecosystems": profile.get("ecosystems", []),
        "test_frameworks": profile.get("test_frameworks", []),
        "test_command": profile.get("test_command"),
        "has_tests": profile.get("has_tests"),
        "source_files": profile.get("source_files"),
        "total_lines": profile.get("total_lines"),
        "entry_points": profile.get("entry_points", []),
        "manifests": [m.get("path") for m in profile.get("manifests", [])],
        "dependency_counts": {
            m["path"]: len(m.get("dependencies", [])) + len(m.get("dev_dependencies", []))
            for m in profile.get("manifests", [])
        },
        "git": profile.get("git", {}),
        "created_at": _iso(project.created_at),
        "updated_at": _iso(project.updated_at),
        "last_audit_at": _iso(project.last_audit_at),
        "audit_count": audit_count,
    }


def task_to_dict(task: AuditTask, execution: WorkflowExecution | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": task.id,
        "project_id": task.project_id,
        "status": task.status,
        "mode": task.mode,
        "config": task.config_json or {},
        "summary": task.summary_json or {},
        "error": task.error,
        "created_at": _iso(task.created_at),
        "started_at": _iso(task.started_at),
        "finished_at": _iso(task.finished_at),
    }
    if execution is not None:
        data["workflow"] = workflow_to_dict(execution)
    return data


def workflow_to_dict(execution: WorkflowExecution) -> dict[str, Any]:
    stages = []
    for key, state in (execution.stage_states or {}).items():
        stages.append(
            {
                "key": key,
                "stage": state.get("stage"),
                "status": state.get("status"),
                "started_at": state.get("started_at"),
                "finished_at": state.get("finished_at"),
                "duration_ms": state.get("duration_ms"),
                "attempts": state.get("attempts"),
                "error": state.get("error"),
                "summary": state.get("summary"),
            }
        )
    return {
        "id": execution.id,
        "task_id": execution.task_id,
        "status": execution.status,
        "current_stage": execution.current_stage,
        "degraded": execution.degraded,
        "error": execution.error,
        "stages": stages,
        "created_at": _iso(execution.created_at),
        "updated_at": _iso(execution.updated_at),
    }


def finding_to_dict(
    row: Finding,
    *,
    history: list[FindingHistory] | None = None,
    repairs: list[RepairAttempt] | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": row.id,
        "task_id": row.task_id,
        "project_id": row.project_id,
        "fingerprint": row.fingerprint,
        "rule_id": row.rule_id,
        "title": row.title,
        "category": row.category,
        "severity": row.severity,
        "severity_rationale": row.severity_rationale,
        "confidence": row.confidence,
        "status": row.status,
        "verified": row.verified,
        "location": {
            "path": row.file_path,
            "line": row.line,
            "column": row.column,
            "end_line": row.end_line,
        },
        "snippet": redact(row.snippet) if row.snippet else None,
        "message": redact(row.message),
        "root_cause": row.root_cause,
        "trigger_condition": row.trigger_condition,
        "impact": row.impact,
        "remediation": row.remediation,
        "cwe": row.cwe,
        "tags": list(row.tags or []),
        "source": row.source,
        "validation_method": row.validation_method,
        "validation": row.validation_json or {},
        "evidence": redact_obj(row.evidence_json or []),
        "model_proposed": row.model_proposed,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }
    if history is not None:
        data["history"] = [
            {
                "from": h.from_status,
                "to": h.to_status,
                "reason": h.reason,
                "actor": h.actor,
                "at": _iso(h.created_at),
            }
            for h in history
        ]
    if repairs is not None:
        data["repair_count"] = len(repairs)
        data["latest_repair"] = (
            {
                "id": repairs[-1].id,
                "attempt_no": repairs[-1].attempt_no,
                "status": repairs[-1].status,
                "strategy": repairs[-1].strategy,
            }
            if repairs
            else None
        )
    return data


def patch_to_dict(patch: Patch) -> dict[str, Any]:
    return {
        "id": patch.id,
        "repair_attempt_id": patch.repair_attempt_id,
        "finding_id": patch.finding_id,
        "format": patch.format,
        "content": redact(patch.content),
        "files": list(patch.files or []),
        "lines_added": patch.lines_added,
        "lines_removed": patch.lines_removed,
        "generator": patch.generator,
        "validation": patch.validation_json or {},
        "applied": patch.applied,
        "created_at": _iso(patch.created_at),
    }


def test_to_dict(test: TestExecution) -> dict[str, Any]:
    return {
        "id": test.id,
        "task_id": test.task_id,
        "repair_attempt_id": test.repair_attempt_id,
        "kind": test.kind,
        "command": list(test.command or []),
        "status": test.status,
        "exit_code": test.exit_code,
        "passed": test.passed,
        "failed": test.failed,
        "errors": test.errors,
        "skipped": test.skipped,
        "duration_ms": test.duration_ms,
        "output_excerpt": redact(test.output_excerpt) if test.output_excerpt else None,
        "created_at": _iso(test.created_at),
    }


def repair_brief(attempt: RepairAttempt) -> dict[str, Any]:
    f = attempt.finding
    return {
        "id": attempt.id,
        "task_id": attempt.task_id,
        "finding_id": attempt.finding_id,
        "attempt_no": attempt.attempt_no,
        "status": attempt.status,
        "strategy": redact(attempt.strategy) if attempt.strategy else None,
        "started_at": _iso(attempt.started_at),
        "finished_at": _iso(attempt.finished_at),
        "finding": {"id": f.id, "rule_id": redact(f.rule_id), "title": redact(f.title)}
        if f
        else None,
    }


def repair_to_dict(
    attempt: RepairAttempt,
    *,
    patches: list[Patch] | None = None,
    tests: list[TestExecution] | None = None,
) -> dict[str, Any]:
    return {
        "id": attempt.id,
        "finding_id": attempt.finding_id,
        "task_id": attempt.task_id,
        "attempt_no": attempt.attempt_no,
        "status": attempt.status,
        "strategy": attempt.strategy,
        "error": redact(attempt.error) if attempt.error else None,
        "worktree_path": attempt.worktree_path,
        "test_summary": attempt.test_summary or {},
        "review": redact_obj(attempt.review_json or {}),
        "started_at": _iso(attempt.started_at),
        "finished_at": _iso(attempt.finished_at),
        "patches": [patch_to_dict(p) for p in (patches or [])],
        "tests": [test_to_dict(t) for t in (tests or [])],
    }


def agent_to_dict(row: AgentExecution) -> dict[str, Any]:
    return {
        "id": row.id,
        "task_id": row.task_id,
        "stage": row.stage,
        "agent_name": row.agent_name,
        "status": row.status,
        "provider_id": row.provider_id,
        "model_name": row.model_name,
        "input_summary": row.input_summary or {},
        "output": redact_obj(row.output_json or {}),
        "tokens_in": row.tokens_in,
        "tokens_out": row.tokens_out,
        "latency_ms": row.latency_ms,
        "attempts": row.attempts,
        "degraded": row.degraded,
        "error": redact(row.error) if row.error else None,
        "created_at": _iso(row.created_at),
        "finished_at": _iso(row.finished_at),
    }


def event_to_dict(row: EventLog) -> dict[str, Any]:
    return {
        "id": row.id,
        "task_id": row.task_id,
        "type": row.type,
        "payload": row.payload or {},
        "created_at": _iso(row.created_at),
    }


def report_to_dict(row: AuditReport, *, include_markdown: bool = False) -> dict[str, Any]:
    content = row.content_json or {}
    data: dict[str, Any] = {
        "id": row.id,
        "task_id": row.task_id,
        "format": row.format,
        "project_id": (content.get("project") or {}).get("id"),
        "task_status": (content.get("task") or {}).get("status"),
        "path": row.path,
        "created_at": _iso(row.created_at),
        "summary": content.get("summary", {}),
        "project": content.get("project", {}),
        "content": content,
    }
    if include_markdown:
        data["markdown"] = row.markdown
    return data
