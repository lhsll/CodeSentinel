"""Static analysis engine: runs all registered analyzer adapters over a scan context."""

from __future__ import annotations

from dataclasses import dataclass, field

from codesentinel.analyzers.base import AnalyzerAdapter, AnalyzerStats, ScanContext
from codesentinel.core.errors import ConfigError
from codesentinel.core.logging import get_logger
from codesentinel.core.models import FindingDraft

log = get_logger(__name__)


def load_rule_packs() -> dict[str, list]:
    """Import the built-in rule packs lazily (keeps module import order simple)."""
    from codesentinel.bughunter import rules as bug_rules
    from codesentinel.performance import rules as perf_rules
    from codesentinel.quality import rules as quality_rules

    from codesentinel.bughunter import literals

    return {
        "bughunter": [*bug_rules.pack(), *literals.pack()],
        "performance": perf_rules.pack(),
        "quality": quality_rules.pack(),
    }


def default_adapters() -> list[AnalyzerAdapter]:
    from codesentinel.analyzers.mypy_adapter import MypyAdapter
    from codesentinel.analyzers.ruff_adapter import RuffAdapter
    from codesentinel.analyzers.rule_engine import RulePackAdapter

    return [
        RulePackAdapter(load_rule_packs()),
        RuffAdapter(),
        MypyAdapter(),
    ]


@dataclass
class AnalysisResult:
    findings: list[FindingDraft] = field(default_factory=list)
    stats: list[AnalyzerStats] = field(default_factory=list)

    def summary(self) -> dict[str, object]:
        return {
            "findings": len(self.findings),
            "analyzers": [
                {
                    "name": s.name,
                    "tool": s.tool,
                    "ran": s.ran,
                    "findings": s.findings,
                    "duration_ms": s.duration_ms,
                    "skipped_reason": s.skipped_reason,
                    "error": s.error,
                }
                for s in self.stats
            ],
        }


class StaticAnalysisEngine:
    def __init__(self, adapters: list[AnalyzerAdapter] | None = None) -> None:
        self.adapters: list[AnalyzerAdapter] = (
            adapters if adapters is not None else default_adapters()
        )
        self._by_name = {a.name: a for a in self.adapters}

    def register(self, adapter: AnalyzerAdapter) -> None:
        if adapter.name in self._by_name:
            raise ConfigError(f"analyzer already registered: {adapter.name}")
        self.adapters.append(adapter)
        self._by_name[adapter.name] = adapter

    def adapter_names(self) -> list[str]:
        return [a.name for a in self.adapters]

    def run(self, ctx: ScanContext) -> AnalysisResult:
        result = AnalysisResult()
        enabled = set(ctx.audit_settings.enabled_analyzers)
        if enabled:
            unknown = enabled - set(self._by_name)
            if unknown:
                raise ConfigError(f"unknown analyzers requested: {sorted(unknown)}")
        for adapter in self.adapters:
            if enabled and adapter.name not in enabled:
                result.stats.append(
                    AnalyzerStats(
                        name=adapter.name, tool=adapter.tool, skipped_reason="not enabled in config"
                    )
                )
                continue
            findings, stats = adapter.timed_analyze(ctx)
            if stats.error:
                log.warning("analyzer %s failed: %s", adapter.name, stats.error)
            result.findings.extend(findings)
            result.stats.append(stats)
        return result
