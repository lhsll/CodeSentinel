"""Orchestrator Agent: planning, target selection, finding merge/conflict resolution, repair policy."""

from __future__ import annotations

from collections import defaultdict

from codesentinel.agents.base import AgentContext, AgentResult, AgentSpec, BaseAgent
from codesentinel.agents.schemas import PlanInput, PlanOutput
from codesentinel.core.enums import (
    STAGE_ORDER,
    AgentStatus,
    FindingCategory,
    Language,
    Severity,
    Stage,
)
from codesentinel.core.models import ArchitectureMap, FindingDraft
from codesentinel.discovery.languages import is_code_language
from codesentinel.discovery.structure import is_test_path
from codesentinel.scanner.walker import FileInventory

_SEVERITY_WEIGHT = {
    Severity.P0: 10.0,
    Severity.P1: 7.0,
    Severity.P2: 4.0,
    Severity.P3: 2.0,
    Severity.P4: 1.0,
}


class OrchestratorAgent(BaseAgent):
    spec = AgentSpec(
        name="orchestrator",
        role="Orchestrator Agent",
        description="Plans stages, selects AI targets, merges agent results and decides repair policy.",
        input_schema=PlanInput,
        output_schema=PlanOutput,
        tools=("plan",),
        timeout_s=30.0,
        max_retries=0,
        model_role="orchestrator",
        uses_model=False,
    )

    async def execute(self, agent_input: PlanInput, ctx: AgentContext) -> AgentResult:
        return AgentResult(
            agent=self.spec.name, status=AgentStatus.SUCCEEDED, output=self.plan(agent_input)
        )

    @staticmethod
    def plan(inp: PlanInput) -> PlanOutput:
        notes: list[str] = []
        ai_enabled = bool(inp.ai_requested and inp.provider_available and inp.max_ai_files > 0)
        if inp.ai_requested and not inp.provider_available:
            notes.append(
                "AI audit requested but no model provider is configured; running static-only audit (degraded)."
            )
        if inp.ai_requested and inp.max_ai_files <= 0:
            notes.append("AI audit disabled by max_ai_files=0.")
        repair_enabled = bool(inp.repair_requested)
        if repair_enabled and not inp.has_tests:
            notes.append(
                "No automated tests detected: repairs will rely on static verification only."
            )
        if repair_enabled and not inp.has_git:
            notes.append(
                "Project is not a Git repository: repairs run in a temporary shadow worktree copy."
            )

        skip: set[Stage] = set()
        if not ai_enabled:
            skip.add(Stage.AI_AUDIT)
        if not repair_enabled:
            skip.update(
                {
                    Stage.REPAIR_PLANNING,
                    Stage.PATCH_GENERATION,
                    Stage.PATCH_VALIDATION,
                    Stage.ISOLATED_EXECUTION,
                    Stage.REGRESSION_TESTING,
                    Stage.INDEPENDENT_REVIEW,
                }
            )
        stages = [s.value for s in STAGE_ORDER if s not in skip]
        return PlanOutput(
            stages=stages,
            ai_enabled=ai_enabled,
            repair_enabled=repair_enabled,
            degraded=inp.ai_requested and not ai_enabled,
            notes=notes,
        )

    @staticmethod
    def select_ai_targets(
        inventory: FileInventory,
        findings: list[FindingDraft],
        architecture: ArchitectureMap | None,
        *,
        max_files: int,
        test_patterns: list[str] | None = None,
        entry_points: list[str] | None = None,
    ) -> list[str]:
        """Pick the highest-risk source files to send to the model (bounded)."""
        if max_files <= 0:
            return []
        fan_in = {n.path: n.fan_in for n in architecture.nodes} if architecture else {}
        entries = set(entry_points or [])
        scores: dict[str, float] = defaultdict(float)
        for f in findings:
            scores[f.location.path] += _SEVERITY_WEIGHT.get(f.severity, 1.0)
            if f.category is FindingCategory.SECURITY:
                scores[f.location.path] += 2.0
        candidates: list[tuple[float, str]] = []
        for sf in inventory.files:
            if not is_code_language(sf.language) or sf.language is Language.SHELL:
                continue
            if is_test_path(sf.rel_path, test_patterns):
                continue
            if sf.lines < 3 or sf.size > 200_000:
                continue
            score = scores.get(sf.rel_path, 0.0)
            score += min(fan_in.get(sf.rel_path, 0), 12) * 0.5
            if sf.rel_path in entries:
                score += 2.5
            if sf.language is Language.PYTHON:
                score += 0.2
            candidates.append((score, sf.rel_path))
        candidates.sort(key=lambda item: (-item[0], item[1]))
        return [path for _, path in candidates[:max_files]]

    @staticmethod
    def merge_findings(
        primary: list[FindingDraft], secondary: list[FindingDraft]
    ) -> tuple[list[FindingDraft], list[dict[str, object]]]:
        """Merge agent findings into static findings, resolving duplicates/conflicts."""
        merged = list(primary)
        log: list[dict[str, object]] = []
        by_fp: dict[str, FindingDraft] = {f.fingerprint(): f for f in merged}
        for candidate in secondary:
            fp = candidate.fingerprint()
            existing = by_fp.get(fp)
            if existing is None:
                existing = next(
                    (
                        f
                        for f in merged
                        if f.location.path == candidate.location.path
                        and f.category is candidate.category
                        and f.rule_id != candidate.rule_id
                        and f.title.casefold().strip() == candidate.title.casefold().strip()
                        and abs(f.location.line - candidate.location.line) <= 3
                    ),
                    None,
                )
            if existing is not None:
                rank_gap = abs(existing.severity.rank - candidate.severity.rank)
                existing.confidence = round(max(existing.confidence, candidate.confidence), 2)
                existing.tags = sorted(set(existing.tags) | set(candidate.tags) | {"merged"})
                existing.evidence = [*existing.evidence, *candidate.evidence][:8]
                log.append(
                    {
                        "action": "merged",
                        "rule_id": candidate.rule_id,
                        "into": existing.rule_id,
                        "path": candidate.location.path,
                        "line": candidate.location.line,
                        "severity_conflict": rank_gap >= 2,
                        "kept_severity": existing.severity.value,
                        "proposed_severity": candidate.severity.value,
                    }
                )
                continue
            merged.append(candidate)
            by_fp[fp] = candidate
            log.append(
                {
                    "action": "added",
                    "rule_id": candidate.rule_id,
                    "path": candidate.location.path,
                    "line": candidate.location.line,
                }
            )
        return merged, log

    @staticmethod
    def repair_policy(
        findings: list[FindingDraft], *, min_severity: str, max_findings: int
    ) -> list[FindingDraft]:
        """Choose which findings are eligible for automatic repair, in priority order."""
        threshold = Severity.from_label(min_severity).rank
        eligible = [
            f
            for f in findings
            if f.severity.rank <= threshold
            and not is_test_path(f.location.path)
            and f.category is not FindingCategory.ARCHITECTURE
        ]
        eligible.sort(
            key=lambda f: (f.severity.rank, -f.confidence, f.location.path, f.location.line)
        )
        return eligible[:max_findings]
