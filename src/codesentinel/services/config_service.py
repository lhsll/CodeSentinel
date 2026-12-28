"""Configuration service (runtime-tunable settings) and system diagnostics."""

from __future__ import annotations

import os
import platform
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from codesentinel import __version__
from codesentinel.core.config import (
    AuditSettings,
    RepairSettings,
    SandboxSettings,
    WorkflowSettings,
)
from codesentinel.core.enums import Severity
from codesentinel.core.errors import ConfigError, NotFoundError
from codesentinel.sandbox.runner import SandboxPolicy
from codesentinel.storage.repositories import ConfigRepository, ProviderRepository

if TYPE_CHECKING:
    from codesentinel.services.container import AppContainer

_SECTIONS: dict[str, type[BaseModel]] = {
    "audit": AuditSettings,
    "repair": RepairSettings,
    "sandbox": SandboxSettings,
    "workflow": WorkflowSettings,
}


class ConfigService:
    def __init__(self, container: AppContainer) -> None:
        self.container = container

    def get_public(self) -> dict[str, Any]:
        data = self.container.settings.to_public_dict()
        with self.container.db.session() as s:
            overrides = {
                k[len("override:") :]: v.get("value")
                for k, v in ConfigRepository(s).all().items()
                if k.startswith("override:")
            }
        data["runtime_overrides"] = overrides
        return data

    def set_value(self, key: str, value: Any) -> dict[str, Any]:
        if key in {
            "sandbox.allowed_env",
            "sandbox.allow_network",
            "sandbox.require_network_isolation",
            "repair.require_review",
            "repair.allow_ai_patches",
            "repair.run_tests",
        }:
            raise ConfigError("execution policy is not runtime-editable")
        if "." not in key:
            raise ConfigError("config key must look like '<section>.<field>'")
        section, field = key.split(".", 1)
        model_cls = _SECTIONS.get(section)
        if model_cls is None:
            raise ConfigError(
                f"section '{section}' is not runtime-configurable",
                details={"allowed": sorted(_SECTIONS)},
            )
        if field not in model_cls.model_fields:
            raise ConfigError(
                f"unknown setting '{key}'",
                details={"allowed_fields": sorted(model_cls.model_fields)},
            )
        settings = self.container.settings
        current = getattr(settings, section).model_dump()
        current[field] = value
        try:
            new_section = model_cls.model_validate(current)
        except PydanticValidationError as exc:
            raise ConfigError(
                f"invalid value for {key}: {exc.error_count()} validation error(s)"
            ) from exc
        if section == "audit" and field == "severity_threshold":
            try:
                Severity.from_label(str(value))
            except ValueError as exc:
                raise ConfigError(f"invalid severity threshold: {value}") from exc
        with self.container.db.session() as s:
            ConfigRepository(s).set(
                f"override:{key}", {"value": value, "updated_at": datetime.now(UTC).isoformat()}
            )
        setattr(settings, section, new_section)
        self._apply_runtime(section)
        return self.get_public()

    def _apply_runtime(self, section: str) -> None:
        c = self.container
        if section == "repair":
            c.repair_engine.settings = c.settings.repair
            c.worktrees.keep_worktrees = c.settings.repair.keep_worktrees
        elif section == "sandbox":
            policy = SandboxPolicy.from_settings(c.settings.sandbox)
            c.repair_engine.sandbox_policy = policy
            c.test_runner.policy = policy
            c.sandbox_policy = policy

    def providers(self) -> dict[str, Any]:
        with self.container.db.session() as s:
            rows = ProviderRepository(s).list()
            providers = []
            for p in rows:
                cfg = self.container.settings.provider_by_id(p.id)
                providers.append(
                    {
                        "id": p.id,
                        "name": p.name,
                        "type": p.type,
                        "base_url": p.base_url,
                        "model": p.model,
                        "enabled": p.enabled,
                        "config": p.config_json,
                        "api_key_set": bool(cfg is not None and cfg.api_key),
                    }
                )
        return {"providers": providers, "router": self.container.router.status()}


class SystemService:
    def __init__(self, container: AppContainer) -> None:
        self.container = container

    def health(self) -> dict[str, Any]:
        db_ok = self.container.db.ping()
        return {
            "status": "ok" if db_ok else "degraded",
            "version": __version__,
            "database": "ok" if db_ok else "unavailable",
            "providers_available": self.container.router.available_ids,
            "time": datetime.now(UTC).isoformat(),
        }

    async def doctor(self, *, check_providers: bool = False) -> dict[str, Any]:
        c = self.container
        checks: list[dict[str, Any]] = []

        def add(name: str, status: str, detail: str) -> None:
            checks.append({"name": name, "status": status, "detail": detail})

        py_ok = sys.version_info >= (3, 12)
        add("python", "ok" if py_ok else "fail", f"{platform.python_version()} ({sys.executable})")

        data_dir = c.settings.resolved_data_dir()
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=data_dir, prefix=".doctor-", delete=True) as fh:
                fh.write(b"ok")
            add("data_dir", "ok", f"writable: {data_dir}")
        except OSError as exc:
            add("data_dir", "fail", f"not writable: {exc}")

        db_ok = c.db.ping()
        add(
            "database", "ok" if db_ok else "fail", c.settings.resolved_database_url().split("@")[-1]
        )

        for binary in ("git",):
            found = shutil.which(binary)
            add(binary, "ok" if found else "fail", found or "not found on PATH")

        analyzers = []
        for adapter in c.analyzers.adapters:
            reason = adapter.unavailable_reason()
            analyzers.append(
                {
                    "name": adapter.name,
                    "tool": adapter.tool,
                    "available": reason is None,
                    "reason": reason,
                }
            )
        core_ok = all(a["available"] for a in analyzers if a["name"] in ("rules", "ruff"))
        add(
            "analyzers",
            "ok" if core_ok else "warn",
            ", ".join(f"{a['name']}={'on' if a['available'] else 'off'}" for a in analyzers),
        )

        mode = c.sandbox.network_isolation_mode(False)
        add(
            "sandbox_network_isolation",
            "warn",
            f"mode={mode}; trusted fixtures are NOT isolated; Podman requires a live image test",
        )

        providers = c.settings.models.providers
        enabled = [p.id for p in providers if p.enabled]
        status = "ok" if c.router.has_providers() else "warn"
        add(
            "model_providers",
            status,
            f"configured={enabled or []} available={c.router.available_ids}",
        )
        if check_providers and c.router.has_providers():
            health = await c.router.health()
            for h in health:
                add(
                    f"provider:{h.provider_id}",
                    "ok" if h.reachable else "warn",
                    f"{h.detail} ({h.latency_ms} ms)",
                )

        plugins = getattr(c, "plugins", None)
        plugin_count = len(plugins.list()) if plugins is not None else 0
        add("plugins", "ok", f"{plugin_count} plugin(s) loaded")

        try:
            usage = shutil.disk_usage(data_dir)
            add(
                "disk",
                "ok" if usage.free > 200 * 1024 * 1024 else "warn",
                f"{usage.free // (1024 * 1024)} MiB free",
            )
        except OSError as exc:
            add("disk", "warn", str(exc))

        add(
            "alembic",
            "ok" if db_ok else "warn",
            "schema managed by Alembic migrations (alembic upgrade head)",
        )

        failed = [c_ for c_ in checks if c_["status"] == "fail"]
        warned = [c_ for c_ in checks if c_["status"] == "warn"]
        overall = "error" if failed else ("degraded" if warned else "ok")
        return {
            "status": overall,
            "version": __version__,
            "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
            "checks": checks,
            "providers": await c.router.health() if check_providers else [],
            "time": datetime.now(UTC).isoformat(),
        }

    def provider_health(self) -> list[dict[str, Any]]:
        raise NotFoundError("use doctor(check_providers=True) for live provider health")


__all__ = ["ConfigService", "Path", "SystemService", "os"]
