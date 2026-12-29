"""Report retrieval and export service."""

from __future__ import annotations

import json
from collections import Counter
from typing import TYPE_CHECKING, Any

from codesentinel.core.enums import Severity
from codesentinel.core.errors import ConflictError, NotFoundError, ValidationError
from codesentinel.reporting.snapshots import Snapshot, compare_snapshots
from codesentinel.services.pagination import paginate
from codesentinel.services.serializers import report_to_dict
from codesentinel.storage.repositories import ReportRepository, TaskRepository

if TYPE_CHECKING:
    from codesentinel.services.container import AppContainer


class ReportService:
    def __init__(self, container: AppContainer) -> None:
        self.container = container

    def get(self, report_id: str, *, include_markdown: bool = True) -> dict[str, Any]:
        with self.container.db.session() as s:
            row = ReportRepository(s).get(report_id)
            if row is None:
                raise NotFoundError(f"report not found: {report_id}")
            return report_to_dict(row, include_markdown=include_markdown)

    def get_by_task(self, task_id: str, *, include_markdown: bool = True) -> dict[str, Any]:
        with self.container.db.session() as s:
            if TaskRepository(s).get(task_id) is None:
                raise NotFoundError(f"audit task not found: {task_id}")
            row = ReportRepository(s).get_by_task(task_id)
            if row is None:
                raise NotFoundError(f"no report generated yet for task: {task_id}")
            return report_to_dict(row, include_markdown=include_markdown)

    def list(self, *, page: int = 1, page_size: int = 20) -> dict[str, Any]:
        page = max(1, page)
        page_size = max(1, min(page_size, 100))
        with self.container.db.session() as s:
            rows, total = ReportRepository(s).list(offset=(page - 1) * page_size, limit=page_size)
            items = []
            for row in rows:
                data = report_to_dict(row)
                content = data.pop("content", {})
                data["summary"] = content.get("summary", {})
                data["project_name"] = (content.get("project") or {}).get("name")
                items.append(data)
        return paginate(items, total, page, page_size)

    def export(self, report_id: str, fmt: str = "markdown") -> tuple[str, str, str]:
        """Return (content, media_type, filename)."""
        if fmt == "summary":
            return self.summary_export(report_id), "application/json", "codesentinel-summary.json"
        with self.container.db.session() as s:
            row = ReportRepository(s).get(report_id)
            if row is None:
                raise NotFoundError(f"report not found: {report_id}")
            if fmt in ("md", "markdown"):
                return row.markdown or "", "text/markdown; charset=utf-8", f"{row.task_id}.md"
            if fmt == "json":
                return (
                    json.dumps(row.content_json or {}, indent=2, ensure_ascii=False, default=str),
                    "application/json",
                    f"{row.task_id}.json",
                )
            raise NotFoundError(f"unsupported export format: {fmt}")

    def _read(self, *keys: str, by_task: bool) -> tuple[Snapshot, ...]:
        if len(set(keys)) != len(keys):
            raise ConflictError("Choose two different audit tasks")
        if any(not key or len(key) > 64 for key in keys):
            raise ValidationError("Expected a saved report or task identifier")
        with self.container.db.session() as s:
            rows = ReportRepository(s).snapshots(keys, by_task=by_task)
        index = {row[1 if by_task else 0]: row for row in rows}
        if len(index) != len(rows):
            raise ConflictError("Multiple saved reports for one task; select exact report IDs")
        if set(index) != set(keys):
            raise NotFoundError("Saved report not found; wait for the audit to complete")
        return tuple(Snapshot.read(*index[key]) for key in keys)

    def summary_export(self, key: str, *, by_task: bool = False) -> str:
        (snapshot,) = self._read(key, by_task=by_task)
        return json.dumps(snapshot.counts_only(), indent=2)

    def compare(
        self,
        target: str,
        baseline: str,
        *,
        by_task: bool = False,
        kind: str = "all",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """One snapshot pair, one order and one set of counts for CLI, HTTP and UI."""
        kinds = ("added", "changed", "removed", "unchanged")
        if kind not in ("all", *kinds):
            raise ValidationError("Use all, added, changed, removed or unchanged")
        if page < 1 or not 1 <= page_size <= 100:
            raise ValidationError("Page starts at 1; page size must be 1 to 100")
        base, current = self._read(baseline, target, by_task=by_task)
        changes, warnings = compare_snapshots(base, current)
        counts: Counter[str] = Counter(change.kind for change in changes)
        added = Counter(
            change.after.severity
            for change in changes
            if change.kind == "added" and change.after is not None
        )
        matching = changes if kind == "all" else [c for c in changes if c.kind == kind]
        offset = (page - 1) * page_size
        items = [c.model_dump(mode="json") for c in matching[offset : offset + page_size]]
        return {
            "report_id": current.report_id,
            "baseline_id": base.report_id,
            "counts": {k: counts[k] for k in kinds},
            "added_by_severity": {sev.value: added[sev] for sev in Severity},
            "warnings": warnings,
            **paginate(items, len(matching), page, page_size),
        }

    @staticmethod
    def exceeds_threshold(comparison: dict[str, Any], threshold: Severity) -> bool:
        """Check all added observations including candidates, never just one filtered page."""
        return any(
            comparison["added_by_severity"][s.value] > 0
            for s in Severity
            if s.rank <= threshold.rank
        )

    def ensure_for_task(self, task_id: str) -> dict[str, Any]:
        """Build the report on demand if the task has results but no report yet."""
        try:
            return self.get_by_task(task_id)
        except NotFoundError:
            with self.container.db.session() as s:
                task = TaskRepository(s).get(task_id)
                if task is None:
                    raise NotFoundError(f"audit task not found: {task_id}") from None
                if task.status not in ("completed", "failed", "paused"):
                    raise NotFoundError(
                        f"task {task_id} has not produced a report yet (status: {task.status})"
                    ) from None
            report_id, _, _ = self.container.report_builder.build_and_save(task_id)
            return self.get(report_id)
