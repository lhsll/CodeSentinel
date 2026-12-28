"""Evidence steps: workflow stage implementations."""

from __future__ import annotations

from typing import Any

from codesentinel.bughunter.pipeline import (
    ProcessedFinding,
    assess_severity,
    deduplicate_findings,
    validate_findings,
)
from codesentinel.core.enums import (
    EventType,
    FindingStatus,
    StageStatus,
)
from codesentinel.core.ids import new_id
from codesentinel.core.models import FindingDraft
from codesentinel.storage.models import (
    Finding,
)
from codesentinel.storage.repositories import (
    FindingRepository,
)
from codesentinel.workflow.analysis_steps import AnalysisSteps
from codesentinel.workflow.context import draft_from_finding_row
from codesentinel.workflow.stage_base import StageResult


class EvidenceSteps(AnalysisSteps):
    async def _stage_finding_validation(self, key: str) -> StageResult:
        ctx = self.ctx
        if ctx.raw_drafts is None:
            await self._stage_static_analysis("static_analysis")
        if not ctx.ai_drafts:
            saved = ctx.checkpoints.get("ai_audit", {}).get("data", {}).get("ai_drafts", [])
            ctx.ai_drafts = [FindingDraft.model_validate(d) for d in saved]
        if not ctx.architecture_drafts:
            saved_arch = (
                ctx.checkpoints.get("project_understanding", {}).get("data", {}).get("drafts", [])
            )
            ctx.architecture_drafts = [FindingDraft.model_validate(d) for d in saved_arch]
        drafts = [*(ctx.raw_drafts or []), *ctx.ai_drafts, *ctx.architecture_drafts]
        processed, rejected = validate_findings(
            drafts, ctx.ensure_inventory(), test_patterns=ctx.settings.audit.test_file_patterns
        )
        finding_ids: dict[str, str] = {}
        pending_events: list[dict[str, Any]] = []
        with ctx.db.session() as s:
            repo = FindingRepository(s)
            for item in processed:
                draft = item.draft
                fp = draft.fingerprint()
                row = Finding(
                    id=new_id("finding"),
                    task_id=ctx.task_id,
                    project_id=ctx.project_id,
                    fingerprint=fp,
                    rule_id=draft.rule_id,
                    title=draft.title[:300],
                    category=draft.category.value,
                    severity=draft.severity.value,
                    confidence=draft.confidence,
                    status=FindingStatus.DETECTED.value,
                    verified=item.verified,
                    file_path=draft.location.path,
                    line=draft.location.line,
                    column=draft.location.column,
                    end_line=draft.location.end_line,
                    snippet=draft.snippet,
                    message=draft.message,
                    root_cause=draft.root_cause,
                    trigger_condition=draft.trigger_condition,
                    impact=draft.impact,
                    remediation=draft.remediation,
                    cwe=draft.cwe,
                    tags=draft.tags,
                    source=draft.source,
                    validation_method=draft.validation_method.value,
                    validation_json={**item.validation, "sources": item.sources},
                    evidence_json=[e.model_dump(mode="json") for e in draft.evidence],
                    model_proposed=draft.model_proposed,
                )
                repo.add(row)
                repo.add_history(
                    row.id,
                    None,
                    FindingStatus.DETECTED.value,
                    f"detected by {draft.source} ({draft.rule_id})",
                    "analyzer",
                )
                finding_ids[fp] = row.id
                pending_events.append(
                    {
                        "finding_id": row.id,
                        "rule_id": row.rule_id,
                        "severity": row.severity,
                        "path": row.file_path,
                        "line": row.line,
                        "title": row.title,
                        "verified": row.verified,
                        "source": row.source,
                    }
                )
        for payload in pending_events:
            ctx.emit(EventType.FINDING_CREATED, payload)
        ctx.processed = processed
        summary = {
            "accepted": len(processed),
            "rejected": len(rejected),
            "verified": sum(1 for p in processed if p.verified),
            "model_proposed": sum(1 for p in processed if p.draft.model_proposed),
            "rejected_samples": rejected[:10],
        }
        return StageResult(
            status=StageStatus.SUCCEEDED,
            summary=summary,
            data={"finding_ids": finding_ids, "rejected": rejected[:100]},
        )

    async def _stage_finding_deduplication(self, key: str) -> StageResult:
        ctx = self.ctx
        if not ctx.processed:
            ctx.processed = self._load_processed()
        kept, duplicates = deduplicate_findings(ctx.processed)
        kept_fps = {k.draft.fingerprint() for k in kept}
        with ctx.db.session() as s:
            repo = FindingRepository(s)
            rows = repo.all_for_task(ctx.task_id)
            by_fp = {r.fingerprint: r for r in rows}
            for fp, row in by_fp.items():
                if fp not in kept_fps:
                    s.delete(row)
            for item in kept:
                kept_row = by_fp.get(item.draft.fingerprint())
                if kept_row is None:
                    continue
                kept_row.confidence = item.draft.confidence
                kept_row.tags = item.draft.tags
                kept_row.evidence_json = [e.model_dump(mode="json") for e in item.draft.evidence]
                kept_row.verified = item.verified
                kept_row.validation_json = {**item.validation, "sources": item.sources}
        ctx.processed = kept
        summary = {
            "duplicates_removed": len(duplicates),
            "remaining": len(kept),
            "duplicates": duplicates[:20],
        }
        return StageResult(
            status=StageStatus.SUCCEEDED, summary=summary, data={"duplicates": duplicates[:100]}
        )

    def _load_processed(self) -> list[ProcessedFinding]:
        ctx = self.ctx
        out: list[ProcessedFinding] = []
        with ctx.db.session() as s:
            for row in FindingRepository(s).all_for_task(ctx.task_id):
                draft = draft_from_finding_row(row)
                validation = dict(row.validation_json or {})
                sources = validation.pop("sources", [row.source])
                out.append(
                    ProcessedFinding(
                        draft=draft,
                        verified=bool(row.verified),
                        status=row.status,
                        validation=validation,
                        severity_rationale=row.severity_rationale or "",
                        sources=list(sources or [row.source]),
                    )
                )
        return out

    async def _stage_severity_assessment(self, key: str) -> StageResult:
        ctx = self.ctx
        if not ctx.processed:
            ctx.processed = self._load_processed()
        by_severity: dict[str, int] = {}
        pending_events: list[dict[str, Any]] = []
        with ctx.db.session() as s:
            repo = FindingRepository(s)
            rows = {r.fingerprint: r for r in repo.all_for_task(ctx.task_id)}
            for item in ctx.processed:
                rationale = assess_severity(
                    item, test_patterns=ctx.settings.audit.test_file_patterns
                )
                row = rows.get(item.draft.fingerprint())
                if row is None:
                    continue
                row.severity = item.draft.severity.value
                row.severity_rationale = rationale
                if item.verified:
                    self._set_finding_status(
                        repo,
                        row,
                        FindingStatus.CONFIRMED,
                        f"evidence validated ({item.validation.get('level')})",
                        "validator",
                        pending_events,
                    )
                else:
                    self._set_finding_status(
                        repo,
                        row,
                        FindingStatus.DETECTED,
                        "model proposal checked against source; awaiting confirmation",
                        "validator",
                        pending_events,
                    )
                by_severity[row.severity] = by_severity.get(row.severity, 0) + 1
        self._flush_events(pending_events)
        summary = {
            "by_severity": dict(sorted(by_severity.items())),
            "confirmed": sum(1 for p in ctx.processed if p.verified),
            "detected": sum(1 for p in ctx.processed if not p.verified),
        }
        return StageResult(status=StageStatus.SUCCEEDED, summary=summary, data=summary)
