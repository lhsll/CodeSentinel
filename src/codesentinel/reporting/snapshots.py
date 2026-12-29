"""Read-only projections over saved reports. Never inspect today's checkout or live findings."""

from __future__ import annotations

from collections import Counter
from typing import Annotated, Literal, Self

from pydantic import (
    AliasPath,
    BaseModel,
    Field,
    StrictBool,
    StrictStr,
    ValidationError,
    model_validator,
)

from codesentinel.core.enums import FindingCategory, FindingStatus, Severity
from codesentinel.core.errors import ConflictError

Key = tuple[str, str, str, int, int | None]
Name = Annotated[StrictStr, Field(min_length=1)]
Count = Annotated[int, Field(strict=True, ge=0)]
ChangeKind = Literal["added", "changed", "removed", "unchanged"]


class SnapshotHit(BaseModel):
    """Only these fields can reach a comparison. This is still a private view."""

    id: Name
    rule_id: Name
    category: FindingCategory
    path: Name = Field(validation_alias=AliasPath("location", "path"))
    line: int = Field(validation_alias=AliasPath("location", "line"), strict=True, ge=1)
    column: Count | None = Field(validation_alias=AliasPath("location", "column"))
    severity: Severity
    status: FindingStatus
    verified: StrictBool
    title: StrictStr

    @property
    def site(self) -> Key:
        return (self.rule_id, self.category.value, self.path, self.line, self.column)

    @property
    def state(self) -> tuple[Severity, FindingStatus, bool]:
        return self.severity, self.status, self.verified


class Analyzer(BaseModel):
    name: Name
    ran: StrictBool


class Snapshot(BaseModel):
    report_id: Name
    task_id: Name
    embedded_task: Name = Field(validation_alias=AliasPath("task", "id"))
    status: Name = Field(validation_alias=AliasPath("task", "status"))
    project: Name = Field(validation_alias=AliasPath("project", "id"))
    version: Name = Field(validation_alias=AliasPath("tool", "version"))
    total: Count = Field(validation_alias=AliasPath("summary", "total_findings"))
    degraded: StrictBool = Field(validation_alias=AliasPath("summary", "degraded"))
    findings: list[SnapshotHit]
    analyzers: list[Analyzer]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.task_id != self.embedded_task or self.total != len(self.findings):
            raise ValueError("Inconsistent report")
        if len({f.id for f in self.findings}) != self.total:
            raise ValueError("Repeated finding ID")
        return self

    @classmethod
    def read(
        cls, report_id: str, task_id: str, project_id: str, status: str, content: object
    ) -> Self:
        try:
            obj = cls.model_validate(content)
        except ValidationError:
            raise ConflictError(
                "Incomplete or inconsistent report snapshot; run a new audit"
            ) from None
        if (obj.report_id, obj.task_id, obj.project) != (report_id, task_id, project_id):
            raise ConflictError("Report identity does not match its stored task")
        if obj.status != "completed" or status != "completed":
            raise ConflictError("Only completed report snapshots can be used")
        return obj

    def by_site(self) -> dict[Key, SnapshotHit]:
        indexed = {f.site: f for f in self.findings}
        if len(indexed) != self.total:
            raise ConflictError("Ambiguous locations in report; cannot compare reliably")
        return indexed

    def counts_only(self) -> dict[str, int | dict[str, int]]:
        """Construct a *new* object: neither arbitrary strings nor keys come from a report."""
        severity = Counter(f.severity for f in self.findings)
        status = Counter(f.status for f in self.findings)
        return {
            "total_findings": len(self.findings),
            "by_severity": {s.value: severity[s] for s in Severity},
            "by_status": {st.value: status[st] for st in FindingStatus},
            "evidence_matched": sum(f.verified for f in self.findings),
            "degraded_reports": int(self.degraded),
            "analyzers_run": sum(a.ran for a in self.analyzers),
            "analyzers_skipped": sum(not a.ran for a in self.analyzers),
        }


class Change(BaseModel):
    kind: ChangeKind
    before: SnapshotHit | None
    after: SnapshotHit | None

    def order(self) -> tuple[int, int, str, int, int, str, str]:
        item = self.after or self.before
        if item is None:
            raise ValueError("A comparison entry must have at least one side")
        return (
            ("added", "changed", "removed", "unchanged").index(self.kind),
            item.severity.rank,
            item.path,
            item.line,
            item.column if item.column is not None else -1,
            item.rule_id,
            item.category.value,
        )


def compare_snapshots(base: Snapshot, target: Snapshot) -> tuple[list[Change], list[str]]:
    """Report appearances, not branch ancestry, bug lifetimes or fixes."""
    if base.project != target.project:
        raise ConflictError("Both reports must belong to the same project")
    if base.task_id == target.task_id or base.report_id == target.report_id:
        raise ConflictError("Select reports from two different audit tasks")
    warnings = [
        "Exact locations only. Moving a finding can produce an addition and a removal. "
        "Removal is not proof of a fix."
    ]
    if base.degraded or target.degraded:
        warnings.append("One or both reports are degraded; observations may be incomplete.")
    if base.version != target.version:
        warnings.append("Tool versions differ; rule changes can affect these results.")
    if {a.name for a in base.analyzers if a.ran} != {a.name for a in target.analyzers if a.ran}:
        warnings.append("Different analyzers ran in the two audits.")
    if (
        not base.analyzers
        or not target.analyzers
        or any(not a.ran for s in (base, target) for a in s.analyzers)
    ):
        warnings.append("Some analyzers were skipped or the analyzer inventory is empty.")
    left, right = base.by_site(), target.by_site()
    changes = []
    for site in left.keys() | right.keys():
        before, after = left.get(site), right.get(site)
        kind: ChangeKind
        if before is None:
            kind = "added"
        elif after is None:
            kind = "removed"
        elif before.state != after.state:
            kind = "changed"
        else:
            kind = "unchanged"
        changes.append(Change(kind=kind, before=before, after=after))
    changes.sort(key=Change.order)
    return changes, warnings
