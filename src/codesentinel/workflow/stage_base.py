"""Stage handlers for the 15-stage audit workflow."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from codesentinel.agents.base import AgentContext, AgentResult
from codesentinel.agents.schemas import (
    FindingBrief,
)
from codesentinel.core.enums import (
    EventType,
    FindingStatus,
    StageStatus,
)
from codesentinel.core.ids import new_id
from codesentinel.core.logging import get_logger
from codesentinel.core.models import FindingDraft
from codesentinel.core.redaction import redact
from codesentinel.storage.models import (
    AgentExecution,
    Finding,
)
from codesentinel.storage.repositories import (
    AgentExecutionRepository,
    FindingRepository,
)
from codesentinel.workflow.context import WorkflowContext

log = get_logger(__name__)

MAX_AI_FILE_CHARS = 16_000
REPAIR_ROUND_RE = re.compile(r"#r(\d+)$")


@dataclass
class StageResult:
    status: StageStatus
    summary: dict[str, Any] = field(default_factory=dict)
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    recoverable: bool = False

    @property
    def ok(self) -> bool:
        return self.status in (StageStatus.SUCCEEDED, StageStatus.SKIPPED)


def _now() -> datetime:
    return datetime.now(UTC)


def _round_of(key: str) -> int:
    m = REPAIR_ROUND_RE.search(key)
    return int(m.group(1)) if m else 1


class StageBase:
    def __init__(self, ctx: WorkflowContext) -> None:
        self.ctx = ctx

    def _agent_ctx(self) -> AgentContext:
        files = {}
        if self.ctx.inventory is not None:
            files = {sf.rel_path: sf for sf in self.ctx.inventory.files}
        return AgentContext(
            task_id=self.ctx.task_id,
            project_root=self.ctx.root,
            router=self.ctx.container.router,
            profile=self.ctx.profile,
            files=files,
            architecture=self.ctx.architecture,
            logger=log,
        )

    def _record_agent(self, stage: str, result: AgentResult, input_summary: dict[str, Any]) -> str:
        with self.ctx.db.session() as s:
            row = AgentExecution(
                id=new_id("agent"),
                task_id=self.ctx.task_id,
                stage=stage,
                agent_name=result.agent,
                status=result.status.value,
                provider_id=result.provider_id,
                model_name=result.model_name,
                input_summary=input_summary,
                output_json=result.output.model_dump(mode="json"),
                tokens_in=result.tokens_in,
                tokens_out=result.tokens_out,
                latency_ms=result.latency_ms,
                attempts=result.attempts,
                degraded=result.degraded,
                error=redact(result.error) if result.error else None,
                finished_at=_now(),
            )
            AgentExecutionRepository(s).add(row)
        self.ctx.emit(
            EventType.AGENT_FINISHED,
            {
                "stage": stage,
                "agent": result.agent,
                "status": result.status.value,
                "degraded": result.degraded,
                "tokens_in": result.tokens_in,
                "tokens_out": result.tokens_out,
                "latency_ms": result.latency_ms,
            },
        )
        return row.id

    def _findings_by_fingerprint(self) -> dict[str, Finding]:
        with self.ctx.db.session() as s:
            rows = FindingRepository(s).all_for_task(self.ctx.task_id)
            return {r.fingerprint: r for r in rows}

    def _set_finding_status(
        self,
        repo: FindingRepository,
        row: Finding,
        status: FindingStatus,
        reason: str,
        actor: str = "system",
        pending: list[dict[str, Any]] | None = None,
    ) -> None:
        """Update status + history. Events are deferred via ``pending`` when a session is open."""
        if row.status == status.value:
            return
        previous = row.status
        repo.set_status(row, status, reason, actor)
        payload = {
            "finding_id": row.id,
            "rule_id": row.rule_id,
            "from": previous,
            "to": status.value,
            "reason": reason,
        }
        if pending is not None:
            pending.append(payload)
        else:
            self.ctx.emit(EventType.FINDING_STATUS, payload)

    def _flush_events(self, pending: list[dict[str, Any]]) -> None:
        for payload in pending:
            self.ctx.emit(EventType.FINDING_STATUS, payload)

    @staticmethod
    def _brief(draft: FindingDraft) -> FindingBrief:
        return FindingBrief(
            rule_id=draft.rule_id,
            title=draft.title,
            category=draft.category.value,
            severity=draft.severity,
            file_path=draft.location.path,
            line=draft.location.line,
            message=draft.message,
            snippet=draft.snippet,
            root_cause=draft.root_cause,
            trigger_condition=draft.trigger_condition,
            impact=draft.impact,
            remediation=draft.remediation,
        )
