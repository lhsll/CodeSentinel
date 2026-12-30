"""Repositories: the only place that talks to SQLAlchemy sessions."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, List

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, load_only

from codesentinel.core.enums import FindingStatus
from codesentinel.storage.models import (
    AgentExecution,
    AuditReport,
    AuditTask,
    EventLog,
    Finding,
    FindingHistory,
    ModelProvider,
    Patch,
    Project,
    RepairAttempt,
    SystemConfig,
    TestExecution,
    WorkflowExecution,
)


def _now() -> datetime:
    return datetime.now(UTC)


class ProjectRepository:
    def __init__(self, session: Session) -> None:
        self.s = session

    def add(self, project: Project) -> Project:
        self.s.add(project)
        self.s.flush()
        return project

    def get(self, project_id: str) -> Project | None:
        return self.s.get(Project, project_id)

    def get_by_path(self, root_path: str) -> Project | None:
        return self.s.scalar(select(Project).where(Project.root_path == root_path))

    def list(
        self, *, offset: int = 0, limit: int = 50, search: str | None = None
    ) -> tuple[List[Project], int]:
        stmt = select(Project)
        count_stmt = select(func.count()).select_from(Project)
        if search:
            like = f"%{search}%"
            stmt = stmt.where(Project.name.ilike(like) | Project.root_path.ilike(like))
            count_stmt = count_stmt.where(Project.name.ilike(like) | Project.root_path.ilike(like))
        total = int(self.s.scalar(count_stmt) or 0)
        rows = list(
            self.s.scalars(stmt.order_by(Project.created_at.desc()).offset(offset).limit(limit))
        )
        return rows, total

    def touch_audit(self, project: Project, when: datetime | None = None) -> None:
        project.last_audit_at = when or _now()


class TaskRepository:
    def __init__(self, session: Session) -> None:
        self.s = session

    def add(self, task: AuditTask) -> AuditTask:
        self.s.add(task)
        self.s.flush()
        return task

    def get(self, task_id: str) -> AuditTask | None:
        return self.s.get(AuditTask, task_id)

    def list(
        self,
        *,
        project_id: str | None = None,
        status: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[List[AuditTask], int]:
        stmt = select(AuditTask)
        count_stmt = select(func.count()).select_from(AuditTask)
        if project_id:
            stmt = stmt.where(AuditTask.project_id == project_id)
            count_stmt = count_stmt.where(AuditTask.project_id == project_id)
        if status:
            stmt = stmt.where(AuditTask.status == status)
            count_stmt = count_stmt.where(AuditTask.status == status)
        total = int(self.s.scalar(count_stmt) or 0)
        rows = list(
            self.s.scalars(stmt.order_by(AuditTask.created_at.desc()).offset(offset).limit(limit))
        )
        return rows, total


class WorkflowRepository:
    def __init__(self, session: Session) -> None:
        self.s = session

    def add(self, execution: WorkflowExecution) -> WorkflowExecution:
        self.s.add(execution)
        self.s.flush()
        return execution

    def get(self, execution_id: str) -> WorkflowExecution | None:
        return self.s.get(WorkflowExecution, execution_id)

    def get_latest_for_task(self, task_id: str) -> WorkflowExecution | None:
        return self.s.scalar(
            select(WorkflowExecution)
            .where(WorkflowExecution.task_id == task_id)
            .order_by(WorkflowExecution.created_at.desc())
            .limit(1)
        )


class AgentExecutionRepository:
    def __init__(self, session: Session) -> None:
        self.s = session

    def add(self, execution: AgentExecution) -> AgentExecution:
        self.s.add(execution)
        self.s.flush()
        return execution

    def get(self, execution_id: str) -> AgentExecution | None:
        return self.s.get(AgentExecution, execution_id)

    def list_by_task(self, task_id: str) -> List[AgentExecution]:
        return list(
            self.s.scalars(
                select(AgentExecution)
                .where(AgentExecution.task_id == task_id)
                .order_by(AgentExecution.created_at)
            )
        )


class FindingRepository:
    def __init__(self, session: Session) -> None:
        self.s = session

    def add(self, finding: Finding) -> Finding:
        self.s.add(finding)
        self.s.flush()
        return finding

    def get(self, finding_id: str) -> Finding | None:
        return self.s.get(Finding, finding_id)

    def list(
        self,
        *,
        task_id: str | None = None,
        project_id: str | None = None,
        category: str | None = None,
        severity: str | None = None,
        status: str | None = None,
        search: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> tuple[List[Finding], int]:
        stmt = select(Finding)
        count_stmt = select(func.count()).select_from(Finding)
        conditions = []
        if task_id:
            conditions.append(Finding.task_id == task_id)
        if project_id:
            conditions.append(Finding.project_id == project_id)
        if category:
            conditions.append(Finding.category == category)
        if severity:
            conditions.append(Finding.severity == severity)
        if status:
            conditions.append(Finding.status == status)
        if search:
            like = f"%{search}%"
            conditions.append(
                Finding.title.ilike(like)
                | Finding.message.ilike(like)
                | Finding.file_path.ilike(like)
            )
        for cond in conditions:
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)
        total = int(self.s.scalar(count_stmt) or 0)
        rows = list(
            self.s.scalars(
                stmt.order_by(Finding.severity, Finding.file_path, Finding.line)
                .offset(offset)
                .limit(limit)
            )
        )
        return rows, total

    def all_for_task(self, task_id: str) -> List[Finding]:
        return list(
            self.s.scalars(select(Finding).where(Finding.task_id == task_id).order_by(Finding.id))
        )

    def add_history(
        self, finding_id: str, from_status: str | None, to_status: str, reason: str, actor: str
    ) -> FindingHistory:
        entry = FindingHistory(
            finding_id=finding_id,
            from_status=from_status,
            to_status=to_status,
            reason=reason,
            actor=actor,
        )
        self.s.add(entry)
        self.s.flush()
        return entry

    def history(self, finding_id: str) -> List[FindingHistory]:
        return list(
            self.s.scalars(
                select(FindingHistory)
                .where(FindingHistory.finding_id == finding_id)
                .order_by(FindingHistory.id)
            )
        )

    def set_status(
        self, finding: Finding, status: FindingStatus, reason: str, actor: str = "system"
    ) -> Finding:
        previous = finding.status
        finding.status = status.value
        finding.updated_at = _now()
        self.add_history(finding.id, previous, status.value, reason, actor)
        self.s.flush()
        return finding


class RepairRepository:
    def __init__(self, session: Session) -> None:
        self.s = session

    def add_attempt(self, attempt: RepairAttempt) -> RepairAttempt:
        self.s.add(attempt)
        self.s.flush()
        return attempt

    def get_attempt(self, attempt_id: str) -> RepairAttempt | None:
        return self.s.get(RepairAttempt, attempt_id)

    def list_attempts(
        self, *, task_id: str | None = None, finding_id: str | None = None
    ) -> List[RepairAttempt]:
        stmt = select(RepairAttempt)
        if task_id:
            stmt = stmt.where(RepairAttempt.task_id == task_id)
        if finding_id:
            stmt = stmt.where(RepairAttempt.finding_id == finding_id)
        return list(self.s.scalars(stmt.order_by(RepairAttempt.started_at)))

    def with_evidence(self, attempt_id: str) -> RepairAttempt | None:
        """Read one attempt with its owners, patch and test rows in one statement."""
        stmt = (
            select(RepairAttempt)
            .where(RepairAttempt.id == attempt_id)
            .options(
                joinedload(RepairAttempt.finding)
                .joinedload(Finding.task)
                .joinedload(AuditTask.project)
                .load_only(Project.root_path),
                joinedload(RepairAttempt.patches),
                joinedload(RepairAttempt.tests),
            )
        )
        return self.s.scalars(stmt).unique().one_or_none()

    def brief_page(
        self, *, task_id: str | None, finding_id: str | None, offset: int, limit: int
    ) -> tuple[List[RepairAttempt], int]:
        """Recent attempts, without loading diffs, excerpts, reviews or worktree paths."""
        a = RepairAttempt
        filters = []
        if task_id is not None:
            filters.append(a.task_id == task_id)
        if finding_id is not None:
            filters.append(a.finding_id == finding_id)
        total = int(self.s.scalar(select(func.count()).select_from(a).where(*filters)) or 0)
        stmt = (
            select(a)
            .where(*filters)
            .options(
                load_only(
                    a.id,
                    a.task_id,
                    a.finding_id,
                    a.attempt_no,
                    a.status,
                    a.strategy,
                    a.started_at,
                    a.finished_at,
                    raiseload=True,
                ),
                joinedload(a.finding).load_only(
                    Finding.id, Finding.title, Finding.rule_id, raiseload=True
                ),
            )
            .order_by(a.started_at.desc(), a.id.desc())
            .offset(min(total, offset))
            .limit(limit)
        )
        return list(self.s.scalars(stmt)), total

    def next_attempt_no(self, finding_id: str) -> int:
        current = self.s.scalar(
            select(func.max(RepairAttempt.attempt_no)).where(RepairAttempt.finding_id == finding_id)
        )
        return int(current or 0) + 1

    def add_patch(self, patch: Patch) -> Patch:
        self.s.add(patch)
        self.s.flush()
        return patch

    def get_patch(self, patch_id: str) -> Patch | None:
        return self.s.get(Patch, patch_id)

    def patches_for_attempt(self, attempt_id: str) -> List[Patch]:
        return list(
            self.s.scalars(
                select(Patch)
                .where(Patch.repair_attempt_id == attempt_id)
                .order_by(Patch.created_at)
            )
        )

    def add_test(self, test: TestExecution) -> TestExecution:
        self.s.add(test)
        self.s.flush()
        return test

    def tests_for_attempt(self, attempt_id: str) -> List[TestExecution]:
        return list(
            self.s.scalars(
                select(TestExecution)
                .where(TestExecution.repair_attempt_id == attempt_id)
                .order_by(TestExecution.created_at)
            )
        )

    def tests_for_task(self, task_id: str) -> List[TestExecution]:
        return list(
            self.s.scalars(
                select(TestExecution)
                .where(TestExecution.task_id == task_id)
                .order_by(TestExecution.created_at)
            )
        )


class ReportRepository:
    def __init__(self, session: Session) -> None:
        self.s = session

    def add(self, report: AuditReport) -> AuditReport:
        self.s.add(report)
        self.s.flush()
        return report

    def get(self, report_id: str) -> AuditReport | None:
        return self.s.get(AuditReport, report_id)

    def snapshots(
        self, keys: tuple[str, ...], *, by_task: bool
    ) -> list[tuple[str, str, str, str, dict[str, Any]]]:
        """Select both snapshots and their owning tasks in a single read statement."""
        key = AuditReport.task_id if by_task else AuditReport.id
        rows = self.s.execute(
            select(
                AuditReport.id,
                AuditReport.task_id,
                AuditTask.project_id,
                AuditTask.status,
                AuditReport.content_json,
            )
            .join(AuditTask, AuditReport.task_id == AuditTask.id)
            .where(key.in_(keys))
            .limit(len(keys) + 1)
        )
        return [(row[0], row[1], row[2], row[3], row[4]) for row in rows]

    def get_by_task(self, task_id: str) -> AuditReport | None:
        return self.s.scalar(
            select(AuditReport)
            .where(AuditReport.task_id == task_id)
            .order_by(AuditReport.created_at.desc(), AuditReport.id.desc())
            .limit(1)
        )

    def list(self, *, offset: int = 0, limit: int = 50) -> tuple[List[AuditReport], int]:
        total = int(self.s.scalar(select(func.count()).select_from(AuditReport)) or 0)
        rows = list(
            self.s.scalars(
                select(AuditReport)
                .order_by(AuditReport.created_at.desc(), AuditReport.id.desc())
                .offset(offset)
                .limit(limit)
            )
        )
        return rows, total


class EventRepository:
    def __init__(self, session: Session) -> None:
        self.s = session

    def add(self, event: EventLog) -> EventLog:
        self.s.add(event)
        self.s.flush()
        return event

    def list(
        self,
        *,
        task_id: str | None = None,
        after_id: int | None = None,
        type_prefix: str | None = None,
        limit: int = 200,
    ) -> List[EventLog]:
        stmt = select(EventLog)
        if task_id:
            stmt = stmt.where(EventLog.task_id == task_id)
        if after_id:
            stmt = stmt.where(EventLog.id > after_id)
        if type_prefix:
            stmt = stmt.where(EventLog.type.like(f"{type_prefix}%"))
        return list(self.s.scalars(stmt.order_by(EventLog.id).limit(limit)))


class ConfigRepository:
    def __init__(self, session: Session) -> None:
        self.s = session

    def get(self, key: str) -> dict[str, Any] | None:
        row = self.s.get(SystemConfig, key)
        return row.value_json if row else None

    def set(self, key: str, value: dict[str, Any]) -> SystemConfig:
        row = self.s.get(SystemConfig, key)
        if row is None:
            row = SystemConfig(key=key, value_json=value)
            self.s.add(row)
        else:
            row.value_json = value
            row.updated_at = _now()
        self.s.flush()
        return row

    def all(self) -> dict[str, dict[str, Any]]:
        return {row.key: row.value_json for row in self.s.scalars(select(SystemConfig))}


class ProviderRepository:
    def __init__(self, session: Session) -> None:
        self.s = session

    def upsert(self, provider: ModelProvider) -> ModelProvider:
        existing = self.s.get(ModelProvider, provider.id)
        if existing is not None:
            existing.name = provider.name
            existing.type = provider.type
            existing.base_url = provider.base_url
            existing.model = provider.model
            existing.enabled = provider.enabled
            existing.config_json = provider.config_json
            existing.updated_at = _now()
            self.s.flush()
            return existing
        self.s.add(provider)
        self.s.flush()
        return provider

    def get(self, provider_id: str) -> ModelProvider | None:
        return self.s.get(ModelProvider, provider_id)

    def list(self) -> List[ModelProvider]:
        return list(self.s.scalars(select(ModelProvider).order_by(ModelProvider.id)))

    def delete(self, provider_id: str) -> bool:
        row = self.s.get(ModelProvider, provider_id)
        if row is None:
            return False
        self.s.delete(row)
        self.s.flush()
        return True
