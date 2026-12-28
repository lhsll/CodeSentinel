"""Deterministic, resumable workflow engine over the 15 audit stages."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from codesentinel.agents.schemas import PlanOutput
from codesentinel.core.enums import (
    STAGE_ORDER,
    EventType,
    RepairStatus,
    Stage,
    StageStatus,
)
from codesentinel.core.errors import (
    ConflictError,
    NotFoundError,
    StorageError,
    StorageUnavailable,
)
from codesentinel.core.ids import new_id
from codesentinel.core.leases import exclusive
from codesentinel.core.logging import get_logger
from codesentinel.core.models import FindingDraft
from codesentinel.core.redaction import redact
from codesentinel.storage.models import WorkflowExecution
from codesentinel.storage.repositories import (
    ProjectRepository,
    RepairRepository,
    TaskRepository,
    WorkflowRepository,
)
from codesentinel.workflow.context import WorkflowContext
from codesentinel.workflow.handlers import StageHandlers, StageResult, _round_of

if TYPE_CHECKING:
    from codesentinel.services.container import AppContainer

log = get_logger(__name__)

REPAIR_ROUND_STAGES: tuple[Stage, ...] = (
    Stage.PATCH_GENERATION,
    Stage.PATCH_VALIDATION,
    Stage.ISOLATED_EXECUTION,
    Stage.REGRESSION_TESTING,
    Stage.INDEPENDENT_REVIEW,
)
_RESUMABLE_FAILURE_STATUSES = frozenset(
    {RepairStatus.FAILED.value, RepairStatus.ROLLED_BACK.value, RepairStatus.REJECTED.value}
)


def _now() -> datetime:
    return datetime.now(UTC)


def _trim(summary: dict[str, Any], limit: int = 4000) -> dict[str, Any]:
    text = str(summary)
    if len(text) <= limit:
        return summary
    return {"truncated": True, "preview": text[:limit]}


class WorkflowEngine:
    def __init__(self, container: AppContainer) -> None:
        self.container = container

    # ---- public API --------------------------------------------------------
    async def run(self, task_id: str, *, resume: bool = False, expected: str | None = None) -> str:
        with exclusive(self.container.settings.resolved_data_dir(), task_id):
            return await self._run(task_id, resume=resume, expected=expected)

    async def _run(self, task_id: str, *, resume: bool, expected: str | None) -> str:
        """Run (or resume) the workflow for ``task_id``; returns the execution id."""
        container = self.container
        settings = container.settings.model_copy(deep=True)
        with container.db.session() as s:
            task = TaskRepository(s).get(task_id)
            if task is None:
                raise NotFoundError(f"audit task not found: {task_id}")
            project = ProjectRepository(s).get(task.project_id)
            if project is None:
                raise NotFoundError(f"project not found for task {task_id}")
            if expected and task.status != expected:
                raise ConflictError("Queue state changed")
            if (task.config_json or {}).get("max_ai_files") is not None:
                settings.audit.max_ai_files = task.config_json["max_ai_files"]
            if task.status == "completed":
                raise ConflictError(f"task {task_id} is already completed")
            if task.status == "running" and not resume:
                raise ConflictError(f"task {task_id} is already running")
            wf_repo = WorkflowRepository(s)
            execution = wf_repo.get_latest_for_task(task_id) if resume else None
            if execution is None:
                execution = WorkflowExecution(
                    id=new_id("workflow"),
                    task_id=task_id,
                    status="running",
                    current_stage=None,
                    stage_states={},
                    checkpoints={},
                    degraded=False,
                )
                wf_repo.add(execution)
            else:
                execution.status = "running"
                execution.error = None
                states = dict(execution.stage_states or {})
                for _key, state in states.items():
                    if state.get("status") == StageStatus.RUNNING.value:
                        state["status"] = StageStatus.PENDING.value
                        state["error"] = "interrupted"
                execution.stage_states = states
            task.status = "running"
            task.error = None
            if task.started_at is None:
                task.started_at = _now()
            execution_id = execution.id
            project_id = project.id
            root = project.root_path
            mode = task.mode
            checkpoints = dict(execution.checkpoints or {})
            stage_states = dict(execution.stage_states or {})
            degraded = bool(execution.degraded)

        ctx = WorkflowContext(
            container=container,
            task_id=task_id,
            execution_id=execution_id,
            project_id=project_id,
            root=Path(root).resolve(),
            settings=settings,
            db=container.db,
            task_mode=mode,
            checkpoints=checkpoints,
            stage_states=stage_states,
            degraded=degraded,
            max_repair_rounds=max(1, settings.repair.max_attempts_per_finding),
        )
        try:
            return await self._execute(ctx, execution_id, task_id, resume)
        finally:
            for wt in list(ctx.worktrees.values()):
                container.worktrees.remove(wt)
            ctx.worktrees.clear()

    async def _execute(
        self, ctx: WorkflowContext, execution_id: str, task_id: str, resume: bool
    ) -> str:
        container = self.container
        self._restore_context(ctx)
        handlers = StageHandlers(ctx)
        container.events.publish(
            EventType.TASK_STATUS,
            task_id,
            {"status": "running", "resumed": resume, "execution_id": execution_id},
        )

        init_key = Stage.INITIALIZE.value
        if ctx.stage_states.get(init_key, {}).get("status") not in (
            StageStatus.SUCCEEDED.value,
            StageStatus.SKIPPED.value,
        ):
            res = await self._execute_stage(ctx, handlers, Stage.INITIALIZE, init_key)
            if not res.ok:
                self._mark_failed(ctx, res)
                return execution_id

        plan = ctx.plan
        if plan is None:
            saved = ctx.checkpoints.get(init_key, {}).get("data", {}).get("plan")
            if saved:
                plan = PlanOutput.model_validate(saved)
                ctx.plan = plan
        if plan is None:
            res = StageResult(
                status=StageStatus.FAILED, error="workflow plan missing after initialization"
            )
            self._mark_failed(ctx, res)
            return execution_id

        steps = self._build_steps(plan)
        idx = 0
        while idx < len(steps):
            stage, key = steps[idx]
            state = ctx.stage_states.get(key, {})
            if state.get("status") in (StageStatus.SUCCEEDED.value, StageStatus.SKIPPED.value):
                if stage is Stage.INDEPENDENT_REVIEW:
                    round_no = _round_of(key)
                    if self._has_retryable_failure(ctx, round_no):
                        steps[idx + 1 : idx + 1] = self._repair_round_steps(round_no + 1)
                idx += 1
                continue
            res = await self._execute_stage(ctx, handlers, stage, key)
            if not res.ok:
                self._mark_failed(ctx, res)
                return execution_id
            if stage is Stage.INDEPENDENT_REVIEW and ctx.needs_repair_round:
                round_no = _round_of(key)
                if round_no < ctx.max_repair_rounds:
                    steps[idx + 1 : idx + 1] = self._repair_round_steps(round_no + 1)
            idx += 1

        return execution_id

    async def resume(self, task_id: str) -> str:
        return await self.run(task_id, resume=True)

    # ---- step planning -----------------------------------------------------
    @staticmethod
    def _build_steps(plan: PlanOutput) -> list[tuple[Stage, str]]:
        steps: list[tuple[Stage, str]] = []
        for stage in STAGE_ORDER:
            if stage is Stage.INITIALIZE:
                continue
            if stage is Stage.REPAIR_PLANNING:
                steps.append((stage, stage.value))
            elif stage in REPAIR_ROUND_STAGES:
                if plan.repair_enabled:
                    steps.append((stage, f"{stage.value}#r1"))
            else:
                steps.append((stage, stage.value))
        return steps

    @staticmethod
    def _repair_round_steps(round_no: int) -> list[tuple[Stage, str]]:
        return [(stage, f"{stage.value}#r{round_no}") for stage in REPAIR_ROUND_STAGES]

    def _has_retryable_failure(self, ctx: WorkflowContext, round_no: int) -> bool:
        if round_no >= ctx.max_repair_rounds:
            return False
        if not (ctx.settings.repair.allow_ai_patches and self.container.router.has_providers()):
            return False
        items = (
            ctx.checkpoints.get(Stage.REPAIR_PLANNING.value, {}).get("data", {}).get("items", [])
        )
        if not items:
            return False
        with ctx.db.session() as s:
            repo = RepairRepository(s)
            for item in items:
                attempts = [
                    a
                    for a in repo.list_attempts(finding_id=item["finding_id"])
                    if a.attempt_no == round_no
                ]
                if attempts and attempts[-1].status in _RESUMABLE_FAILURE_STATUSES:
                    return True
        return False

    # ---- context restore ---------------------------------------------------
    def _restore_context(self, ctx: WorkflowContext) -> None:
        """Rebuild in-memory state from checkpoints; corrupted data is ignored, never fatal."""
        saved_plan = ctx.checkpoints.get(Stage.INITIALIZE.value, {}).get("data", {}).get("plan")
        if saved_plan:
            try:
                ctx.plan = PlanOutput.model_validate(saved_plan)
                if ctx.plan.degraded:
                    ctx.notes.extend(ctx.plan.notes)
            except Exception as exc:
                log.warning("ignoring invalid plan checkpoint: %s", exc)
        saved_ai = (
            ctx.checkpoints.get(Stage.AI_AUDIT.value, {}).get("data", {}).get("ai_drafts", [])
        )
        if isinstance(saved_ai, list):
            drafts: list[FindingDraft] = []
            for item in saved_ai:
                try:
                    drafts.append(FindingDraft.model_validate(item))
                except Exception:
                    log.warning("ignoring corrupted AI draft in checkpoint")
            ctx.ai_drafts = drafts

    # ---- stage execution ---------------------------------------------------
    async def _execute_stage(
        self, ctx: WorkflowContext, handlers: StageHandlers, stage: Stage, key: str
    ) -> StageResult:
        settings = ctx.settings
        max_attempts = 1 + max(0, settings.workflow.max_stage_retries)
        started_at = _now()
        self._persist_state(
            ctx,
            key,
            {
                "status": StageStatus.RUNNING.value,
                "stage": stage.value,
                "started_at": started_at.isoformat(),
                "error": None,
            },
        )
        ctx.emit(EventType.STAGE_STARTED, {"stage": stage.value, "key": key})
        res = StageResult(status=StageStatus.FAILED, error="stage did not run")
        attempts = 0
        duration_ms = 0
        while attempts < max_attempts:
            attempts += 1
            started = time.perf_counter()
            try:
                res = await asyncio.wait_for(
                    handlers.handle(stage, key), timeout=settings.workflow.stage_timeout_s
                )
            except TimeoutError:
                res = StageResult(
                    status=StageStatus.TIMEOUT,
                    error=f"stage {key} timed out after {settings.workflow.stage_timeout_s}s",
                    recoverable=True,
                )
            except StorageUnavailable as exc:
                res = StageResult(status=StageStatus.RECOVERABLE, error=str(exc), recoverable=True)
            except StorageError as exc:
                res = StageResult(status=StageStatus.FAILED, error=str(exc))
            except Exception as exc:
                log.exception("stage %s crashed", key)
                res = StageResult(
                    status=StageStatus.FAILED, error=redact(f"{type(exc).__name__}: {exc}")
                )
            duration_ms = int((time.perf_counter() - started) * 1000)
            if res.ok or not res.recoverable or attempts >= max_attempts:
                break
            await asyncio.sleep(0.25 * attempts)

        finished_at = _now()
        state = {
            "status": res.status.value,
            "stage": stage.value,
            "started_at": started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
            "attempts": attempts,
            "duration_ms": duration_ms,
            "error": redact(res.error) if res.error else None,
            "summary": _trim(res.summary),
        }
        checkpoint = {
            "status": res.status.value,
            "summary": _trim(res.summary),
            "data": res.data,
            "updated_at": finished_at.isoformat(),
        }
        terminal = stage is Stage.FINAL_REPORTING and res.ok
        try:
            with ctx.db.session() as s:
                execution = WorkflowRepository(s).get(ctx.execution_id)
                if execution is None:
                    raise StorageError("workflow disappeared at checkpoint")
                execution.stage_states = {**(execution.stage_states or {}), key: state}
                if res.ok:
                    execution.checkpoints = {**(execution.checkpoints or {}), key: checkpoint}
                execution.current_stage = key
                execution.status = "completed" if terminal else "running"
                execution.degraded = bool(ctx.degraded or execution.degraded)
                execution.error = None if res.ok else redact(res.error or "")[:1000]
                execution.updated_at = finished_at
                if terminal:
                    snapshot = ctx.pending_report
                    task = TaskRepository(s).get(ctx.task_id)
                    if not snapshot or not task:
                        raise StorageError("missing final report context")
                    task.status = "completed"
                    task.finished_at = finished_at
                    task.error = None
                    snapshot["task"].update(
                        status=task.status, finished_at=finished_at.isoformat(), error=None
                    )
                    workflow = snapshot["workflow"]
                    workflow.update(status=execution.status, current_stage=key)
                    workflow["stages"] = [
                        {**state, "key": key} if row["key"] == key else row
                        for row in workflow["stages"]
                    ]
                    ctx.container.report_builder.persist(s, snapshot)
        except Exception as exc:
            if not terminal:
                raise
            reason = f"final report persistence failed ({type(exc).__name__})"
            log.warning("%s", reason)
            res = StageResult(status=StageStatus.RECOVERABLE, error=reason, recoverable=True)
            state.update(status=res.status.value, error=reason, summary={})
            self._persist_state(ctx, key, state)
        ctx.stage_states[key] = state
        if res.ok:
            ctx.checkpoints[key] = checkpoint
        ctx.emit(
            EventType.STAGE_FINISHED,
            {
                "stage": stage.value,
                "key": key,
                "status": res.status.value,
                "duration_ms": duration_ms,
                "error": state["error"],
                "summary": _trim(res.summary, 1500),
            },
        )
        if terminal and res.ok:
            ctx.emit(EventType.REPORT_GENERATED, {**res.data, "task_id": ctx.task_id})
            ctx.emit(EventType.TASK_STATUS, {"task_id": ctx.task_id, "status": "completed"})
        ctx.pending_report = None
        return res

    def _persist_state(self, ctx: WorkflowContext, key: str, state: dict[str, Any]) -> None:
        with ctx.db.session() as s:
            execution = WorkflowRepository(s).get(ctx.execution_id)
            if execution is None:
                return
            states = dict(execution.stage_states or {})
            states[key] = {**states.get(key, {}), **state}
            execution.stage_states = states
            execution.current_stage = key
            execution.updated_at = _now()
        ctx.stage_states[key] = {**ctx.stage_states.get(key, {}), **state}

    def _mark_failed(self, ctx: WorkflowContext, res: StageResult) -> None:
        resumable = res.status in (StageStatus.TIMEOUT, StageStatus.RECOVERABLE) or res.recoverable
        task_status = "paused" if resumable else "failed"
        error = redact(res.error or "stage failed")[:1000]
        with ctx.db.session() as s:
            execution = WorkflowRepository(s).get(ctx.execution_id)
            if execution is not None:
                execution.status = "paused" if resumable else "failed"
                execution.error = error
                execution.updated_at = _now()
            task = TaskRepository(s).get(ctx.task_id)
            if task is not None:
                task.status = task_status
                task.error = error
        ctx.emit(
            EventType.TASK_STATUS, {"task_id": ctx.task_id, "status": task_status, "error": error}
        )
