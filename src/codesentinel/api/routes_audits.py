"""Audit task routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status

from codesentinel.api.access import project_path
from codesentinel.api.deps import AuditCreate, get_container
from codesentinel.services.container import AppContainer

router = APIRouter(prefix="/api/v1/audits", tags=["audits"])


@router.post(
    "", status_code=status.HTTP_202_ACCEPTED, summary="Create an audit task (optionally start it)"
)
async def create_audit(
    request: Request, body: AuditCreate, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    task = container.audits.create(
        project_id=body.project_id,
        path=(
            project_path(body.path, request.app.state.projects_root)
            if body.path is not None
            else None
        ),
        mode=body.mode,
        start=False,
        queue=body.queue,
        max_ai_files=body.max_ai_files,
        repair=body.repair,
    )
    if body.start and not body.queue:
        container.audits.start_background(task["id"])
        task = container.audits.get(task["id"])
    return task


@router.get("", summary="List audit tasks")
def list_audits(
    project_id: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return container.audits.list(
        project_id=project_id, status=status_filter, page=page, page_size=page_size
    )


@router.get("/{task_id}", summary="Audit task detail with workflow stage states")
def get_audit(task_id: str, container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return container.audits.get(task_id)


@router.post(
    "/{task_id}/resume",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Resume an interrupted or failed audit",
)
async def resume_audit(
    task_id: str, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    return container.audits.request_resume(task_id)


@router.get("/{task_id}/findings", summary="Findings for an audit task")
def audit_findings(
    task_id: str,
    category: str | None = None,
    severity: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return container.audits.findings(
        task_id,
        category=category,
        severity=severity,
        status=status_filter,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get("/{task_id}/agents", summary="Agent executions for an audit task")
def audit_agents(task_id: str, container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return {"items": container.audits.agents(task_id)}


@router.get("/{task_id}/workflow", summary="Workflow execution state for an audit task")
def audit_workflow(
    task_id: str, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    return container.audits.workflow(task_id)


@router.get("/{task_id}/report", summary="Get (or build on demand) the audit report")
def audit_report(task_id: str, container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return container.reports.ensure_for_task(task_id)


@router.get("/{task_id}/events", summary="Persisted events for an audit task")
def audit_events(
    task_id: str,
    after_id: int | None = None,
    type_prefix: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return {
        "items": container.audits.events(
            task_id, after_id=after_id, type_prefix=type_prefix, limit=limit
        )
    }
