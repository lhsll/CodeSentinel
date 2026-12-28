"""Request/response schemas and shared dependencies for the REST API."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import Request
from pydantic import BaseModel, Field

from codesentinel.services.container import AppContainer


def get_container(request: Request) -> AppContainer:
    container: AppContainer = request.app.state.container
    return container


class ProjectCreate(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    name: str | None = Field(default=None, max_length=255)


class AuditCreate(BaseModel):
    project_id: str | None = None
    path: str | None = None
    mode: Literal["audit", "audit_fix"] = "audit"
    start: bool = True
    queue: bool = False
    max_ai_files: int | None = Field(default=None, ge=0, le=200)
    repair: bool | None = None


class StatusUpdate(BaseModel):
    status: str
    reason: str = Field(default="", max_length=1000)


class SuppressRequest(BaseModel):
    reason: str = Field(default="suppressed by user", max_length=1000)


class ConfigUpdate(BaseModel):
    key: str = Field(min_length=3, max_length=128)
    value: Any


class MessageResponse(BaseModel):
    ok: bool = True
    message: str = ""
    data: dict[str, Any] | None = None
