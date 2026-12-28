"""Finding queries and status transitions (with full history)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, List

from codesentinel.core.enums import FINDING_TRANSITIONS, EventType, FindingStatus
from codesentinel.core.errors import NotFoundError, ValidationError
from codesentinel.services.pagination import paginate
from codesentinel.services.serializers import (
    finding_to_dict,
    patch_to_dict,
    repair_to_dict,
    test_to_dict,
)
from codesentinel.storage.repositories import FindingRepository, RepairRepository

if TYPE_CHECKING:
    from codesentinel.services.container import AppContainer


class FindingService:
    def __init__(self, container: AppContainer) -> None:
        self.container = container

    def get(self, finding_id: str) -> dict[str, Any]:
        with self.container.db.session() as s:
            frepo = FindingRepository(s)
            row = frepo.get(finding_id)
            if row is None:
                raise NotFoundError(f"finding not found: {finding_id}")
            rrepo = RepairRepository(s)
            repairs = []
            for attempt in rrepo.list_attempts(finding_id=finding_id):
                repairs.append(
                    repair_to_dict(
                        attempt,
                        patches=rrepo.patches_for_attempt(attempt.id),
                        tests=rrepo.tests_for_attempt(attempt.id),
                    )
                )
            data = finding_to_dict(
                row,
                history=frepo.history(finding_id),
                repairs=rrepo.list_attempts(finding_id=finding_id),
            )
            data["repairs"] = repairs
            return data

    def list(
        self,
        *,
        task_id: str | None = None,
        project_id: str | None = None,
        category: str | None = None,
        severity: str | None = None,
        status: str | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        page = max(1, page)
        page_size = max(1, min(page_size, 200))
        with self.container.db.session() as s:
            repo = FindingRepository(s)
            rows, total = repo.list(
                task_id=task_id,
                project_id=project_id,
                category=category,
                severity=severity,
                status=status,
                search=search,
                offset=(page - 1) * page_size,
                limit=page_size,
            )
            rrepo = RepairRepository(s)
            items = [finding_to_dict(r, repairs=rrepo.list_attempts(finding_id=r.id)) for r in rows]
        return paginate(items, total, page, page_size)

    def update_status(
        self, finding_id: str, new_status: str, *, reason: str = "", actor: str = "user"
    ) -> dict[str, Any]:
        try:
            target = FindingStatus(new_status)
        except ValueError as exc:
            raise ValidationError(f"unknown finding status: {new_status}") from exc
        with self.container.db.session() as s:
            repo = FindingRepository(s)
            row = repo.get(finding_id)
            if row is None:
                raise NotFoundError(f"finding not found: {finding_id}")
            current = FindingStatus(row.status)
            if target is not current and target not in FINDING_TRANSITIONS[current]:
                allowed = sorted(s.value for s in FINDING_TRANSITIONS[current])
                raise ValidationError(
                    f"cannot transition finding from {current.value} to {target.value}",
                    details={"allowed": allowed},
                )
            if target in (FindingStatus.FIXED, FindingStatus.VERIFIED, FindingStatus.FIX_PLANNED):
                raise ValidationError("repair states require recorded evidence")
            previous = row.status
            repo.set_status(row, target, reason or f"status changed by {actor}", actor)
            response = finding_to_dict(row, history=repo.history(finding_id))
        self.container.events.publish(
            EventType.FINDING_STATUS,
            row.task_id,
            {
                "finding_id": row.id,
                "from": previous,
                "to": target.value,
                "reason": reason,
                "actor": actor,
            },
        )
        return response

    def suppress(self, finding_id: str, reason: str = "suppressed by user") -> dict[str, Any]:
        return self.update_status(
            finding_id, FindingStatus.SUPPRESSED.value, reason=reason, actor="user"
        )

    def repair_details(self, finding_id: str) -> List[dict[str, Any]]:
        with self.container.db.session() as s:
            rrepo = RepairRepository(s)
            return [
                repair_to_dict(
                    a, patches=rrepo.patches_for_attempt(a.id), tests=rrepo.tests_for_attempt(a.id)
                )
                for a in rrepo.list_attempts(finding_id=finding_id)
            ]


__all__ = ["FindingService", "patch_to_dict", "test_to_dict"]
