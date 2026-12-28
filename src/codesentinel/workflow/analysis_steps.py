"""Analysis steps: workflow stage implementations."""

from __future__ import annotations

from typing import Any

from codesentinel.agents.orchestrator import OrchestratorAgent
from codesentinel.agents.schemas import (
    AnalysisInput,
    ArchitectureInput,
    FileContext,
    FindingBrief,
    PlanInput,
)
from codesentinel.analyzers.base import ScanContext
from codesentinel.core.enums import (
    EventType,
    FindingCategory,
    Severity,
    Stage,
    StageStatus,
    ValidationMethod,
)
from codesentinel.core.models import CodeLocation, Evidence, FindingDraft
from codesentinel.storage.repositories import (
    ProjectRepository,
)
from codesentinel.workflow.stage_base import (
    MAX_AI_FILE_CHARS,
    StageBase,
    StageResult,
)


class AnalysisSteps(StageBase):
    async def _stage_initialize(self, key: str) -> StageResult:
        ctx = self.ctx
        profile = ctx.ensure_profile()
        ctx.ensure_inventory()
        provider_available = ctx.container.router.has_providers()
        plan_input = PlanInput(
            project_name=profile.name,
            has_tests=profile.has_tests,
            test_command=profile.test_command,
            source_files=profile.source_files,
            has_git=profile.git.is_repo,
            ai_requested=ctx.settings.audit.max_ai_files > 0,
            repair_requested=(ctx.task_mode == "audit_fix" and ctx.settings.repair.enabled),
            provider_available=provider_available,
            max_ai_files=ctx.settings.audit.max_ai_files,
        )
        orchestrator = OrchestratorAgent()
        result = await orchestrator.run(plan_input, self._agent_ctx())
        plan = result.output
        ctx.plan = plan
        ctx.max_repair_rounds = max(1, ctx.settings.repair.max_attempts_per_finding)
        if plan.degraded:
            ctx.degraded = True
            ctx.notes.extend(plan.notes)
        self._record_agent(
            Stage.INITIALIZE.value, result, {"plan_input": plan_input.model_dump(mode="json")}
        )
        return StageResult(
            status=StageStatus.SUCCEEDED,
            summary={"plan": plan.model_dump(mode="json"), "project": profile.summary()},
            data={"plan": plan.model_dump(mode="json")},
        )

    async def _stage_project_discovery(self, key: str) -> StageResult:
        ctx = self.ctx
        profile = ctx.ensure_profile()
        inventory = ctx.ensure_inventory()
        with ctx.db.session() as s:
            repo = ProjectRepository(s)
            project = repo.get(ctx.project_id)
            if project is not None:
                project.profile_json = profile.model_dump(mode="json")
                project.name = profile.name
                repo.touch_audit(project)
        ctx.emit(
            EventType.STAGE_FINISHED,
            {"stage": "project_discovery", "summary": profile.summary()},
        )
        return StageResult(
            status=StageStatus.SUCCEEDED,
            summary={
                "project": profile.summary(),
                "languages": [s.model_dump(mode="json") for s in profile.languages[:8]],
                "ecosystems": profile.ecosystems,
                "manifests": [m.path for m in profile.manifests],
                "test_frameworks": profile.test_frameworks,
                "test_command": profile.test_command,
                "has_tests": profile.has_tests,
                "git_dirty": profile.git.dirty,
                "git_modified": len(profile.git.modified_files),
                "entry_points": profile.entry_points,
                "files_scanned": len(inventory.files),
                "skipped_large": len(inventory.skipped_large),
                "warnings": profile.warnings[:10],
            },
            data={"profile": profile.model_dump(mode="json")},
        )

    async def _stage_project_understanding(self, key: str) -> StageResult:
        ctx = self.ctx
        profile = ctx.ensure_profile()
        arch = ctx.ensure_architecture()
        hubs = sorted(arch.nodes, key=lambda n: (-n.fan_in, n.id))[:10]
        input_data = ArchitectureInput(
            project_name=profile.name,
            primary_language=profile.primary_language.value,
            languages={s.language.value: s.files for s in profile.languages},
            ecosystems=profile.ecosystems,
            total_modules=arch.total_modules,
            total_edges=arch.total_edges,
            cycles=[c.modules[:20] for c in arch.cycles[:20]],
            layers={k: v[:30] for k, v in arch.layers.items()},
            hubs=[
                {"id": n.id, "fan_in": n.fan_in, "fan_out": n.fan_out, "loc": n.loc} for n in hubs
            ],
            external_packages=dict(list(arch.external_packages.items())[:30]),
            entry_points=profile.entry_points,
            has_tests=profile.has_tests,
            test_frameworks=profile.test_frameworks,
            build_scripts=profile.build_scripts,
        )
        agent = ctx.container.architecture_agent
        result = await agent.run(input_data, self._agent_ctx())
        output = result.output
        self._record_agent(
            Stage.PROJECT_UNDERSTANDING.value,
            result,
            {"modules": arch.total_modules, "edges": arch.total_edges},
        )
        drafts: list[FindingDraft] = []
        node_paths = {n.id: n.path for n in arch.nodes}
        for cycle in arch.cycles[:20]:
            first = cycle.modules[0]
            path = node_paths.get(first, first)
            drafts.append(
                FindingDraft(
                    rule_id="CS-A001",
                    title="Circular module dependency",
                    category=FindingCategory.ARCHITECTURE,
                    severity=Severity.P2,
                    confidence=0.95,
                    location=CodeLocation(path=path, line=1),
                    message="Import cycle detected: " + " -> ".join(cycle.modules[:12]),
                    root_cause="Modules in the cycle import each other, so none can be changed or tested in isolation.",
                    impact="Tight coupling, fragile initialisation order and difficult unit testing.",
                    remediation="Extract shared code into a lower-level module or invert one of the dependencies.",
                    tags=["architecture", "cycle"],
                    source="architecture",
                    validation_method=ValidationMethod.STATIC_TOOL,
                    evidence=[
                        Evidence(
                            kind="graph",
                            description="strongly connected component",
                            data={"modules": cycle.modules},
                        )
                    ],
                )
            )
        from codesentinel.discovery.calls import index_calls

        ctx.architecture_drafts = drafts
        calls = index_calls(ctx.ensure_inventory())
        summary = {
            "call_sites": len(calls.sites),
            "modules": arch.total_modules,
            "edges": arch.total_edges,
            "cycles": len(arch.cycles),
            "layers": {k: len(v) for k, v in arch.layers.items()},
            "external_packages": len(arch.external_packages),
            "risks": [r.model_dump(mode="json") for r in output.risks[:15]],
            "strengths": output.strengths,
            "recommendations": output.recommendations,
            "degraded": output.degraded,
            "agent_summary": output.summary,
        }
        if output.degraded:
            ctx.degraded = True
        return StageResult(
            status=StageStatus.SUCCEEDED,
            summary=summary,
            data={
                "architecture": {
                    "call_index": calls.model_dump(mode="json"),
                    "nodes": arch.total_modules,
                    "edges": arch.total_edges,
                    "cycles": [c.modules[:20] for c in arch.cycles[:20]],
                    "layers": {k: len(v) for k, v in arch.layers.items()},
                    "external_packages": dict(list(arch.external_packages.items())[:30]),
                    "risks": [r.model_dump(mode="json") for r in output.risks[:15]],
                    "strengths": output.strengths,
                    "recommendations": output.recommendations,
                    "summary": output.summary,
                },
                "drafts": [d.model_dump(mode="json") for d in drafts],
            },
        )

    async def _stage_static_analysis(self, key: str) -> StageResult:
        ctx = self.ctx
        scan_ctx = ScanContext(
            root=ctx.root,
            inventory=ctx.ensure_inventory(),
            profile=ctx.ensure_profile(),
            audit_settings=ctx.settings.audit,
            architecture=ctx.ensure_architecture(),
        )
        result = ctx.container.analyzers.run(scan_ctx)
        ctx.raw_drafts = result.findings
        summary = result.summary()
        failed = [s.name for s in result.stats if s.error]
        if failed:
            ctx.degraded = True
            ctx.notes.append("Incomplete analysis: " + ", ".join(failed))
            summary["degraded"] = True
            if not any(s.ran for s in result.stats):
                return StageResult(
                    status=StageStatus.FAILED, summary=summary, error="No analyzer completed"
                )
        return StageResult(
            status=StageStatus.SUCCEEDED,
            summary=summary,
            data={"stats": summary["analyzers"], "raw_count": len(result.findings)},
        )

    async def _stage_ai_audit(self, key: str) -> StageResult:
        ctx = self.ctx
        plan = ctx.plan
        if plan is None or not plan.ai_enabled:
            return StageResult(
                status=StageStatus.SKIPPED,
                summary={"reason": "AI audit disabled or no provider available"},
            )
        inventory = ctx.ensure_inventory()
        profile = ctx.ensure_profile()
        static_drafts = ctx.raw_drafts if ctx.raw_drafts is not None else []
        targets = OrchestratorAgent.select_ai_targets(
            inventory,
            static_drafts,
            ctx.ensure_architecture(),
            max_files=ctx.settings.audit.max_ai_files,
            test_patterns=ctx.settings.audit.test_file_patterns,
            entry_points=profile.entry_points,
        )
        file_ctx: list[FileContext] = []
        for rel in targets:
            sf = inventory.get(rel)
            if sf is None:
                continue
            text = sf.read_text()
            truncated = len(text) > MAX_AI_FILE_CHARS
            file_ctx.append(
                FileContext(
                    path=sf.rel_path,
                    language=sf.language.value,
                    content=text[:MAX_AI_FILE_CHARS],
                    truncated=truncated,
                )
            )
        existing = [
            FindingBrief(
                rule_id=f.rule_id,
                title=f.title,
                category=f.category.value,
                severity=f.severity,
                file_path=f.location.path,
                line=f.location.line,
                message=f.message,
            )
            for f in sorted(static_drafts, key=lambda d: d.severity.rank)[
                : ctx.settings.audit.max_ai_findings
            ]
        ]
        ai_drafts: list[FindingDraft] = []
        agents_summary: list[dict[str, Any]] = []
        rejected_total = 0
        for agent in ctx.container.analysis_agents:
            agent_input = AnalysisInput(
                files=file_ctx, existing_findings=existing, focus=getattr(agent, "focus_text", "")
            )
            result = await agent.run(agent_input, self._agent_ctx())
            self._record_agent(
                Stage.AI_AUDIT.value, result, {"files": targets, "existing_findings": len(existing)}
            )
            output = result.output
            if result.status.value in ("degraded", "failed"):
                ctx.degraded = True
            for note in getattr(output, "notes", []) or []:
                if "unavailable" in note:
                    ctx.notes.append(f"{agent.spec.name}: {note}")
            ai_drafts.extend(output.findings)
            rejected_total += len(output.rejected)
            agents_summary.append(
                {
                    "agent": agent.spec.name,
                    "status": result.status.value,
                    "degraded": result.degraded,
                    "accepted": len(output.findings),
                    "rejected": len(output.rejected),
                    "tokens_in": result.tokens_in,
                    "tokens_out": result.tokens_out,
                    "error": result.error,
                }
            )
        ctx.ai_drafts = ai_drafts
        summary = {
            "target_files": targets,
            "agents": agents_summary,
            "ai_findings_accepted": len(ai_drafts),
            "ai_findings_rejected": rejected_total,
            "degraded": any(a["degraded"] for a in agents_summary),
        }
        return StageResult(
            status=StageStatus.SUCCEEDED,
            summary=summary,
            data={"ai_drafts": [d.model_dump(mode="json") for d in ai_drafts], "summary": summary},
        )
