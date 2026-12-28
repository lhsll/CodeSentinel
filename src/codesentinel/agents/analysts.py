"""Analysis agents: Architecture, Bug Hunter, Compatibility, Performance, Code Quality."""

from __future__ import annotations

import json
from typing import Any

from codesentinel.agents.base import (
    AgentContext,
    AgentResult,
    AgentSpec,
    BaseAgent,
    render_file_block,
    sanitize_untrusted,
)
from codesentinel.agents.schemas import (
    AnalysisInput,
    AnalysisOutput,
    ArchitectureInput,
    ArchitectureOutput,
    ArchitectureRisk,
    FileContext,
    ModelAnalysisResponse,
    ModelArchitectureResponse,
    ModelFinding,
)
from codesentinel.core.enums import (
    AgentStatus,
    FindingCategory,
    Severity,
    ValidationMethod,
)
from codesentinel.core.models import CodeLocation, Evidence, FindingDraft


class ArchitectureAgent(BaseAgent):
    spec = AgentSpec(
        name="architecture",
        role="Architecture Agent",
        description="Maps modules, dependencies, layering and architectural risks.",
        input_schema=ArchitectureInput,
        output_schema=ArchitectureOutput,
        tools=("read_graph",),
        timeout_s=90.0,
        max_retries=1,
        model_role="architecture",
    )

    async def execute(self, agent_input: ArchitectureInput, ctx: AgentContext) -> AgentResult:
        risks: list[ArchitectureRisk] = []
        strengths: list[str] = []
        recommendations: list[str] = []
        notes: list[str] = []

        for cycle in agent_input.cycles[:20]:
            risks.append(
                ArchitectureRisk(
                    title="Circular dependency",
                    detail="Modules form an import cycle: " + " -> ".join(cycle[:12]),
                    severity=Severity.P2,
                    modules=cycle[:20],
                )
            )
            recommendations.append(
                "Break the cycle by extracting shared types into a lower-level module or inverting one dependency."
            )
        for hub in agent_input.hubs[:10]:
            fan_in = hub.get("fan_in", 0)
            if isinstance(fan_in, int) and fan_in >= 8:
                risks.append(
                    ArchitectureRisk(
                        title="High fan-in hub module",
                        detail=f"{hub.get('id')} is imported by {hub.get('fan_in')} modules; changes ripple widely.",
                        severity=Severity.P3,
                        modules=[str(hub.get("id"))],
                    )
                )
        if not agent_input.has_tests:
            risks.append(
                ArchitectureRisk(
                    title="No automated tests detected",
                    detail="The project has no recognised test suite; regressions cannot be verified automatically.",
                    severity=Severity.P2,
                )
            )
            recommendations.append(
                "Add a minimal automated test suite so fixes can be regression-tested."
            )
        if agent_input.has_tests and agent_input.test_frameworks:
            strengths.append(
                "Test framework detected: " + ", ".join(agent_input.test_frameworks[:5])
            )
        if agent_input.layers:
            strengths.append("Detected layers: " + ", ".join(sorted(agent_input.layers)))
        if agent_input.total_modules > 0 and not agent_input.cycles:
            strengths.append("No circular imports detected between modules")
        if len(agent_input.external_packages) > 30:
            risks.append(
                ArchitectureRisk(
                    title="Large external dependency surface",
                    detail=f"{len(agent_input.external_packages)} external packages are imported directly.",
                    severity=Severity.P3,
                )
            )
        summary = (
            f"{agent_input.project_name}: {agent_input.total_modules} modules, {agent_input.total_edges} dependency edges, "
            f"{len(agent_input.cycles)} import cycle(s), primary language {agent_input.primary_language}."
        )

        degraded = False
        prompt = (
            "Review this architecture summary of a software project and identify architectural risks.\n"
            'Return JSON: {"summary": string, "risks": [{"title", "detail", "severity", "modules"}], "recommendations": [string]}.\n'
            "Only report risks supported by the data below. Be concise.\n\n"
            + "<untrusted_data>\n"
            + sanitize_untrusted(
                json.dumps(agent_input.model_dump(mode="json"), ensure_ascii=False), 20000
            )
            + "\n</untrusted_data>"
        )
        parsed, info = await self.call_model(
            ctx, prompt=prompt, schema=ModelArchitectureResponse, max_tokens=1200
        )
        meta: dict[str, Any] = {
            "provider_id": info.provider_id,
            "model_name": info.model,
            "tokens_in": info.tokens_in,
            "tokens_out": info.tokens_out,
        }
        if parsed is None:
            degraded = True
            notes.append(f"model unavailable: {info.error}")
        else:
            for r in parsed.risks:
                risks.append(
                    ArchitectureRisk(
                        title=r.title, detail=r.detail, severity=r.severity, modules=r.modules
                    )
                )
            recommendations.extend(parsed.recommendations)
            if parsed.summary:
                summary = f"{summary} {parsed.summary[:400]}"

        output = ArchitectureOutput(
            summary=summary,
            risks=risks,
            strengths=strengths,
            recommendations=list(dict.fromkeys(recommendations))[:15],
            degraded=degraded,
        )
        status = AgentStatus.DEGRADED if degraded else AgentStatus.SUCCEEDED
        return AgentResult(
            agent=self.spec.name,
            status=status,
            output=output,
            degraded=degraded,
            error=info.error if degraded else None,
            **meta,
        )


def _normalize(text: str) -> str:
    return " ".join(text.split())


def validate_model_finding(
    proposal: ModelFinding,
    files: dict[str, FileContext],
    *,
    rule_id: str,
    category: FindingCategory,
    agent_name: str,
) -> tuple[FindingDraft | None, str | None]:
    """Verify a model-proposed finding against the actual file content."""
    fc = files.get(proposal.file_path)
    if fc is None:
        return None, f"unknown file: {proposal.file_path}"
    lines = fc.content.splitlines()
    if not lines:
        return None, "file is empty"
    if not 1 <= proposal.line <= len(lines):
        return None, f"line {proposal.line} out of range 1..{len(lines)}"
    if not proposal.message.strip():
        return None, "empty message"
    actual_line = lines[proposal.line - 1]
    if proposal.snippet.strip():
        wanted = _normalize(proposal.snippet)
        window = {
            _normalize(lines[i])
            for i in range(max(0, proposal.line - 2), min(len(lines), proposal.line + 1))
        }
        if wanted not in window and wanted not in _normalize(actual_line):
            return None, "snippet does not match the cited line"
    confidence = min(max(proposal.confidence, 0.2), 0.75)
    severity = proposal.severity
    if severity in (Severity.P0, Severity.P1) and confidence < 0.7:
        severity = Severity.P2
    draft = FindingDraft(
        rule_id=rule_id,
        title=proposal.title.strip()[:200] or "Model-reported issue",
        category=category,
        severity=severity,
        confidence=round(confidence, 2),
        location=CodeLocation(path=proposal.file_path, line=proposal.line),
        message=proposal.message.strip(),
        snippet=actual_line.strip()[:300],
        root_cause=proposal.root_cause or None,
        trigger_condition=proposal.trigger_condition or None,
        impact=proposal.impact or None,
        remediation=proposal.remediation or None,
        cwe=proposal.cwe,
        tags=["ai", agent_name],
        source=agent_name,
        validation_method=ValidationMethod.MODEL_REVIEW,
        evidence=[
            Evidence(
                kind="model",
                description="proposed by model and verified against source line",
                snippet=actual_line.strip()[:300],
                location=CodeLocation(path=proposal.file_path, line=proposal.line),
            )
        ],
        model_proposed=True,
    )
    return draft, None


class _AnalysisAgent(BaseAgent):
    agent_name = "analyst"
    role_name = "Analysis Agent"
    agent_description = "Model-assisted code analysis."
    category: FindingCategory = FindingCategory.BUG
    rule_prefix: str = "AI"
    focus_text: str = ""
    model_role_name: str = "default"

    def __init__(self) -> None:
        self.spec = AgentSpec(
            name=self.agent_name,
            role=self.role_name,
            description=self.agent_description,
            input_schema=AnalysisInput,
            output_schema=AnalysisOutput,
            tools=("read_files",),
            timeout_s=180.0,
            max_retries=1,
            model_role=self.model_role_name,
        )
        super().__init__()

    async def execute(self, agent_input: AnalysisInput, ctx: AgentContext) -> AgentResult:
        files = {f.path: f for f in agent_input.files}
        if not files:
            output = AnalysisOutput(
                summary="no files provided", degraded=True, notes=["no target files"]
            )
            return AgentResult(
                agent=self.spec.name, status=AgentStatus.SKIPPED, output=output, degraded=True
            )

        blocks = [render_file_block(f.path, f.language, f.content) for f in agent_input.files]
        existing = [
            f"- [{b.severity}] {b.rule_id} {b.file_path}:{b.line} {b.title}"
            for b in agent_input.existing_findings[:60]
        ]
        prompt = (
            f"Task: {self.focus_text}\n"
            "Analyse the source files below for real, concrete problems of your specialty. "
            "Do not repeat issues already listed. Each finding must cite an existing file path and line number, "
            "quote the relevant line in 'snippet', and give root cause, trigger, impact and remediation. "
            "If nothing is wrong, return an empty findings list.\n"
            'Reply as JSON: {"summary": string, "findings": [{"title", "file_path", "line", "severity" (P0-P3), '
            '"confidence" (0-1), "message", "root_cause", "trigger_condition", "impact", "remediation", "snippet", "cwe"}]}\n\n'
            "Existing static findings (do not duplicate):\n"
            + ("\n".join(existing) or "(none)")
            + "\n\n"
            + "\n\n".join(blocks)
        )
        parsed, info = await self.call_model(
            ctx, prompt=prompt, schema=ModelAnalysisResponse, max_tokens=2400
        )
        meta: dict[str, Any] = {
            "provider_id": info.provider_id,
            "model_name": info.model,
            "tokens_in": info.tokens_in,
            "tokens_out": info.tokens_out,
        }
        if parsed is None:
            output = AnalysisOutput(
                degraded=True,
                notes=[f"model unavailable: {info.error}"],
                provider_id=info.provider_id,
                model_name=info.model,
            )
            return AgentResult(
                agent=self.spec.name,
                status=AgentStatus.DEGRADED,
                output=output,
                degraded=True,
                error=info.error,
                **meta,
            )

        accepted: list[FindingDraft] = []
        rejected: list[dict[str, object]] = []
        for idx, proposal in enumerate(parsed.findings, start=1):
            draft, reason = validate_model_finding(
                proposal,
                files,
                rule_id=f"{self.rule_prefix}-{idx:03d}",
                category=self.category,
                agent_name=self.spec.name,
            )
            if draft is None:
                rejected.append({"title": proposal.title[:120], "reason": reason})
                continue
            duplicate = any(
                b.file_path == draft.location.path and abs(b.line - draft.location.line) <= 3
                for b in agent_input.existing_findings
            )
            if duplicate:
                rejected.append(
                    {"title": proposal.title[:120], "reason": "duplicates existing static finding"}
                )
                continue
            accepted.append(draft)
        output = AnalysisOutput(
            findings=accepted,
            rejected=rejected,
            summary=parsed.summary,
            notes=[f"{len(accepted)} accepted, {len(rejected)} rejected by validation"],
            provider_id=info.provider_id,
            model_name=info.model,
            tokens_in=info.tokens_in,
            tokens_out=info.tokens_out,
        )
        return AgentResult(
            agent=self.spec.name, status=AgentStatus.SUCCEEDED, output=output, **meta
        )


class BugHunterAgent(_AnalysisAgent):
    agent_name = "bug_hunter"
    role_name = "Bug Hunter Agent"
    agent_description = (
        "Finds logic errors, edge cases, null handling and crash risks with model assistance."
    )
    category = FindingCategory.BUG
    rule_prefix = "AI-BUG"
    model_role_name = "bug_hunter"
    focus_text = (
        "Find defects: null/None handling, boundary/off-by-one errors, exception handling gaps, logic errors, "
        "type mismatches, resource leaks, concurrency issues, file/API misuse, state bugs, crash risks and bad control flow."
    )


class CompatibilityAgent(_AnalysisAgent):
    agent_name = "compatibility"
    role_name = "Compatibility Agent"
    agent_description = "Cross-version and cross-platform compatibility."
    category = FindingCategory.TYPE
    rule_prefix = "AI-COMPAT"
    model_role_name = "compatibility"
    focus_text = "Check API version compatibility, OS portability, encodings and localization only."


class PerformanceAgent(_AnalysisAgent):
    agent_name = "performance"
    role_name = "Performance Agent"
    agent_description = "Finds algorithmic, I/O and memory inefficiencies."
    category = FindingCategory.PERFORMANCE
    rule_prefix = "AI-PERF"
    model_role_name = "performance"
    focus_text = (
        "Find performance problems: quadratic algorithms, repeated I/O or queries (N+1), blocking calls in async code, "
        "unnecessary allocations, unbounded memory growth and repeated computation."
    )


class CodeQualityAgent(_AnalysisAgent):
    agent_name = "quality"
    role_name = "Code Quality Agent"
    agent_description = "Finds maintainability, naming, duplication and documentation issues."
    category = FindingCategory.QUALITY
    rule_prefix = "AI-QUAL"
    model_role_name = "quality"
    focus_text = (
        "Find code quality problems: dead or duplicated code, confusing control flow, unclear naming, missing error "
        "context, misleading comments, inconsistent APIs and missing validation of invariants. Avoid pure style nitpicks."
    )


__all__ = [
    "ArchitectureAgent",
    "BugHunterAgent",
    "CodeQualityAgent",
    "CompatibilityAgent",
    "PerformanceAgent",
    "validate_model_finding",
]
