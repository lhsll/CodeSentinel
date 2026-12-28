"""Domain models shared between analyzers, agents, workflow, services and storage."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from codesentinel.core.enums import (
    FindingCategory,
    Language,
    Severity,
    ValidationMethod,
)


def utcnow() -> datetime:
    return datetime.now(UTC)


class CodeLocation(BaseModel):
    path: str  # POSIX path relative to project root
    line: int = Field(default=1, ge=1)
    column: int | None = Field(default=None, ge=0)
    end_line: int | None = Field(default=None, ge=1)
    end_column: int | None = Field(default=None, ge=0)


class Evidence(BaseModel):
    kind: Literal[
        "code", "ast", "tool_output", "config", "dependency", "graph", "test", "model", "diff"
    ]
    description: str
    snippet: str | None = None
    location: CodeLocation | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class FindingDraft(BaseModel):
    """A candidate finding produced by an analyzer or an agent."""

    rule_id: str
    title: str
    category: FindingCategory
    severity: Severity
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    location: CodeLocation
    message: str
    snippet: str | None = None
    root_cause: str | None = None
    trigger_condition: str | None = None
    impact: str | None = None
    remediation: str | None = None
    cwe: str | None = None
    tags: list[str] = Field(default_factory=list)
    source: str = "unknown"
    validation_method: ValidationMethod = ValidationMethod.STATIC_AST
    evidence: list[Evidence] = Field(default_factory=list)
    model_proposed: bool = False

    def fingerprint(self) -> str:
        """Stable identity used for deduplication across analyzers and agents."""
        # Same-line hits at different columns and neighboring lines are distinct.
        # Include the entire rule id: a colon can delimit a rule's own subtype.
        site = self.location
        key = (site.path, self.rule_id, site.line, site.column, self.category.value)
        return hashlib.sha256(repr(key).encode()).hexdigest()[:16]


class LanguageStat(BaseModel):
    language: Language
    files: int = 0
    lines: int = 0
    bytes: int = 0


class ManifestInfo(BaseModel):
    path: str
    ecosystem: str
    name: str | None = None
    version: str | None = None
    dependencies: list[str] = Field(default_factory=list)
    dev_dependencies: list[str] = Field(default_factory=list)
    scripts: dict[str, str] = Field(default_factory=dict)
    test_command: list[str] | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class GitInfo(BaseModel):
    is_repo: bool = False
    branch: str | None = None
    head_sha: str | None = None
    dirty: bool = False
    modified_files: list[str] = Field(default_factory=list)
    untracked_files: list[str] = Field(default_factory=list)


class ProjectProfile(BaseModel):
    name: str
    root: str
    languages: list[LanguageStat] = Field(default_factory=list)
    primary_language: Language = Language.OTHER
    ecosystems: list[str] = Field(default_factory=list)
    manifests: list[ManifestInfo] = Field(default_factory=list)
    test_frameworks: list[str] = Field(default_factory=list)
    test_command: list[str] | None = None
    entry_points: list[str] = Field(default_factory=list)
    git: GitInfo = Field(default_factory=GitInfo)
    total_files: int = 0
    source_files: int = 0
    total_lines: int = 0
    has_tests: bool = False
    build_scripts: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    discovered_at: datetime = Field(default_factory=utcnow)

    def summary(self) -> str:
        langs = ", ".join(f"{s.language.value}({s.files})" for s in self.languages[:5])
        return f"{self.name}: {self.source_files} source files [{langs or 'none'}], {self.total_lines} LOC"


class ModuleNode(BaseModel):
    id: str  # module path (e.g. pkg.sub.module)
    path: str
    language: Language
    imports: list[str] = Field(default_factory=list)
    loc: int = 0
    fan_in: int = 0
    fan_out: int = 0


class DependencyEdge(BaseModel):
    source: str
    target: str
    kind: Literal["local", "external"]
    line: int | None = None


class CycleInfo(BaseModel):
    modules: list[str]


class ArchitectureMap(BaseModel):
    nodes: list[ModuleNode] = Field(default_factory=list)
    edges: list[DependencyEdge] = Field(default_factory=list)
    cycles: list[CycleInfo] = Field(default_factory=list)
    external_packages: dict[str, int] = Field(default_factory=dict)
    entry_points: list[str] = Field(default_factory=list)
    layers: dict[str, list[str]] = Field(default_factory=dict)
    total_modules: int = 0
    total_edges: int = 0
