"""Composition root: wires settings, storage, analyzers, agents, workflow and services."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from codesentinel.agents.analysts import (
    ArchitectureAgent,
    BugHunterAgent,
    CodeQualityAgent,
    CompatibilityAgent,
    PerformanceAgent,
)
from codesentinel.agents.base import BaseAgent
from codesentinel.agents.orchestrator import OrchestratorAgent
from codesentinel.agents.repair_agent import RepairAgent
from codesentinel.agents.review_agent import ReviewAgent
from codesentinel.agents.test_agent import TestAgent
from codesentinel.analyzers.engine import StaticAnalysisEngine
from codesentinel.core.config import (
    AuditSettings,
    RepairSettings,
    SandboxSettings,
    Settings,
    WorkflowSettings,
)
from codesentinel.core.logging import get_logger
from codesentinel.core.redaction import register_secret
from codesentinel.plugins.loader import PluginManager
from codesentinel.providers.router import ProviderRouter
from codesentinel.repair.engine import RepairEngine
from codesentinel.repair.worktree import WorktreeManager
from codesentinel.reporting.builder import ReportBuilder
from codesentinel.sandbox.runner import SandboxPolicy, SandboxRunner
from codesentinel.services.audit_service import AuditService
from codesentinel.services.config_service import ConfigService, SystemService
from codesentinel.services.events import EventBus
from codesentinel.services.finding_service import FindingService
from codesentinel.services.project_service import ProjectService
from codesentinel.services.repair_service import RepairService
from codesentinel.services.report_service import ReportService
from codesentinel.storage.db import Database
from codesentinel.storage.models import ModelProvider
from codesentinel.storage.repositories import ConfigRepository, ProviderRepository
from codesentinel.testing.runner import TestRunner
from codesentinel.workflow.engine import WorkflowEngine

log = get_logger(__name__)

_SECTION_MODELS: dict[str, type[BaseModel]] = {
    "audit": AuditSettings,
    "repair": RepairSettings,
    "sandbox": SandboxSettings,
    "workflow": WorkflowSettings,
}


def apply_runtime_overrides(settings: Settings, db: Database) -> None:
    """Apply persisted runtime overrides (from ``codesentinel config set``) onto settings."""
    try:
        with db.session() as s:
            rows = ConfigRepository(s).all()
    except Exception as exc:
        log.debug("no runtime overrides loaded: %s", exc)
        return
    for key, value in rows.items():
        if not key.startswith("override:"):
            continue
        path = key[len("override:") :]
        if "." not in path:
            continue
        section, field = path.split(".", 1)
        model_cls = _SECTION_MODELS.get(section)
        if model_cls is None or field not in model_cls.model_fields:
            continue
        current = getattr(settings, section).model_dump()
        current[field] = value.get("value")
        try:
            setattr(settings, section, model_cls.model_validate(current))
        except Exception:
            log.warning("ignoring invalid runtime override %s", path)


class AppContainer:
    """Holds all long-lived components. CLI and API both talk only to the services here."""

    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        router: ProviderRouter,
        sandbox: SandboxRunner,
    ) -> None:
        self.settings = settings
        self.db = db
        self.router = router
        self.sandbox = sandbox
        self.events = EventBus(persist=self._persist_event)
        self.analyzers = StaticAnalysisEngine()
        self.sandbox_policy = SandboxPolicy.from_settings(settings.sandbox)
        self.test_runner = TestRunner(sandbox, self.sandbox_policy)
        self.worktrees = WorktreeManager(
            settings.resolved_data_dir() / "workspaces",
            keep_worktrees=settings.repair.keep_worktrees,
        )
        self.report_builder = ReportBuilder(db, settings)

        self.orchestrator = OrchestratorAgent()
        self.architecture_agent = ArchitectureAgent()
        self.analysis_agents: list[BaseAgent] = [
            BugHunterAgent(),
            CompatibilityAgent(),
            PerformanceAgent(),
            CodeQualityAgent(),
        ]
        self.repair_agent = RepairAgent()
        self.review_agent = ReviewAgent()
        self.test_agent = TestAgent(self.test_runner)
        self.repair_engine = RepairEngine(
            settings=settings.repair,
            audit_settings=settings.audit,
            sandbox=sandbox,
            test_runner=self.test_runner,
            router=router,
            worktrees=self.worktrees,
            repair_agent=self.repair_agent,
            review_agent=self.review_agent,
            test_agent=self.test_agent,
            sandbox_policy=self.sandbox_policy,
        )
        self.workflow = WorkflowEngine(self)
        self.plugins = PluginManager(self)
        self.background_tasks: set[asyncio.Task[Any]] = set()

        self.projects = ProjectService(self)
        self.audits = AuditService(self)
        self.findings = FindingService(self)
        self.repairs = RepairService(self)
        self.reports = ReportService(self)
        self.config = ConfigService(self)
        self.system = SystemService(self)

    def _persist_event(
        self, event_type: str, task_id: str | None, payload: dict[str, Any]
    ) -> int | None:
        from codesentinel.storage.models import EventLog
        from codesentinel.storage.repositories import EventRepository

        with self.db.session() as s:
            row = EventLog(task_id=task_id, type=event_type, payload=payload)
            EventRepository(s).add(row)
            return row.id

    def sync_provider_metadata(self) -> None:
        with self.db.session() as s:
            repo = ProviderRepository(s)
            for cfg in self.settings.models.providers:
                repo.upsert(
                    ModelProvider(
                        id=cfg.id,
                        name=cfg.id,
                        type=cfg.type,
                        base_url=cfg.base_url,
                        model=cfg.model,
                        enabled=cfg.enabled,
                        config_json={
                            "temperature": cfg.temperature,
                            "timeout_s": cfg.timeout_s,
                            "max_retries": cfg.max_retries,
                            "max_tokens": cfg.max_tokens,
                        },
                    )
                )

    def close(self) -> None:
        for task in list(self.background_tasks):
            task.cancel()
        self.db.dispose()


def build_container(
    settings: Settings | None = None,
    *,
    db: Database | None = None,
    router: ProviderRouter | None = None,
    sandbox: SandboxRunner | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    load_plugins: bool = True,
) -> AppContainer:
    settings = settings or Settings.load()
    settings.ensure_dirs()
    for secret in settings.secret_values():
        register_secret(secret)
    database = db or Database(settings.resolved_database_url())
    from codesentinel.core.leases import exclusive

    with exclusive(settings.resolved_data_dir(), "boot:database"):
        database.create_all()
    apply_runtime_overrides(settings, database)
    settings.register_secrets()
    provider_router = router or ProviderRouter(settings.models, transport=transport)
    sandbox_runner = sandbox or SandboxRunner(
        audit_log_path=settings.resolved_data_dir() / "logs" / "sandbox_audit.jsonl"
    )
    container = AppContainer(
        settings=settings, db=database, router=provider_router, sandbox=sandbox_runner
    )
    container.sync_provider_metadata()
    if load_plugins:
        container.plugins.load()
    return container


def default_reports_dir(settings: Settings) -> Path:
    path = settings.resolved_data_dir() / "reports"
    path.mkdir(parents=True, exist_ok=True)
    return path
