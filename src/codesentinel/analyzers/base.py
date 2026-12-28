"""Analyzer adapter interface: every external tool or built-in pack plugs in here."""

from __future__ import annotations

import shutil
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from codesentinel.core.config import AuditSettings
from codesentinel.core.enums import Language
from codesentinel.core.models import ArchitectureMap, FindingDraft, ProjectProfile
from codesentinel.scanner.walker import FileInventory


@dataclass
class ScanContext:
    root: Path
    inventory: FileInventory
    profile: ProjectProfile
    audit_settings: AuditSettings
    architecture: ArchitectureMap | None = None
    _ast_cache: dict[str, object] = field(default_factory=dict, repr=False)

    @property
    def disabled_rules(self) -> set[str]:
        return set(self.audit_settings.disabled_rules)


@dataclass
class AnalyzerStats:
    name: str
    tool: str
    ran: bool = False
    skipped_reason: str | None = None
    findings: int = 0
    duration_ms: int = 0
    error: str | None = None
    notes: list[str] = field(default_factory=list)


class AnalyzerAdapter(ABC):
    """Base class for all analyzers. Adapters must never mutate the project."""

    name: str = "unnamed"
    tool: str = "builtin"
    languages: frozenset[Language] | None = None  # None = all languages
    requires_binary: str | None = None
    optional: bool = True

    def is_available(self) -> bool:
        if self.requires_binary:
            return shutil.which(self.requires_binary) is not None
        return True

    def unavailable_reason(self) -> str | None:
        if self.requires_binary and not self.is_available():
            return f"required binary not found: {self.requires_binary}"
        return None

    def applies_to(self, ctx: ScanContext) -> bool:
        if self.languages is None:
            return True
        return any(sf.language in self.languages for sf in ctx.inventory.files)

    @abstractmethod
    def analyze(self, ctx: ScanContext) -> list[FindingDraft]:
        """Run the analyzer and return candidate findings."""

    def timed_analyze(self, ctx: ScanContext) -> tuple[list[FindingDraft], AnalyzerStats]:
        stats = AnalyzerStats(name=self.name, tool=self.tool)
        reason = self.unavailable_reason()
        if reason:
            stats.skipped_reason = reason
            return [], stats
        if not self.applies_to(ctx):
            stats.skipped_reason = "no matching source files"
            return [], stats
        started = time.perf_counter()
        try:
            findings = self.analyze(ctx)
            stats.ran = True
            stats.findings = len(findings)
        except Exception as exc:  # adapters are isolated: a crash never kills the audit
            # Tool exceptions can contain arbitrary source, argv or environment context.
            stats.error = f"{type(exc).__name__}: analyzer did not complete"
            findings = []
        stats.duration_ms = int((time.perf_counter() - started) * 1000)
        return findings, stats
