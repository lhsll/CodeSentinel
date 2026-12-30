"""Repair, report and event routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Response

from codesentinel.api.deps import get_container
from codesentinel.services.container import AppContainer

repairs_router = APIRouter(prefix="/api/v1/repairs", tags=["repairs"])
reports_router = APIRouter(prefix="/api/v1/reports", tags=["reports"])
events_router = APIRouter(prefix="/api/v1/events", tags=["events"])


@repairs_router.get("", summary="List repair attempts")
def list_repairs(
    task_id: str | None = None,
    finding_id: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    brief: bool = Query(default=False, description="Newest first, no patches or test logs"),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return container.repairs.list(
        task_id=task_id, finding_id=finding_id, page=page, page_size=page_size, brief=brief
    )


@repairs_router.get("/{repair_id}", summary="Repair attempt detail with patches and test runs")
def get_repair(repair_id: str, container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return container.repairs.get(repair_id)


@repairs_router.get(
    "/{repair_id}/patch",
    summary="Download one verified private patch (never applies it)",
    response_class=Response,
    responses={
        200: {"content": {"text/x-diff": {"schema": {"type": "string", "format": "binary"}}}},
        404: {"description": "Unknown attempt"},
        409: {"description": "Handoff unavailable or digest mismatch"},
    },
)
def download_patch(
    repair_id: str,
    sha256: str | None = Query(default=None, pattern=r"^[0-9a-f]{64}$"),
    container: AppContainer = Depends(get_container),
) -> Response:
    """Recheck stored evidence. Pin the digest from handoff.sha256 on the detail response."""
    item = container.repairs.handoff(repair_id)
    return Response(
        content=item.require(sha256),
        media_type="text/x-diff",
        headers={"Content-Disposition": 'attachment; filename="codesentinel.patch"'},
    )


@reports_router.get("", summary="List reports")
def list_reports(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return container.reports.list(page=page, page_size=page_size)


@reports_router.get("/by-task/{task_id}", summary="Report for a task (built on demand if missing)")
def report_by_task(
    task_id: str, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    return container.reports.ensure_for_task(task_id)


@reports_router.get("/{report_id}", summary="Report detail")
def get_report(report_id: str, container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return container.reports.get(report_id)


@reports_router.get("/{report_id}/compare", summary="Compare two saved reports for one project")
def compare_reports(
    report_id: str,
    baseline: str = Query(min_length=1, max_length=64, description="Baseline report ID"),
    kind: str = Query(default="all", description="all | added | changed | removed | unchanged"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """Compare completed snapshots. Removal means not observed here, not a verified fix."""
    return container.reports.compare(report_id, baseline, kind=kind, page=page, page_size=page_size)


@reports_router.get(
    "/{report_id}/export", summary="Download Markdown, private JSON or counts only (summary)"
)
def export_report(
    report_id: str,
    format: str = Query(default="markdown"),
    container: AppContainer = Depends(get_container),
) -> Response:
    content, media_type, filename = container.reports.export(report_id, format)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@events_router.get("", summary="Query persisted events")
def list_events(
    task_id: str | None = None,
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
