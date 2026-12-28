"""Review steps: workflow stage implementations."""

from __future__ import annotations

from typing import Any

from codesentinel.agents.schemas import (
    ReviewInput,
)
from codesentinel.core.enums import (
    EventType,
    FindingStatus,
    RepairStatus,
    StageStatus,
)
from codesentinel.core.models import FindingDraft
from codesentinel.repair.patch import (
    apply_patch,
)
from codesentinel.storage.repositories import (
    FindingRepository,
)
from codesentinel.workflow.repair_steps import RepairSteps
from codesentinel.workflow.stage_base import StageResult, _now, _round_of


class ReviewSteps(RepairSteps):
    async def _stage_independent_review(self, key: str) -> StageResult:
        ctx = self.ctx
        round_no = _round_of(key)
        reviewer = ctx.container.review_agent
        approved = rejected = skipped = 0
        pending_review_events: list[dict[str, Any]] = []
        for item in self._plan_items():
            state = self._load_item(item, round_no)
            if (
                state is None
                or state["attempt_id"] is None
                or state["attempt_status"]
                not in (RepairStatus.TESTS_PASSED.value, RepairStatus.TESTS_SKIPPED.value)
            ):
                skipped += 1
                continue
            attempt_id = state["attempt_id"]
            draft: FindingDraft = state["draft"]
            wt = self.ctx.worktrees.get(state["finding_id"])
            if wt is None or not wt.path.exists():
                wt = self._ensure_worktree(state, round_no)
                ok, msg = apply_patch(wt.path, state["patch"] or "")
                if not ok:
                    self._fail_attempt(attempt_id, f"could not re-apply patch after resume: {msg}")
                    self._drop_worktree(state["finding_id"])
                    rejected += 1
                    continue
            before_text = (
                (ctx.root / draft.location.path).read_text(encoding="utf-8", errors="replace")
                if (ctx.root / draft.location.path).is_file()
                else ""
            )
            after_path = wt.path / draft.location.path
            after_text = (
                after_path.read_text(encoding="utf-8", errors="replace")
                if after_path.is_file()
                else None
            )
            test_summary = state["test_summary"]
            regression = test_summary.get("regression", {"ok": True, "status": "not_run"})
            review_input = ReviewInput(
                finding=self._brief(draft),
                diff=state["patch"] or "",
                file_path=draft.location.path,
                before=before_text,
                after=after_text,
                test_status=regression.get("status", "not_run"),
                max_patch_lines=ctx.settings.repair.max_patch_lines,
                extra_changed_files=[
                    f for f in test_summary.get("changed_files", []) if f != draft.location.path
                ],
            )
            review_res = await reviewer.run(review_input, self._agent_ctx())
            self._record_agent(
                key, review_res, {"finding_id": state["finding_id"], "round": round_no}
            )
            review_dict = review_res.output.model_dump()
            if review_res.output.verdict == "approve" and review_res.status.value == "failed":
                review_dict = {
                    "verdict": "reject",
                    "reasons": [review_res.error or "review agent failed"],
                }
            self._update_attempt(attempt_id, review_json=review_dict)
            if review_dict.get("verdict") != "approve":
                reason = (
                    "; ".join(str(r) for r in review_dict.get("reasons", [])[:5])
                    or "review rejected the patch"
                )
                self._fail_attempt(
                    attempt_id, f"review rejected: {reason}", status=RepairStatus.REJECTED.value
                )
                self._drop_worktree(state["finding_id"])
                rejected += 1
                continue
            self._update_attempt(
                attempt_id, status=RepairStatus.SUCCEEDED.value, finished_at=_now(), error=None
            )
            self._drop_worktree(state["finding_id"])
            approved += 1
            tests_ran = regression.get("status") == "passed"
            pending_status: list[dict[str, Any]] = []
            with ctx.db.session() as s:
                repo = FindingRepository(s)
                row = repo.get(state["finding_id"])
                if row is not None:
                    self._set_finding_status(
                        repo,
                        row,
                        FindingStatus.FIXED,
                        "patch applied and approved by independent review",
                        "reviewer",
                        pending_status,
                    )
                    if tests_ran and regression.get("ok"):
                        self._set_finding_status(
                            repo,
                            row,
                            FindingStatus.VERIFIED,
                            "regression tests passed after patch",
                            "tester",
                            pending_status,
                        )
            self._flush_events(pending_status)
            pending_review_events.append(
                {
                    "finding_id": state["finding_id"],
                    "round": round_no,
                    "attempt_id": attempt_id,
                    "status": "succeeded",
                    "verified": bool(tests_ran and regression.get("ok")),
                }
            )

        for payload in pending_review_events:
            ctx.emit(EventType.REPAIR_FINISHED, payload)
        needs_next = False
        if (
            round_no < ctx.max_repair_rounds
            and ctx.settings.repair.allow_ai_patches
            and ctx.container.router.has_providers()
        ):
            with ctx.db.session() as s:
                for item in self._plan_items():
                    a = self._attempt_for(s, item["finding_id"], round_no)
                    if a is not None and a.status in (
                        RepairStatus.FAILED.value,
                        RepairStatus.ROLLED_BACK.value,
                        RepairStatus.REJECTED.value,
                    ):
                        needs_next = True
                        break
        ctx.needs_repair_round = needs_next
        if not needs_next:
            pending_fail: list[dict[str, Any]] = []
            with ctx.db.session() as s:
                frepo = FindingRepository(s)
                for item in self._plan_items():
                    row = frepo.get(item["finding_id"])
                    if row is None or row.status != FindingStatus.FIX_PLANNED.value:
                        continue
                    a = self._attempt_for(s, item["finding_id"], round_no)
                    if a is None:
                        self._set_finding_status(
                            frepo,
                            row,
                            FindingStatus.UNRESOLVED,
                            "repair was planned but not attempted",
                            "repair-engine",
                            pending_fail,
                        )
                    else:
                        self._set_finding_status(
                            frepo,
                            row,
                            FindingStatus.FAILED,
                            f"automatic repair failed after {a.attempt_no} attempt(s): {a.error or 'unknown error'}"[
                                :400
                            ],
                            "repair-engine",
                            pending_fail,
                        )
            self._flush_events(pending_fail)
        summary = {
            "round": round_no,
            "approved": approved,
            "rejected": rejected,
            "skipped": skipped,
            "needs_next_round": needs_next,
        }
        return StageResult(status=StageStatus.SUCCEEDED, summary=summary, data=summary)
