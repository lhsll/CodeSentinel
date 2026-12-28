"""Project routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status

from codesentinel.api.access import project_path
from codesentinel.api.deps import ProjectCreate, get_container
from codesentinel.services.container import AppContainer

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


@router.post("", status_code=status.HTTP_201_CREATED, summary="Register (or refresh) a project")
def create_project(
    request: Request, body: ProjectCreate, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    return container.projects.register(
        project_path(body.path, request.app.state.projects_root), name=body.name
    )


@router.get("", summary="List projects")
def list_projects(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    search: str | None = Query(default=None, max_length=200),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return container.projects.list(page=page, page_size=page_size, search=search)


@router.get("/{project_id}", summary="Project detail")
def get_project(
    project_id: str, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    return container.projects.get(project_id)
