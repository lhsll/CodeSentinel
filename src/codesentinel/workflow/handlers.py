"""Handlers: workflow stage implementations."""

from __future__ import annotations

from typing import Any

from codesentinel.agents.orchestrator import OrchestratorAgent
from codesentinel.core.enums import (
    FindingStatus,
    Stage,
    StageStatus,
)
from codesentinel.repair.policy import eligible
from codesentinel.repair.strategies import supports_autofix
from codesentinel.storage.repositories import (
    FindingRepository,
)
from codesentinel.workflow.context import draft_from_finding_row
from codesentinel.workflow.evidence_steps import EvidenceSteps
from codesentinel.workflow.execution_steps import ExecutionSteps
from codesentinel.workflow.review_steps import ReviewSteps
from codesentinel.workflow.stage_base import StageResult, _round_of

__all__ = ["StageHandlers", "StageResult", "_round_of"]


class StageHandlers(EvidenceSteps, ExecutionSteps, ReviewSteps):
    async def handle(self, stage: Stage, key: str) -> StageResult:
        method = getattr(self, f"_stage_{stage.value}")
        return await method(key)

    async def _stage_repair_planning(self, key: str) -> StageResult:
        ctx = self.ctx
        if ctx.plan is None or not ctx.plan.repair_enabled:
            return StageResult(
                status=StageStatus.SKIPPED, summary={"reason": "repair not enabled for this task"}
            )
        if not ctx.processed:
            ctx.processed = self._load_processed()
        verified = [p for p in ctx.processed if p.verified and eligible(p.draft.location.path)]
        candidates = OrchestratorAgent.repair_policy(
            [p.draft for p in verified],
            min_severity=ctx.settings.repair.min_severity,
            max_findings=ctx.settings.repair.max_findings_per_run,
        )
        model_ok = ctx.settings.repair.allow_ai_patches and ctx.container.router.has_providers()
        items: list[dict[str, Any]] = []
        pending_events: list[dict[str, Any]] = []
        with ctx.db.session() as s:
            repo = FindingRepository(s)
            rows = {
                draft_from_finding_row(r).fingerprint(): r for r in repo.all_for_task(ctx.task_id)
            }
            for draft in candidates:
                row = rows.get(draft.fingerprint())
                if row is None or not row.verified:
                    continue
                if supports_autofix(draft.rule_id):
                    strategy = "rule"
                elif model_ok:
                    strategy = "model"
                else:
                    continue
                self._set_finding_status(
                    repo,
                    row,
                    FindingStatus.FIX_PLANNED,
                    f"repair planned ({strategy} strategy)",
                    "orchestrator",
                    pending_events,
                )
                items.append(
                    {
                        "finding_id": row.id,
                        "fingerprint": row.fingerprint,
                        "rule_id": row.rule_id,
                        "path": row.file_path,
                        "line": row.line,
                        "severity": row.severity,
                        "strategy": strategy,
                    }
                )
        self._flush_events(pending_events)
        summary = {"planned": len(items), "items": items, "eligible_confirmed": len(verified)}
        return StageResult(status=StageStatus.SUCCEEDED, summary=summary, data={"items": items})

    async def _stage_final_reporting(self, key: str) -> StageResult:
        ctx = self.ctx
        builder = ctx.container.report_builder
        snapshot = builder.collect(ctx.task_id, workflow_notes=ctx.notes, degraded=ctx.degraded)
        paths = builder.paths(ctx.task_id)
        ctx.pending_report = snapshot
        ctx.report_id = snapshot["report_id"]
        details = {"report_id": ctx.report_id, "paths": paths}
        return StageResult(
            status=StageStatus.SUCCEEDED, summary={**details, **snapshot["summary"]}, data=details
        )
