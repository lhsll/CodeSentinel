"""Project registration and discovery service."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from codesentinel.core.enums import EventType
from codesentinel.core.errors import NotFoundError, ValidationError
from codesentinel.core.ids import new_id
from codesentinel.discovery import ProjectDetector, build_architecture_map
from codesentinel.services.pagination import paginate
from codesentinel.services.serializers import project_to_dict
from codesentinel.storage.models import Project
from codesentinel.storage.repositories import ProjectRepository, TaskRepository

if TYPE_CHECKING:
    from codesentinel.services.container import AppContainer


class ProjectService:
    def __init__(self, container: AppContainer) -> None:
        self.container = container

    def register(self, path: str | Path, *, name: str | None = None) -> dict[str, Any]:
        root = Path(path).expanduser().resolve()
        if not root.is_dir():
            raise ValidationError(f"project path is not a directory: {root}")
        settings = self.container.settings
        detector = ProjectDetector(
            max_files=settings.audit.max_files,
            max_file_bytes=settings.audit.max_file_bytes,
            extra_ignores=settings.audit.ignore_patterns,
        )
        profile = detector.detect(root)
        if name:
            profile.name = name
        with self.container.db.session() as s:
            repo = ProjectRepository(s)
            existing = repo.get_by_path(str(root))
            if existing is not None:
                existing.profile_json = profile.model_dump(mode="json")
                if name:
                    existing.name = name
                project = existing
            else:
                project = Project(
                    id=new_id("project"),
                    name=profile.name,
                    root_path=str(root),
                    profile_json=profile.model_dump(mode="json"),
                )
                repo.add(project)
            _, audit_count = TaskRepository(s).list(project_id=project.id, limit=1)
            data = project_to_dict(project, audit_count=audit_count)
        self.container.events.publish(
            EventType.PROJECT_REGISTERED,
            None,
            {
                "project_id": data["id"],
                "name": data["name"],
                "root_path": data["root_path"],
                "primary_language": data["primary_language"],
            },
        )
        return data

    def get_model(self, project_id: str) -> Project:
        with self.container.db.session() as s:
            project = ProjectRepository(s).get(project_id)
            if project is None:
                raise NotFoundError(f"project not found: {project_id}")
            return project

    def get(self, project_id: str) -> dict[str, Any]:
        with self.container.db.session() as s:
            repo = ProjectRepository(s)
            project = repo.get(project_id)
            if project is None:
                raise NotFoundError(f"project not found: {project_id}")
            _, audit_count = TaskRepository(s).list(project_id=project_id, limit=1)
            return project_to_dict(project, audit_count=audit_count)

    def list(
        self, *, page: int = 1, page_size: int = 50, search: str | None = None
    ) -> dict[str, Any]:
        page = max(1, page)
        page_size = max(1, min(page_size, 200))
        with self.container.db.session() as s:
            repo = ProjectRepository(s)
            rows, total = repo.list(offset=(page - 1) * page_size, limit=page_size, search=search)
            trepo = TaskRepository(s)
            items = []
            for row in rows:
                _, count = trepo.list(project_id=row.id, limit=1)
                items.append(project_to_dict(row, audit_count=count))
        return paginate(items, total, page, page_size)

    def scan(self, path: str | Path, *, include_architecture: bool = True) -> dict[str, Any]:
        """Read-only project discovery used by ``codesentinel scan``."""
        root = Path(path).expanduser().resolve()
        if not root.is_dir():
            raise ValidationError(f"path is not a directory: {root}")
        settings = self.container.settings
        detector = ProjectDetector(
            max_files=settings.audit.max_files,
            max_file_bytes=settings.audit.max_file_bytes,
            extra_ignores=settings.audit.ignore_patterns,
        )
        profile = detector.detect(root)
        data: dict[str, Any] = {
            "name": profile.name,
            "root": profile.root,
            "primary_language": profile.primary_language.value,
            "languages": [s.model_dump(mode="json") for s in profile.languages],
            "ecosystems": profile.ecosystems,
            "manifests": [m.path for m in profile.manifests],
            "dependencies": {
                m.path: len(m.dependencies) + len(m.dev_dependencies) for m in profile.manifests
            },
            "test_frameworks": profile.test_frameworks,
            "test_command": profile.test_command,
            "has_tests": profile.has_tests,
            "entry_points": profile.entry_points,
            "build_scripts": profile.build_scripts,
            "git": profile.git.model_dump(mode="json"),
            "total_files": profile.total_files,
            "source_files": profile.source_files,
            "total_lines": profile.total_lines,
            "warnings": profile.warnings,
        }
        if include_architecture:
            inventory = detector.inventory(root)
            arch = build_architecture_map(inventory, profile.entry_points)
            from codesentinel.discovery.calls import index_calls

            data["architecture"] = {
                "call_index": index_calls(inventory).model_dump(mode="json"),
                "modules": arch.total_modules,
                "edges": arch.total_edges,
                "cycles": [c.modules[:20] for c in arch.cycles[:20]],
                "layers": {k: len(v) for k, v in arch.layers.items()},
                "external_packages": dict(list(arch.external_packages.items())[:20]),
                "top_hubs": [
                    {
                        "id": n.id,
                        "path": n.path,
                        "fan_in": n.fan_in,
                        "fan_out": n.fan_out,
                        "loc": n.loc,
                    }
                    for n in sorted(arch.nodes, key=lambda n: (-n.fan_in, n.id))[:10]
                ],
            }
        return data
