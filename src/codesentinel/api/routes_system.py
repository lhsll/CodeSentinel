"""System routes: health, doctor, configuration, providers, plugins."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from codesentinel.api.deps import ConfigUpdate, get_container
from codesentinel.services.container import AppContainer

router = APIRouter(prefix="/api/v1", tags=["system"])


@router.get("/health", summary="Liveness and dependency health")
def health(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return container.system.health()


@router.get("/doctor", summary="Environment diagnostics")
async def doctor(
    check_providers: bool = False, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    return await container.system.doctor(check_providers=check_providers)


@router.get("/config", summary="Effective configuration (secrets masked)")
def get_config(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return container.config.get_public()


@router.put("/config", summary="Update a runtime-tunable setting")
def update_config(
    body: ConfigUpdate, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    return container.config.set_value(body.key, body.value)


@router.get("/providers", summary="Configured model providers (no secrets)")
def providers(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return container.config.providers()


@router.get("/plugins", summary="Loaded plugins")
def plugins(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return {"plugins": [p.to_dict() for p in container.plugins.list()]}
