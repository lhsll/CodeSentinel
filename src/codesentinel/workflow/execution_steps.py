"""Execution steps: workflow stage implementations."""

from __future__ import annotations

from codesentinel.core.enums import (
    RepairStatus,
    StageStatus,
)
from codesentinel.core.models import FindingDraft
from codesentinel.repair.patch import (
    apply_patch,
    check_patch,
)
from codesentinel.repair.policy import compare_tests, patch_allowed
from codesentinel.repair.receipt import patch_receipt, run_counts
from codesentinel.repair.worktree import worktree_changed_files
from codesentinel.workflow.repair_steps import RepairSteps
from codesentinel.workflow.stage_base import StageResult, _round_of


class ExecutionSteps(RepairSteps):
    async def _stage_patch_validation(self, key: str) -> StageResult:
        ctx = self.ctx
        round_no = _round_of(key)
        profile = ctx.ensure_profile()
        applied = failed = skipped = 0
        for item in self._plan_items():
            state = self._load_item(item, round_no)
            if (
                state is None
                or state["attempt_id"] is None
                or state["attempt_status"] != RepairStatus.PATCH_GENERATED.value
            ):
                skipped += 1
                continue
            attempt_id = state["attempt_id"]
            draft: FindingDraft = state["draft"]
            if state["patch"] is None:
                self._fail_attempt(attempt_id, "no patch record")
                failed += 1
                continue
            if not patch_allowed(
                state["patch"], draft.location.path, ctx.settings.repair.max_patch_lines
            ):
                self._fail_attempt(
                    attempt_id, "patch does not apply: rejected by scope or size policy"
                )
                failed += 1
                continue
            if state["patch_files"] != [draft.location.path]:
                self._fail_attempt(
                    attempt_id, f"patch touches unexpected files: {state['patch_files']}"
                )
                failed += 1
                continue
            if state["lines_added"] + state["lines_removed"] > ctx.settings.repair.max_patch_lines:
                self._fail_attempt(
                    attempt_id,
                    f"patch changes {state['lines_added'] + state['lines_removed']} lines (limit {ctx.settings.repair.max_patch_lines})",
                )
                failed += 1
                continue
            wt = self._ensure_worktree(state, round_no)
            test_summary = state["test_summary"]
            if (
                ctx.settings.repair.run_tests
                and profile.has_tests
                and profile.test_command
                and "baseline" not in test_summary
            ):
                baseline = await self._run_tests(
                    wt, profile.test_command, "baseline", attempt_id, key
                )
                test_summary = {**test_summary, "baseline": baseline}
                self._update_attempt(attempt_id, test_summary=test_summary)
            ok, msg = check_patch(wt.path, state["patch"])
            if not ok:
                self._fail_attempt(attempt_id, f"patch does not apply: {msg}")
                self._drop_worktree(state["finding_id"])
                failed += 1
                continue
            ok, msg = apply_patch(wt.path, state["patch"])
            if not ok:
                self._fail_attempt(attempt_id, f"patch application failed: {msg}")
                self._drop_worktree(state["finding_id"])
                failed += 1
                continue
            self._update_patch(
                state["patch_id"],
                applied=True,
                validation_json={
                    "receipt": patch_receipt(attempt_id, state["snapshot"], state["patch"]),
                    "applies": True,
                    "scope_ok": True,
                    "max_lines_ok": True,
                    "worktree": str(wt.path),
                },
            )
            self._update_attempt(
                attempt_id,
                status=RepairStatus.APPLIED.value,
                worktree_path=str(wt.path),
                test_summary={**test_summary, "applied": True},
            )
            applied += 1
        summary = {"round": round_no, "applied": applied, "failed": failed, "skipped": skipped}
        return StageResult(status=StageStatus.SUCCEEDED, summary=summary, data=summary)

    async def _stage_isolated_execution(self, key: str) -> StageResult:
        round_no = _round_of(key)
        verified = failed = skipped = 0
        for item in self._plan_items():
            state = self._load_item(item, round_no)
            if (
                state is None
                or state["attempt_id"] is None
                or state["attempt_status"] != RepairStatus.APPLIED.value
            ):
                skipped += 1
                continue
            attempt_id = state["attempt_id"]
            wt = self.ctx.worktrees.get(state["finding_id"])
            if wt is None or not wt.path.exists():
                wt = self._ensure_worktree(state, round_no)
                ok, msg = apply_patch(wt.path, state["patch"] or "")
                if not ok:
                    self._fail_attempt(attempt_id, f"could not re-apply patch after resume: {msg}")
                    self._drop_worktree(state["finding_id"])
                    failed += 1
                    continue
            changed = worktree_changed_files(wt)
            expected = set(state["patch_files"])
            if not changed or set(changed) != expected:
                self._fail_attempt(
                    attempt_id,
                    f"worktree changes {changed} do not match patch files {sorted(expected)}",
                )
                self._drop_worktree(state["finding_id"])
                failed += 1
                continue
            test_summary = {**state["test_summary"], "executed": True, "changed_files": changed}
            self._update_attempt(
                attempt_id, status=RepairStatus.EXECUTED.value, test_summary=test_summary
            )
            verified += 1
        summary = {"round": round_no, "executed": verified, "failed": failed, "skipped": skipped}
        return StageResult(status=StageStatus.SUCCEEDED, summary=summary, data=summary)

    async def _stage_regression_testing(self, key: str) -> StageResult:
        ctx = self.ctx
        round_no = _round_of(key)
        profile = ctx.ensure_profile()
        passed = failed = skipped = 0
        for item in self._plan_items():
            state = self._load_item(item, round_no)
            if (
                state is None
                or state["attempt_id"] is None
                or state["attempt_status"] != RepairStatus.EXECUTED.value
            ):
                skipped += 1
                continue
            attempt_id = state["attempt_id"]
            wt = self.ctx.worktrees.get(state["finding_id"])
            if wt is None or not wt.path.exists():
                wt = self._ensure_worktree(state, round_no)
                ok, msg = apply_patch(wt.path, state["patch"] or "")
                if not ok:
                    self._fail_attempt(attempt_id, f"could not re-apply patch after resume: {msg}")
                    self._drop_worktree(state["finding_id"])
                    failed += 1
                    continue
            test_summary = dict(state["test_summary"])
            if ctx.settings.repair.run_tests and profile.has_tests and profile.test_command:
                baseline = test_summary.get("baseline")
                after = await self._run_tests(
                    wt, profile.test_command, "regression", attempt_id, key
                )
                ok, status = compare_tests(baseline, after)
                test_summary["regression"] = {"ok": ok, "status": status}
                test_summary["after"] = run_counts(after)
                if ok:
                    self._update_attempt(
                        attempt_id,
                        status=RepairStatus.TESTS_PASSED.value
                        if status == "passed"
                        else RepairStatus.TESTS_SKIPPED.value,
                        test_summary=test_summary,
                    )
                    if status == "passed":
                        passed += 1
                    else:
                        skipped += 1
                else:
                    self._fail_attempt(
                        attempt_id,
                        f"regression tests failed (status={status})",
                        status=RepairStatus.ROLLED_BACK.value,
                    )
                    self._update_attempt(attempt_id, test_summary=test_summary)
                    self._drop_worktree(state["finding_id"])
                    failed += 1
            else:
                test_summary["regression"] = {"ok": True, "status": "not_run"}
                self._update_attempt(
                    attempt_id, status=RepairStatus.TESTS_SKIPPED.value, test_summary=test_summary
                )
                skipped += 1
        summary = {
            "round": round_no,
            "passed": passed,
            "failed": failed,
            "skipped": skipped,
            "tests_configured": bool(profile.has_tests and profile.test_command),
        }
        return StageResult(status=StageStatus.SUCCEEDED, summary=summary, data=summary)
