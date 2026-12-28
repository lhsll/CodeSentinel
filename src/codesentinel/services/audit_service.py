"""Audit task lifecycle: creation, background execution, status, resume, events."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any, List

from codesentinel.agents.base import AgentContext
from codesentinel.agents.schemas import TestInput
from codesentinel.core.enums import EventType
from codesentinel.core.errors import ConflictError, NotFoundError, ValidationError
from codesentinel.core.ids import new_id
from codesentinel.core.leases import exclusive
from codesentinel.core.logging import get_logger
from codesentinel.core.redaction import redact
from codesentinel.services.pagination import paginate
from codesentinel.services.serializers import (
    agent_to_dict,
    event_to_dict,
    finding_to_dict,
    task_to_dict,
    workflow_to_dict,
)
from codesentinel.storage.models import AuditTask, TestExecution
from codesentinel.storage.repositories import (
    AgentExecutionRepository,
    EventRepository,
    FindingRepository,
    ProjectRepository,
    RepairRepository,
    TaskRepository,
    WorkflowRepository,
)

if TYPE_CHECKING:
    from codesentinel.services.container import AppContainer

log = get_logger(__name__)
VALID_MODES = ("audit", "audit_fix")


class AuditService:
    def __init__(self, container: AppContainer) -> None:
        self.container = container

    # ---- creation ----------------------------------------------------------
    def create(
        self,
        *,
        project_id: str | None = None,
        path: str | None = None,
        mode: str = "audit",
        start: bool = False,
        queue: bool = False,
        max_ai_files: int | None = None,
        repair: bool | None = None,
    ) -> dict[str, Any]:
        if mode not in VALID_MODES:
            raise ValidationError(f"invalid audit mode: {mode} (expected one of {VALID_MODES})")
        if project_id is None and path is None:
            raise ValidationError("either project_id or path is required")
        if project_id is None:
            if path is None:
                raise ValidationError("either project_id or path is required")
            project = self.container.projects.register(path)
            project_id = project["id"]
        else:
            self.container.projects.get(project_id)  # raises NotFoundError
        if mode == "audit_fix" and repair is False:
            mode = "audit"
        config: dict[str, Any] = {"queued": True} if queue else {}
        if max_ai_files is not None:
            config["max_ai_files"] = max_ai_files
        with self.container.db.session() as s:
            task = AuditTask(
                id=new_id("task"),
                project_id=project_id,
                status="pending",
                mode=mode,
                config_json=config,
            )
            TaskRepository(s).add(task)
            data = task_to_dict(task)
        self.container.events.publish(
            EventType.TASK_CREATED,
            data["id"],
            {"task_id": data["id"], "project_id": project_id, "mode": mode},
        )
        if start and not queue:
            self.start_background(data["id"])
        return data

    # ---- execution ---------------------------------------------------------
    async def run(self, task_id: str) -> dict[str, Any]:
        """Run the workflow to completion (awaited)."""
        await self.container.workflow.run(task_id)
        return self.get(task_id)

    async def resume(self, task_id: str) -> dict[str, Any]:
        await self.container.workflow.resume(task_id)
        return self.get(task_id)

    def start_background(self, task_id: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError as exc:
            raise ValidationError("no running event loop for background execution") from exc
        task = loop.create_task(self._background(task_id, resume=False))
        self.container.background_tasks.add(task)
        task.add_done_callback(self.container.background_tasks.discard)

    def request_resume(self, task_id: str) -> dict[str, Any]:
        with exclusive(self.container.settings.resolved_data_dir(), task_id):
            detail = self.get(task_id)
            if detail["status"] in {"completed", "cancelled"}:
                raise ConflictError("Cannot resume a terminal task")
            self.resume_background(task_id)
            return detail

    def resume_background(self, task_id: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError as exc:
            raise ValidationError("no running event loop for background execution") from exc
        task = loop.create_task(self._background(task_id, resume=True))
        self.container.background_tasks.add(task)
        task.add_done_callback(self.container.background_tasks.discard)

    async def _background(self, task_id: str, *, resume: bool) -> None:
        try:
            if resume:
                await self.container.workflow.resume(task_id)
            else:
                await self.container.workflow.run(task_id)
        except ConflictError as exc:
            log.info("background run skipped for %s: %s", task_id, exc.message)
        except Exception as exc:
            log.exception("background workflow failed for %s", task_id)
            try:
                with self.container.db.session() as s:
                    task = TaskRepository(s).get(task_id)
                    if task is not None and task.status == "running":
                        task.status = "failed"
                        task.error = redact(f"{type(exc).__name__}: {exc}")[:1000]
            except Exception:  # pragma: no cover - database may be unavailable
                log.error("could not record background failure for %s", task_id)
            self.container.events.publish(
                EventType.ERROR, task_id, {"message": redact(f"{type(exc).__name__}: {exc}")[:500]}
            )

    async def wait_background(self, max_wait: float | None = None) -> None:
        if self.container.background_tasks:
            await asyncio.wait(list(self.container.background_tasks), timeout=max_wait)

    # ---- queries -----------------------------------------------------------
    def get(self, task_id: str) -> dict[str, Any]:
        with self.container.db.session() as s:
            task = TaskRepository(s).get(task_id)
            if task is None:
                raise NotFoundError(f"audit task not found: {task_id}")
            execution = WorkflowRepository(s).get_latest_for_task(task_id)
            data = task_to_dict(task, execution)
            repo = FindingRepository(s)
            rows, total = repo.list(task_id=task_id, limit=100000)
            by_severity: dict[str, int] = {}
            by_status: dict[str, int] = {}
            for row in rows:
                by_severity[row.severity] = by_severity.get(row.severity, 0) + 1
                by_status[row.status] = by_status.get(row.status, 0) + 1
            data["finding_counts"] = {
                "total": total,
                "by_severity": dict(sorted(by_severity.items())),
                "by_status": dict(sorted(by_status.items())),
            }
            return data

    def list(
        self,
        *,
        project_id: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        page = max(1, page)
        page_size = max(1, min(page_size, 100))
        with self.container.db.session() as s:
            repo = TaskRepository(s)
            rows, total = repo.list(
                project_id=project_id, status=status, offset=(page - 1) * page_size, limit=page_size
            )
            wf = WorkflowRepository(s)
            items = []
            for row in rows:
                execution = wf.get_latest_for_task(row.id)
                item = task_to_dict(row)
                if execution is not None:
                    item["workflow_status"] = execution.status
                    item["current_stage"] = execution.current_stage
                items.append(item)
        return paginate(items, total, page, page_size)

    def findings(
        self,
        task_id: str,
        *,
        category: str | None = None,
        severity: str | None = None,
        status: str | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        page = max(1, page)
        page_size = max(1, min(page_size, 200))
        with self.container.db.session() as s:
            task = TaskRepository(s).get(task_id)
            if task is None:
                raise NotFoundError(f"audit task not found: {task_id}")
            rows, total = FindingRepository(s).list(
                task_id=task_id,
                category=category,
                severity=severity,
                status=status,
                search=search,
                offset=(page - 1) * page_size,
                limit=page_size,
            )
            rrepo = RepairRepository(s)
            items = [finding_to_dict(r, repairs=rrepo.list_attempts(finding_id=r.id)) for r in rows]
        return paginate(items, total, page, page_size)

    def events(
        self,
        task_id: str | None = None,
        *,
        after_id: int | None = None,
        type_prefix: str | None = None,
        limit: int = 200,
    ) -> List[dict[str, Any]]:
        with self.container.db.session() as s:
            rows = EventRepository(s).list(
                task_id=task_id,
                after_id=after_id,
                type_prefix=type_prefix,
                limit=max(1, min(limit, 1000)),
            )
            return [event_to_dict(r) for r in rows]

    def agents(self, task_id: str) -> List[dict[str, Any]]:
        with self.container.db.session() as s:
            if TaskRepository(s).get(task_id) is None:
                raise NotFoundError(f"audit task not found: {task_id}")
            return [agent_to_dict(r) for r in AgentExecutionRepository(s).list_by_task(task_id)]

    def workflow(self, task_id: str) -> dict[str, Any]:
        with self.container.db.session() as s:
            if TaskRepository(s).get(task_id) is None:
                raise NotFoundError(f"audit task not found: {task_id}")
            execution = WorkflowRepository(s).get_latest_for_task(task_id)
            if execution is None:
                raise NotFoundError(f"no workflow execution for task: {task_id}")
            return workflow_to_dict(execution)

    async def run_tests(self, task_id: str) -> dict[str, Any]:
        with exclusive(self.container.settings.resolved_data_dir(), task_id):
            return await self._run_tests(task_id)

    async def _run_tests(self, task_id: str) -> dict[str, Any]:
        container = self.container
        detail = self.get(task_id)
        with container.db.session() as s:
            project = ProjectRepository(s).get(detail["project_id"])
            if project is None:
                raise NotFoundError(f"project not found for task: {task_id}")
            profile = dict(project.profile_json or {})
            root = Path(project.root_path)
        command = profile.get("test_command")
        if not command:
            return {
                "status": "no_tests",
                "exit_code": None,
                "passed": 0,
                "failed": 0,
                "errors": 0,
                "skipped": 0,
                "duration_ms": 0,
                "excerpt": "",
                "command": [],
                "notes": ["no test command detected for this project"],
            }
        wt = container.worktrees.create(root, task_id, "baseline-test")
        try:
            ctx = AgentContext(task_id=task_id, project_root=root, router=container.router)
            res = await container.test_agent.run(
                TestInput(
                    workdir=str(wt.path),
                    command=list(command),
                    timeout_s=container.settings.sandbox.timeout_s,
                    kind="baseline",
                ),
                ctx,
            )
            out = res.output
            with container.db.session() as s:
                s.add(
                    TestExecution(
                        id=new_id("test"),
                        task_id=task_id,
                        repair_attempt_id=None,
                        kind="baseline",
                        command=list(command),
                        status=out.status,
                        exit_code=out.exit_code,
                        passed=out.passed,
                        failed=out.failed,
                        errors=out.errors,
                        skipped=out.skipped,
                        duration_ms=out.duration_ms,
                        output_excerpt=out.excerpt[-4000:],
                    )
                )
            data = out.model_dump()
            data["worktree_notes"] = list(wt.notes)
            return data
        finally:
            container.worktrees.remove(wt)
