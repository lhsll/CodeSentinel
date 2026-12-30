"""Repair service: on-demand single-finding repair and repair history queries."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from codesentinel.agents.schemas import FindingBrief
from codesentinel.core.enums import (
    EventType,
    FindingCategory,
    FindingStatus,
    RepairStatus,
    Severity,
)
from codesentinel.core.errors import CodeSentinelError, NotFoundError, ValidationError
from codesentinel.core.ids import new_id
from codesentinel.core.leases import exclusive
from codesentinel.core.logging import get_logger
from codesentinel.core.models import CodeLocation, Evidence, FindingDraft
from codesentinel.core.redaction import redact
from codesentinel.repair.engine import AttemptOutcome, RepairEngine
from codesentinel.repair.policy import eligible
from codesentinel.repair.receipt import patch_receipt, run_counts
from codesentinel.repair.strategies import get_strategy
from codesentinel.services.handoff import Handoff, inspect_attempt
from codesentinel.services.pagination import paginate
from codesentinel.services.serializers import repair_brief, repair_to_dict
from codesentinel.storage.models import Patch, RepairAttempt, TestExecution
from codesentinel.storage.repositories import (
    FindingRepository,
    ProjectRepository,
    RepairRepository,
    TaskRepository,
)

if TYPE_CHECKING:
    from codesentinel.services.container import AppContainer

log = get_logger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def draft_from_row(row: Any) -> FindingDraft:
    return FindingDraft(
        rule_id=row.rule_id,
        title=row.title,
        category=FindingCategory(row.category),
        severity=Severity(row.severity),
        confidence=row.confidence,
        location=CodeLocation(
            path=row.file_path, line=row.line, column=row.column, end_line=row.end_line
        ),
        message=row.message,
        snippet=row.snippet,
        root_cause=row.root_cause,
        trigger_condition=row.trigger_condition,
        impact=row.impact,
        remediation=row.remediation,
        cwe=row.cwe,
        tags=list(row.tags or []),
        source=row.source,
        evidence=[Evidence.model_validate(e) for e in (row.evidence_json or [])],
        model_proposed=bool(row.model_proposed),
    )


class RepairService:
    def __init__(self, container: AppContainer) -> None:
        self.container = container

    def handoff(self, repair_id: str) -> Handoff:
        with self.container.db.session() as s:
            attempt = RepairRepository(s).with_evidence(repair_id)
            if attempt is None:
                raise NotFoundError("Repair attempt not found.")
            return inspect_attempt(attempt, limit=self.container.settings.repair.max_patch_lines)

    def get(self, repair_id: str) -> dict[str, Any]:
        with self.container.db.session() as s:
            attempt = RepairRepository(s).with_evidence(repair_id)
            if attempt is None:
                raise NotFoundError("Repair attempt not found.")
            data = repair_to_dict(
                attempt,
                patches=sorted(attempt.patches, key=lambda p: (p.created_at, p.id)),
                tests=sorted(attempt.tests, key=lambda t: (t.created_at, t.kind, t.id)),
            )
            data["handoff"] = inspect_attempt(
                attempt, limit=self.container.settings.repair.max_patch_lines
            ).metadata()
            finding = attempt.finding
            if finding is not None:
                data["finding"] = {
                    "id": finding.id,
                    "rule_id": finding.rule_id,
                    "title": finding.title,
                    "severity": finding.severity,
                    "status": finding.status,
                    "location": {"path": finding.file_path, "line": finding.line},
                }
            return data

    def list(
        self,
        *,
        task_id: str | None = None,
        finding_id: str | None = None,
        page: int = 1,
        page_size: int = 50,
        brief: bool = False,
    ) -> dict[str, Any]:
        page = max(1, page)
        page_size = max(1, min(page_size, 200))
        with self.container.db.session() as s:
            rrepo = RepairRepository(s)
            if brief:
                window, total = rrepo.brief_page(
                    task_id=task_id,
                    finding_id=finding_id,
                    offset=(page - 1) * page_size,
                    limit=page_size,
                )
                return paginate([repair_brief(a) for a in window], total, page, page_size)
            attempts = rrepo.list_attempts(task_id=task_id, finding_id=finding_id)
            total = len(attempts)
            window = attempts[(page - 1) * page_size : page * page_size]
            items = [
                {
                    **repair_to_dict(
                        a,
                        patches=rrepo.patches_for_attempt(a.id),
                        tests=rrepo.tests_for_attempt(a.id),
                    ),
                    "finding": {"id": f.id, "title": redact(f.title), "rule_id": f.rule_id}
                    if (f := FindingRepository(s).get(a.finding_id)) is not None
                    else None,
                }
                for a in window
            ]
        return paginate(items, total, page, page_size)

    async def fix_task(
        self,
        task_id: str,
        *,
        finding_id: str | None = None,
        max_findings: int | None = None,
        auto: bool = False,
        actor: str = "user",
    ) -> dict[str, Any]:
        container = self.container
        if max_findings is not None and not 0 <= max_findings <= 100:
            raise ValidationError("max must be between 0 and 100")
        if finding_id:
            if container.findings.get(finding_id)["task_id"] != task_id:
                raise ValidationError("finding belongs to a different task")
            return {"single": await container.repairs.repair_finding(finding_id, actor=actor)}
        detail = container.audits.get(task_id)
        if not auto:
            return {
                "task": detail,
                "outcomes": [],
                "note": "dry run: specify --auto or --finding to execute",
            }
        if detail["status"] in ("pending", "failed", "paused"):
            if detail["status"] == "pending":
                detail = await container.audits.run(task_id)
            else:
                detail = await container.audits.resume(task_id)
        outcomes: list[dict[str, Any]] = []
        if detail["status"] == "completed":
            limit = (
                max_findings
                if max_findings is not None
                else container.settings.repair.max_findings_per_run
            )
            candidates = container.findings.list(
                task_id=task_id, status=FindingStatus.CONFIRMED.value, page_size=200
            )["items"]
            threshold = Severity.from_label(container.settings.repair.min_severity).rank
            candidates = [f for f in candidates if Severity(f["severity"]).rank <= threshold][
                :limit
            ]
            for f in candidates:
                try:
                    res = await container.repairs.repair_finding(f["id"], actor=actor)
                except CodeSentinelError as exc:
                    outcomes.append(
                        {
                            "finding_id": f["id"],
                            "rule_id": f["rule_id"],
                            "status": "skipped",
                            "message": exc.message,
                        }
                    )
                    continue
                outcomes.append({"finding_id": f["id"], "rule_id": f["rule_id"], **res["outcome"]})
        return {"task": container.audits.get(task_id), "outcomes": outcomes}

    # ---- on-demand repair of one finding -----------------------------------
    async def repair_finding(self, finding_id: str, *, actor: str = "user") -> dict[str, Any]:
        detail = self.container.findings.get(finding_id)
        with exclusive(self.container.settings.resolved_data_dir(), detail["task_id"]):
            return await self._repair(finding_id, actor)

    async def _repair(self, finding_id: str, actor: str) -> dict[str, Any]:
        container = self.container
        with container.db.session() as s:
            frepo = FindingRepository(s)
            row = frepo.get(finding_id)
            if row is None:
                raise NotFoundError(f"finding not found: {finding_id}")
            task = TaskRepository(s).get(row.task_id)
            project = (
                ProjectRepository(s).get(row.project_id)
                if row.project_id
                else (ProjectRepository(s).get(task.project_id) if task else None)
            )
            if task is None or project is None:
                raise ValidationError("finding is not attached to a project/task")
            if (
                task.status != "completed"
                or not row.verified
                or row.model_proposed
                or not eligible(row.file_path)
            ):
                raise ValidationError(
                    "requires a completed audit and statically confirmed source finding"
                )
            used = len(RepairRepository(s).list_attempts(finding_id=row.id))
            if used >= container.settings.repair.max_attempts_per_finding:
                raise ValidationError("repair attempt budget exhausted")
            status = FindingStatus(row.status)
            if status not in (
                FindingStatus.CONFIRMED,
                FindingStatus.FIX_PLANNED,
                FindingStatus.FAILED,
                FindingStatus.UNRESOLVED,
            ):
                raise ValidationError(
                    f"finding in status '{status.value}' cannot be auto-repaired; only confirmed findings qualify"
                )
            if row.category == FindingCategory.ARCHITECTURE.value:
                raise ValidationError("architecture findings are advisory and not auto-repaired")
            draft = draft_from_row(row)
            snapshot = dict(row.validation_json or {})
            root = Path(project.root_path)
            profile = project.profile_json or {}
            if not container.settings.repair.enabled:
                raise ValidationError("automatic repair is disabled in configuration")
            strategy_ok = get_strategy(draft.rule_id) is not None
            model_ok = (
                container.settings.repair.allow_ai_patches and container.router.has_providers()
            )
            if not strategy_ok and not model_ok:
                raise ValidationError(
                    "no deterministic strategy for this rule and no model provider is available"
                )
            # A retry reuses the confirmed audit evidence, not the previous outcome.
            if status in (FindingStatus.FAILED, FindingStatus.UNRESOLVED):
                frepo.set_status(
                    row,
                    FindingStatus.CONFIRMED,
                    "retry requested for a statically confirmed finding",
                    actor,
                )
            if status != FindingStatus.FIX_PLANNED:
                frepo.set_status(
                    row, FindingStatus.FIX_PLANNED, f"on-demand repair requested by {actor}", actor
                )
            task_id = row.task_id
            project_root = root
            has_tests = bool(profile.get("has_tests"))
            test_command = profile.get("test_command")

        async def persist(attempt: AttemptOutcome) -> str:
            status_map = {
                "succeeded": RepairStatus.SUCCEEDED.value,
                "rejected": RepairStatus.REJECTED.value,
                "rolled_back": RepairStatus.ROLLED_BACK.value,
                "failed": RepairStatus.FAILED.value,
            }
            with container.db.session() as s:
                repo = RepairRepository(s)
                attempt_row = RepairAttempt(
                    id=new_id("repair"),
                    finding_id=finding_id,
                    task_id=task_id,
                    attempt_no=attempt.attempt_no,
                    status=status_map.get(attempt.status, RepairStatus.FAILED.value),
                    strategy=attempt.strategy or None,
                    error=redact(attempt.error)[:1000] if attempt.error else None,
                    worktree_path=None,
                    test_summary={
                        "baseline": attempt.baseline,
                        "regression": attempt.regression,
                        "after": run_counts(attempt.tests[0]) if len(attempt.tests) == 1 else None,
                    },
                    review_json=attempt.review or {},
                    started_at=_now(),
                    finished_at=_now(),
                )
                if attempt.patch:
                    attempt_row.patches.append(
                        Patch(
                            id=new_id("patch"),
                            repair_attempt_id=attempt_row.id,
                            finding_id=finding_id,
                            format="unified_diff",
                            content=attempt.patch,
                            files=attempt.files,
                            lines_added=attempt.lines_added,
                            lines_removed=attempt.lines_removed,
                            generator=attempt.generator or "unknown",
                            validation_json={
                                "applied": attempt.applied,
                                "receipt": patch_receipt(attempt_row.id, snapshot, attempt.patch)
                                if attempt.applied
                                else None,
                            },
                            applied=attempt.applied,
                        )
                    )
                repo.add_attempt(attempt_row)
                # The engine runs its baseline once per invocation. Attach that run to
                # the successful comparison only; retries already keep it in test_summary.
                runs = list(attempt.tests)
                if attempt.status == "succeeded" and attempt.baseline and runs:
                    runs.insert(0, attempt.baseline)
                for t in runs:
                    repo.add_test(
                        TestExecution(
                            id=new_id("test"),
                            task_id=task_id,
                            repair_attempt_id=attempt_row.id,
                            kind=str(t.get("kind", "regression")),
                            command=list(t.get("command", [])),
                            status=str(t.get("status", "error")),
                            exit_code=t.get("exit_code"),
                            passed=int(t.get("passed", 0)),
                            failed=int(t.get("failed", 0)),
                            errors=int(t.get("errors", 0)),
                            skipped=int(t.get("skipped", 0)),
                            duration_ms=int(t.get("duration_ms", 0)),
                            output_excerpt=t.get("excerpt"),
                        )
                    )
                return attempt_row.id

        engine: RepairEngine = container.repair_engine
        outcome = await engine.repair(
            draft,
            project_root=project_root,
            task_id=task_id,
            has_tests=has_tests,
            test_command=test_command,
            on_attempt=persist,
            previous_count=used,
            snapshot=snapshot,
        )
        with container.db.session() as s:
            frepo = FindingRepository(s)
            row = frepo.get(finding_id)
            if row is not None:
                if outcome.status == "succeeded":
                    frepo.set_status(
                        row,
                        FindingStatus.FIXED,
                        "patch applied and approved by independent review",
                        actor,
                    )
                    if outcome.verified:
                        frepo.set_status(
                            row,
                            FindingStatus.VERIFIED,
                            "regression tests passed after patch",
                            "tester",
                        )
                elif row.status == FindingStatus.FIX_PLANNED.value:
                    frepo.set_status(
                        row,
                        FindingStatus.FAILED,
                        f"automatic repair failed: {outcome.message}"[:400],
                        "repair-engine",
                    )
        container.report_builder.build_and_save(task_id)
        container.events.publish(
            EventType.REPAIR_FINISHED,
            task_id,
            {
                "finding_id": finding_id,
                "status": outcome.status,
                "verified": outcome.verified,
                "message": outcome.message,
            },
        )
        return {
            "finding": self.container.findings.get(finding_id),
            "outcome": {
                "status": outcome.status,
                "verified": outcome.verified,
                "message": outcome.message,
                "attempts": [
                    {
                        "attempt_no": a.attempt_no,
                        "status": a.status,
                        "generator": a.generator,
                        "strategy": a.strategy,
                        "error": a.error,
                        "applied": a.applied,
                        "rolled_back": a.rolled_back,
                    }
                    for a in outcome.attempts
                ],
            },
        }


__all__ = ["FindingBrief", "RepairService"]
