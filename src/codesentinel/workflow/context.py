"""Runtime context for a workflow execution (rebuilt from the database on resume)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from codesentinel.agents.schemas import PlanOutput
from codesentinel.bughunter.pipeline import ProcessedFinding
from codesentinel.core.config import Settings
from codesentinel.core.enums import FindingCategory, Severity, ValidationMethod
from codesentinel.core.models import (
    ArchitectureMap,
    CodeLocation,
    Evidence,
    FindingDraft,
    ProjectProfile,
)
from codesentinel.discovery import ProjectDetector, build_architecture_map
from codesentinel.repair.worktree import Worktree
from codesentinel.scanner.walker import FileInventory
from codesentinel.storage.db import Database

if TYPE_CHECKING:
    from codesentinel.services.container import AppContainer


@dataclass
class WorkflowContext:
    container: AppContainer
    task_id: str
    execution_id: str
    project_id: str
    root: Path
    settings: Settings
    db: Database
    task_mode: str = "audit"
    profile: ProjectProfile | None = None
    inventory: FileInventory | None = None
    architecture: ArchitectureMap | None = None
    plan: PlanOutput | None = None
    processed: list[ProcessedFinding] = field(default_factory=list)
    raw_drafts: list[FindingDraft] | None = None
    ai_drafts: list[FindingDraft] = field(default_factory=list)
    architecture_drafts: list[FindingDraft] = field(default_factory=list)
    worktrees: dict[str, Worktree] = field(default_factory=dict)
    repair_round: int = 1
    needs_repair_round: bool = False
    degraded: bool = False
    notes: list[str] = field(default_factory=list)
    report_id: str | None = None
    pending_report: dict[str, Any] | None = None
    max_repair_rounds: int = 3
    checkpoints: dict[str, Any] = field(default_factory=dict)
    stage_states: dict[str, Any] = field(default_factory=dict)

    # ---- helpers ---------------------------------------------------------
    def emit(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        self.container.events.publish(event_type, self.task_id, payload or {})

    def ensure_inventory(self) -> FileInventory:
        if self.inventory is None:
            detector = ProjectDetector(
                max_files=self.settings.audit.max_files,
                max_file_bytes=self.settings.audit.max_file_bytes,
                extra_ignores=self.settings.audit.ignore_patterns,
            )
            self.inventory = detector.inventory(self.root)
        return self.inventory

    def ensure_profile(self) -> ProjectProfile:
        if self.profile is None:
            detector = ProjectDetector(
                max_files=self.settings.audit.max_files,
                max_file_bytes=self.settings.audit.max_file_bytes,
                extra_ignores=self.settings.audit.ignore_patterns,
            )
            self.profile = detector.detect(self.root)
        return self.profile

    def ensure_architecture(self) -> ArchitectureMap:
        if self.architecture is None:
            profile = self.ensure_profile()
            self.architecture = build_architecture_map(
                self.ensure_inventory(), profile.entry_points
            )
        return self.architecture


def draft_from_finding_row(row: Any) -> FindingDraft:
    """Reconstruct a FindingDraft from a persisted Finding ORM row."""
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
        validation_method=ValidationMethod(row.validation_method),
        evidence=[Evidence.model_validate(e) for e in (row.evidence_json or [])],
        model_proposed=bool(row.model_proposed),
    )
