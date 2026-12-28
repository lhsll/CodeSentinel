"""Report retrieval and export service."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from codesentinel.core.errors import NotFoundError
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
        with self.container.db.session() as s:
            row = ReportRepository(s).get(report_id)
            if row is None:
                raise NotFoundError(f"report not found: {report_id}")
            if fmt in ("md", "markdown"):
                return row.markdown or "", "text/markdown; charset=utf-8", f"{row.task_id}.md"
            if fmt == "json":
                import json

                return (
                    json.dumps(row.content_json or {}, indent=2, ensure_ascii=False, default=str),
                    "application/json",
                    f"{row.task_id}.json",
                )
            raise NotFoundError(f"unsupported export format: {fmt}")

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
