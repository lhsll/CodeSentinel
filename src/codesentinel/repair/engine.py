"""Repair engine: generate → validate → apply in worktree → test → review → rollback on failure."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codesentinel.agents.base import AgentContext
from codesentinel.agents.repair_agent import RepairAgent
from codesentinel.agents.review_agent import ReviewAgent
from codesentinel.agents.schemas import FindingBrief, RepairInput, ReviewInput, TestInput
from codesentinel.agents.test_agent import TestAgent
from codesentinel.core.config import AuditSettings, RepairSettings
from codesentinel.core.enums import AgentStatus
from codesentinel.core.errors import PatchConflict
from codesentinel.core.logging import get_logger
from codesentinel.core.models import FindingDraft
from codesentinel.core.redaction import redact
from codesentinel.providers.router import ProviderRouter
from codesentinel.repair.patch import (
    apply_patch,
    check_patch,
    diff_line_counts,
    make_unified_diff,
    normalize_diff,
)
from codesentinel.repair.policy import checked_source, compare_tests, eligible, patch_allowed
from codesentinel.repair.strategies import apply_strategy, get_strategy
from codesentinel.repair.worktree import Worktree, WorktreeManager
from codesentinel.sandbox.runner import SandboxPolicy, SandboxRunner
from codesentinel.testing.runner import TestRunner

log = get_logger(__name__)


def finding_brief(f: FindingDraft) -> FindingBrief:
    return FindingBrief(
        rule_id=f.rule_id,
        title=f.title,
        category=f.category.value,
        severity=f.severity,
        file_path=f.location.path,
        line=f.location.line,
        message=f.message,
        snippet=f.snippet,
        root_cause=f.root_cause,
        trigger_condition=f.trigger_condition,
        impact=f.impact,
        remediation=f.remediation,
    )


@dataclass
class AttemptOutcome:
    attempt_no: int
    status: str  # succeeded | failed | rejected | rolled_back
    strategy: str = ""
    generator: str = ""
    patch: str | None = None
    files: list[str] = field(default_factory=list)
    lines_added: int = 0
    lines_removed: int = 0
    applied: bool = False
    rolled_back: bool = False
    review: dict[str, Any] | None = None
    tests: list[dict[str, Any]] = field(default_factory=list)
    baseline: dict[str, Any] | None = None
    regression: dict[str, Any] | None = None
    error: str | None = None


@dataclass
class RepairOutcome:
    finding_id: str
    status: str  # succeeded | failed | skipped
    verified: bool
    attempts: list[AttemptOutcome] = field(default_factory=list)
    message: str = ""
    worktree_notes: list[str] = field(default_factory=list)
    dirty_files_copied: list[str] = field(default_factory=list)


OnAttempt = Callable[[AttemptOutcome], Any]


class RepairEngine:
    def __init__(
        self,
        *,
        settings: RepairSettings,
        audit_settings: AuditSettings,
        sandbox: SandboxRunner,
        test_runner: TestRunner,
        router: ProviderRouter,
        worktrees: WorktreeManager,
        repair_agent: RepairAgent | None = None,
        review_agent: ReviewAgent | None = None,
        test_agent: TestAgent | None = None,
        sandbox_policy: SandboxPolicy | None = None,
    ) -> None:
        self.settings = settings
        self.audit_settings = audit_settings
        self.sandbox = sandbox
        self.test_runner = test_runner
        self.router = router
        self.worktrees = worktrees
        self.repair_agent = repair_agent or RepairAgent()
        self.review_agent = review_agent or ReviewAgent()
        self.test_agent = test_agent or TestAgent(test_runner)
        self.sandbox_policy = sandbox_policy

    async def repair(
        self,
        finding: FindingDraft,
        *,
        project_root: Path,
        task_id: str,
        has_tests: bool,
        test_command: list[str] | None,
        on_attempt: OnAttempt | None = None,
        previous_count: int = 0,
        snapshot: dict[str, Any] | None = None,
    ) -> RepairOutcome:
        if not self.settings.enabled:
            return RepairOutcome(
                finding.id if hasattr(finding, "id") else finding.fingerprint(),
                "skipped",
                False,
                message="repair disabled by configuration",
            )
        strategy_fn = get_strategy(finding.rule_id)
        model_ok = self.settings.allow_ai_patches and self.router.has_providers()
        if strategy_fn is None and not model_ok:
            return RepairOutcome(
                finding.fingerprint(),
                "skipped",
                False,
                message="no deterministic strategy for this rule and no model provider available",
            )

        ctx = AgentContext(task_id=task_id, project_root=project_root.resolve(), router=self.router)
        root = Path(project_root).resolve()
        try:
            wt: Worktree = self.worktrees.create(root, task_id, finding.fingerprint())
        except Exception as exc:  # worktree creation failure is reported, not fatal
            return RepairOutcome(
                finding.fingerprint(),
                "failed",
                False,
                message=redact(f"cannot create worktree: {exc}"),
            )
        outcome = RepairOutcome(
            finding_id=finding.fingerprint(),
            status="failed",
            verified=False,
            worktree_notes=list(wt.notes),
            dirty_files_copied=list(wt.dirty_files_copied),
        )
        try:
            target = wt.path / finding.location.path
            if (
                not eligible(finding.location.path)
                or not target.is_file()
                or target.resolve() != target
            ):
                outcome.message = f"target file not found in worktree: {finding.location.path}"
                return outcome
            try:
                before_text = (
                    checked_source(target, snapshot)
                    if snapshot is not None
                    else target.read_text(encoding="utf-8", errors="replace")
                )
            except PatchConflict as exc:
                outcome.message = exc.message
                return outcome
            baseline: dict[str, Any] | None = None
            if self.settings.run_tests and has_tests and test_command:
                baseline = await self._run_test(ctx, wt, test_command, "baseline")
            feedback: list[dict[str, Any]] = []
            max_attempts = max(1, self.settings.max_attempts_per_finding)
            for attempt_no in range(previous_count + 1, max_attempts + 1):
                attempt, _patch_text = await self._try_attempt(
                    finding=finding,
                    attempt_no=attempt_no,
                    before_text=before_text,
                    target=target,
                    wt=wt,
                    ctx=ctx,
                    baseline=baseline,
                    feedback=feedback,
                    has_tests=has_tests,
                    test_command=test_command,
                    # First try of this invocation, not necessarily first in the audit.
                    strategy_fn=strategy_fn if attempt_no == previous_count + 1 else None,
                    model_ok=model_ok,
                )
                attempt.baseline = baseline
                outcome.attempts.append(attempt)
                if on_attempt is not None:
                    res = on_attempt(attempt)
                    if inspect.isawaitable(res):
                        await res
                if attempt.status == "succeeded":
                    outcome.status = "succeeded"
                    outcome.verified = bool(
                        attempt.regression
                        and attempt.regression.get("status") == "passed"
                        and attempt.regression.get("ok")
                        and attempt.tests
                    )
                    outcome.message = (
                        "patch applied, reviewed and verified"
                        if outcome.verified
                        else "patch applied and reviewed (no dynamic verification)"
                    )
                    return outcome
                feedback.append(
                    {
                        "attempt": attempt_no,
                        "error": attempt.error,
                        "review_reasons": (attempt.review or {}).get("reasons", [])[:5],
                    }
                )
                # Further attempts in this invocation would require a model.
                if not model_ok or (attempt.patch is None and attempt.strategy == "no_patch"):
                    break
            outcome.message = (
                outcome.message or f"no successful repair after {len(outcome.attempts)} attempt(s)"
            )
            return outcome
        finally:
            self.worktrees.remove(wt)

    async def _try_attempt(
        self,
        *,
        finding: FindingDraft,
        attempt_no: int,
        before_text: str,
        target: Path,
        wt: Worktree,
        ctx: AgentContext,
        baseline: dict[str, Any] | None,
        feedback: list[dict[str, Any]],
        has_tests: bool,
        test_command: list[str] | None,
        strategy_fn: Any,
        model_ok: bool,
    ) -> tuple[AttemptOutcome, str | None]:
        attempt = AttemptOutcome(attempt_no=attempt_no, status="failed")
        patch_text: str | None = None

        if strategy_fn is not None:
            res = apply_strategy(finding.rule_id, before_text, finding)
            if res is not None and res.new_text:
                patch_text = make_unified_diff(finding.location.path, before_text, res.new_text)
                attempt.generator = "deterministic"
                attempt.strategy = f"rule:{finding.rule_id}"
                attempt.status = "planned"
            else:
                attempt.strategy = "deterministic-failed"
                attempt.error = res.description if res else "deterministic strategy unavailable"

        if patch_text is None:
            if not model_ok:
                if attempt.generator == "":
                    attempt.strategy = "no_patch"
                    attempt.error = attempt.error or "no repair strategy available"
                attempt.status = "failed"
                return attempt, None
            patch_text, gen_err = await self._model_patch(finding, before_text, wt, ctx, feedback)
            attempt.generator = "model"
            attempt.strategy = "model"
            if patch_text is None:
                attempt.error = gen_err or "model produced no patch"
                attempt.status = "failed"
                return attempt, None

        patch_text = normalize_diff(patch_text, finding.location.path)
        added, removed = diff_line_counts(patch_text)
        attempt.patch = redact(patch_text)
        attempt.lines_added = added
        attempt.lines_removed = removed
        if added + removed == 0:
            attempt.error = "empty patch"
            return attempt, None
        if not patch_allowed(patch_text, finding.location.path, self.settings.max_patch_lines):
            attempt.status = "failed"
            attempt.error = "patch does not apply: rejected by scope or size policy"
            return attempt, None
        attempt.files = [finding.location.path]
        ok, msg = check_patch(wt.path, patch_text)
        if not ok:
            attempt.error = f"patch does not apply: {msg}"
            return attempt, None
        ok, msg = apply_patch(wt.path, patch_text)
        if not ok:
            attempt.error = f"patch application failed: {msg}"
            return attempt, None
        attempt.applied = True
        after_text = target.read_text(encoding="utf-8", errors="replace")

        regression_ok = True
        test_status = "not_run"
        if self.settings.run_tests and has_tests and test_command:
            after = await self._run_test(ctx, wt, test_command, "regression")
            attempt.tests.append(after)
            regression_ok, test_status = self._compare_tests(baseline, after)
            attempt.regression = {"ok": regression_ok, "status": test_status}

        if not regression_ok:
            attempt.status = "rolled_back"
            attempt.error = f"regression tests failed (status={test_status})"
            self.worktrees.reset(wt)
            attempt.rolled_back = True
            return attempt, patch_text

        review_input = ReviewInput(
            finding=finding_brief(finding),
            diff=patch_text,
            file_path=finding.location.path,
            before=before_text,
            after=after_text,
            test_status=test_status,
            max_patch_lines=self.settings.max_patch_lines,
        )
        review_res = await self.review_agent.run(review_input, ctx)
        if review_res.output.verdict == "approve" and review_res.status == AgentStatus.FAILED:
            review_dict: dict[str, Any] = {
                "verdict": "reject",
                "reasons": [review_res.error or "review agent failed"],
            }
        else:
            review_dict = review_res.output.model_dump()
        attempt.review = review_dict

        if review_dict.get("verdict") != "approve":
            attempt.status = "rejected"
            attempt.error = (
                "; ".join(str(r) for r in review_dict.get("reasons", [])[:5])
                or "review rejected the patch"
            )
            self.worktrees.reset(wt)
            attempt.rolled_back = True
            return attempt, patch_text
        attempt.status = "succeeded"
        return attempt, patch_text

    async def _model_patch(
        self,
        finding: FindingDraft,
        before_text: str,
        wt: Worktree,
        ctx: AgentContext,
        feedback: list[dict[str, Any]],
    ) -> tuple[str | None, str | None]:
        inp = RepairInput(
            finding=finding_brief(finding),
            file_path=finding.location.path,
            file_content=before_text,
            previous_attempts=feedback[-3:],
            max_patch_lines=self.settings.max_patch_lines,
        )
        res = await self.repair_agent.run(inp, ctx)
        out = res.output
        if res.status == AgentStatus.FAILED:
            return None, res.error or "repair agent failed"
        if not out.patch:
            return None, out.analysis or res.error or "model returned no patch"
        return out.patch, None

    async def _run_test(
        self, ctx: AgentContext, wt: Worktree, command: list[str], kind: str
    ) -> dict[str, Any]:
        timeout_s = self.sandbox_policy.timeout_s if self.sandbox_policy else 300.0
        res = await self.test_agent.run(
            TestInput(workdir=str(wt.path), command=list(command), timeout_s=timeout_s, kind=kind),
            ctx,
        )
        out = res.output
        return {
            "kind": kind,
            "status": out.status,
            "exit_code": out.exit_code,
            "passed": out.passed,
            "failed": out.failed,
            "errors": out.errors,
            "skipped": out.skipped,
            "duration_ms": out.duration_ms,
            "excerpt": out.excerpt[-2000:],
            "command": out.command,
            "notes": out.notes,
        }

    _compare_tests = staticmethod(compare_tests)
