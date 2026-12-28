"""Finding routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from codesentinel.api.deps import StatusUpdate, SuppressRequest, get_container
from codesentinel.services.container import AppContainer

router = APIRouter(prefix="/api/v1/findings", tags=["findings"])


@router.get("", summary="List findings across audits")
def list_findings(
    task_id: str | None = None,
    project_id: str | None = None,
    category: str | None = None,
    severity: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return container.findings.list(
        task_id=task_id,
        project_id=project_id,
        category=category,
        severity=severity,
        status=status_filter,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get("/{finding_id}", summary="Finding detail with evidence, history and repairs")
def get_finding(
    finding_id: str, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    return container.findings.get(finding_id)


@router.patch(
    "/{finding_id}/status",
    summary="Change finding status (validated transition, recorded in history)",
)
def update_finding_status(
    finding_id: str, body: StatusUpdate, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    return container.findings.update_status(
        finding_id, body.status, reason=body.reason, actor="user"
    )


@router.post("/{finding_id}/suppress", summary="Suppress a finding")
def suppress_finding(
    finding_id: str, body: SuppressRequest, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    return container.findings.suppress(finding_id, body.reason)


@router.post("/{finding_id}/repair", summary="Run automatic repair for one confirmed finding")
async def repair_finding(
    finding_id: str, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    return await container.repairs.repair_finding(finding_id, actor="user")
