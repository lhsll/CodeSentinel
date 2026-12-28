"""Repair steps: workflow stage implementations."""

from __future__ import annotations

from typing import Any

from codesentinel.agents.schemas import (
    RepairInput,
    TestInput,
)
from codesentinel.core.enums import (
    EventType,
    FindingStatus,
    RepairStatus,
    StageStatus,
)
from codesentinel.core.ids import new_id
from codesentinel.core.models import FindingDraft
from codesentinel.core.redaction import redact
from codesentinel.repair.patch import (
    diff_files,
    diff_line_counts,
    make_unified_diff,
    normalize_diff,
)
from codesentinel.repair.policy import checked_source, eligible
from codesentinel.repair.strategies import apply_strategy, get_strategy
from codesentinel.repair.worktree import Worktree
from codesentinel.storage.models import (
    Patch,
    RepairAttempt,
    TestExecution,
)
from codesentinel.storage.repositories import (
    FindingRepository,
    RepairRepository,
)
from codesentinel.workflow.context import draft_from_finding_row
from codesentinel.workflow.stage_base import (
    StageBase,
    StageResult,
    _now,
    _round_of,
)


class RepairSteps(StageBase):
    def _plan_items(self) -> list[dict[str, Any]]:
        return list(
            self.ctx.checkpoints.get("repair_planning", {}).get("data", {}).get("items", [])
        )

    @staticmethod
    def _attempt_for(session: Any, finding_id: str, round_no: int) -> RepairAttempt | None:
        attempts = [
            a
            for a in RepairRepository(session).list_attempts(finding_id=finding_id)
            if a.attempt_no == round_no
        ]
        return attempts[-1] if attempts else None

    @staticmethod
    def _latest_patch(session: Any, attempt_id: str) -> Patch | None:
        patches = RepairRepository(session).patches_for_attempt(attempt_id)
        return patches[-1] if patches else None

    def _load_item(self, item: dict[str, Any], round_no: int) -> dict[str, Any] | None:
        """Read the finding/attempt/patch state into plain dicts (no session kept open)."""
        with self.ctx.db.session() as s:
            row = FindingRepository(s).get(item["finding_id"])
            if row is None:
                return None
            attempt = self._attempt_for(s, item["finding_id"], round_no)
            patch = self._latest_patch(s, attempt.id) if attempt is not None else None
            return {
                "finding_id": row.id,
                "fingerprint": row.fingerprint,
                "status": row.status,
                "draft": draft_from_finding_row(row),
                "snapshot": dict(row.validation_json or {}),
                "attempt_id": attempt.id if attempt is not None else None,
                "attempt_status": attempt.status if attempt is not None else None,
                "attempt_error": attempt.error if attempt is not None else None,
                "attempt_no": attempt.attempt_no if attempt is not None else round_no,
                "test_summary": dict(attempt.test_summary or {}) if attempt is not None else {},
                "review_json": dict(attempt.review_json or {}) if attempt is not None else {},
                "worktree_path": attempt.worktree_path if attempt is not None else None,
                "patch_id": patch.id if patch is not None else None,
                "patch": patch.content if patch is not None else None,
                "patch_files": list(patch.files or []) if patch is not None else [],
                "lines_added": patch.lines_added if patch is not None else 0,
                "lines_removed": patch.lines_removed if patch is not None else 0,
            }

    def _update_attempt(self, attempt_id: str, **fields: Any) -> None:
        with self.ctx.db.session() as s:
            attempt = RepairRepository(s).get_attempt(attempt_id)
            if attempt is None:
                return
            for key, value in fields.items():
                setattr(attempt, key, value)

    def _fail_attempt(
        self, attempt_id: str, error: str, *, status: str = RepairStatus.FAILED.value
    ) -> None:
        self._update_attempt(
            attempt_id, status=status, error=redact(error)[:1000], finished_at=_now()
        )

    def _update_patch(self, patch_id: str, **fields: Any) -> None:
        with self.ctx.db.session() as s:
            patch = RepairRepository(s).get_patch(patch_id)
            if patch is None:
                return
            for key, value in fields.items():
                setattr(patch, key, value)

    def _ensure_worktree(self, state: dict[str, Any], round_no: int) -> Worktree:
        finding_id = state["finding_id"]
        wt = self.ctx.worktrees.get(finding_id)
        if wt is not None and wt.path.exists():
            return wt
        wt = self.ctx.container.worktrees.create(
            self.ctx.root, self.ctx.task_id, f"{state['fingerprint']}-r{round_no}"
        )
        self.ctx.worktrees[finding_id] = wt
        checked_source(wt.path / state["draft"].location.path, state["snapshot"])
        if state.get("attempt_id"):
            self._update_attempt(state["attempt_id"], worktree_path=str(wt.path))
        return wt

    def _drop_worktree(self, finding_id: str) -> None:
        wt = self.ctx.worktrees.pop(finding_id, None)
        if wt is not None:
            self.ctx.container.worktrees.remove(wt)

    async def _run_tests(
        self, wt: Worktree, command: list[str], kind: str, attempt_id: str, stage_key: str
    ) -> dict[str, Any]:
        ctx = self.ctx
        res = await ctx.container.test_agent.run(
            TestInput(
                workdir=str(wt.path),
                command=list(command),
                timeout_s=ctx.settings.sandbox.timeout_s,
                kind=kind,
            ),
            self._agent_ctx(),
        )
        out = res.output
        self._record_agent(
            stage_key, res, {"workdir": str(wt.path), "kind": kind, "command": command}
        )
        with ctx.db.session() as s:
            RepairRepository(s).add_test(
                TestExecution(
                    id=new_id("test"),
                    task_id=ctx.task_id,
                    repair_attempt_id=attempt_id,
                    kind=kind,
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
        return {
            "kind": kind,
            "status": out.status,
            "exit_code": out.exit_code,
            "passed": out.passed,
            "failed": out.failed,
            "errors": out.errors,
            "skipped": out.skipped,
            "duration_ms": out.duration_ms,
            "excerpt": out.excerpt[-1500:],
            "command": out.command,
            "notes": out.notes,
        }

    async def _stage_patch_generation(self, key: str) -> StageResult:
        ctx = self.ctx
        round_no = _round_of(key)
        items = self._plan_items()
        attempted = generated = failed = skipped = 0
        for item in items:
            state = self._load_item(item, round_no)
            if (
                state is None
                or state["draft"] is None
                or state["status"] != FindingStatus.FIX_PLANNED.value
            ):
                continue
            if state["attempt_id"] is not None:
                skipped += 1
                continue
            draft: FindingDraft = state["draft"]
            target = ctx.root / draft.location.path
            if (
                not eligible(draft.location.path)
                or target.resolve() != target
                or not target.is_file()
            ):
                skipped += 1
                continue
            before_text = checked_source(target, state["snapshot"])
            with ctx.db.session() as s:
                prev = RepairRepository(s).list_attempts(finding_id=state["finding_id"])
                feedback = [
                    {
                        "attempt": a.attempt_no,
                        "error": a.error or "",
                        "review_reasons": (a.review_json or {}).get("reasons", [])[:5],
                    }
                    for a in prev[-3:]
                ]
            attempted += 1
            patch_text: str | None = None
            generator: str | None = None
            strategy_desc = ""
            error: str | None = None

            if round_no == 1 and get_strategy(draft.rule_id) is not None:
                strategy_desc = f"rule:{draft.rule_id}"
                res = apply_strategy(draft.rule_id, before_text, draft)
                if res is not None and res.new_text:
                    patch_text = make_unified_diff(draft.location.path, before_text, res.new_text)
                    generator = "deterministic"
                else:
                    strategy_desc += "+fallback"
                    error = (
                        res.description if res is not None else "deterministic strategy unavailable"
                    )

            if (
                patch_text is None
                and ctx.settings.repair.allow_ai_patches
                and ctx.container.router.has_providers()
            ):
                agent_input = RepairInput(
                    finding=self._brief(draft),
                    file_path=draft.location.path,
                    file_content=before_text,
                    previous_attempts=feedback,
                    max_patch_lines=ctx.settings.repair.max_patch_lines,
                )
                agent_res = await ctx.container.repair_agent.run(agent_input, self._agent_ctx())
                self._record_agent(
                    key,
                    agent_res,
                    {
                        "finding_id": state["finding_id"],
                        "round": round_no,
                        "previous_attempts": len(feedback),
                    },
                )
                out = agent_res.output
                if out.patch:
                    patch_text = out.patch
                    generator = "model"
                    strategy_desc = f"{strategy_desc}+model" if strategy_desc else "model"
                    error = None
                else:
                    error = out.analysis or agent_res.error or "model returned no patch"

            if patch_text and redact(patch_text) != patch_text:
                error = "patch contains redacted material; not persisted or applied"
                patch_text = None
            if patch_text is None and error is None:
                error = "no repair strategy available for this finding"

            with ctx.db.session() as s:
                attempt = RepairAttempt(
                    id=new_id("repair"),
                    finding_id=state["finding_id"],
                    task_id=ctx.task_id,
                    attempt_no=round_no,
                    status=RepairStatus.PATCH_GENERATED.value
                    if patch_text is not None
                    else RepairStatus.FAILED.value,
                    strategy=strategy_desc or None,
                    error=redact(error)[:1000] if error else None,
                    started_at=_now(),
                    finished_at=None if patch_text is not None else _now(),
                    test_summary={},
                    review_json={},
                )
                if patch_text is not None:
                    normalized = normalize_diff(patch_text, draft.location.path)
                    added, removed = diff_line_counts(normalized)
                    patch_row = Patch(
                        id=new_id("patch"),
                        repair_attempt_id=attempt.id,
                        finding_id=state["finding_id"],
                        format="unified_diff",
                        content=normalized,
                        files=diff_files(normalized),
                        lines_added=added,
                        lines_removed=removed,
                        generator=generator or "unknown",
                        validation_json={},
                        applied=False,
                    )
                    attempt.patches.append(patch_row)
                    generated += 1
                else:
                    failed += 1
                RepairRepository(s).add_attempt(attempt)
            ctx.emit(
                EventType.REPAIR_STARTED,
                {
                    "finding_id": state["finding_id"],
                    "round": round_no,
                    "attempt_id": attempt.id,
                    "generated": patch_text is not None,
                    "generator": generator,
                    "error": error,
                },
            )
        summary = {
            "round": round_no,
            "attempted": attempted,
            "generated": generated,
            "failed": failed,
            "skipped": skipped,
        }
        return StageResult(status=StageStatus.SUCCEEDED, summary=summary, data=summary)
