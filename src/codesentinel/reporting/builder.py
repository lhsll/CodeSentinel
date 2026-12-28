"""Audit report generation (JSON + Markdown) from persisted workflow results."""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from sqlalchemy.orm import Session

from codesentinel import __version__
from codesentinel.core.config import Settings
from codesentinel.core.enums import FindingStatus, Severity
from codesentinel.core.ids import new_id
from codesentinel.core.redaction import redact, redact_obj
from codesentinel.storage.db import Database
from codesentinel.storage.models import AuditReport
from codesentinel.storage.repositories import (
    AgentExecutionRepository,
    FindingRepository,
    ProjectRepository,
    RepairRepository,
    ReportRepository,
    TaskRepository,
    WorkflowRepository,
)

_SEVERITY_TITLES = {
    "P0": "Critical (P0)",
    "P1": "High (P1)",
    "P2": "Medium (P2)",
    "P3": "Low (P3)",
    "P4": "Info (P4)",
}


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()


class ReportBuilder:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    # ---- data collection ---------------------------------------------------
    def collect(
        self, task_id: str, *, workflow_notes: list[str] | None = None, degraded: bool = False
    ) -> dict[str, Any]:
        with self.db.session() as s:
            task = TaskRepository(s).get(task_id)
            if task is None:
                raise ValueError(f"task not found: {task_id}")
            previous = ReportRepository(s).get_by_task(task_id)
            report_id = previous.id if previous else new_id("report")
            if workflow_notes is None:
                workflow_notes = (task.summary_json or {}).get("notes", [])
            project = ProjectRepository(s).get(task.project_id)
            execution = WorkflowRepository(s).get_latest_for_task(task_id)
            findings = FindingRepository(s).all_for_task(task_id)
            frepo = FindingRepository(s)
            rrepo = RepairRepository(s)
            agents = AgentExecutionRepository(s).list_by_task(task_id)
            checkpoints = dict(execution.checkpoints or {}) if execution is not None else {}
            stage_states = dict(execution.stage_states or {}) if execution is not None else {}

            finding_payloads: list[dict[str, Any]] = []
            repairs_payload: list[dict[str, Any]] = []
            for f in findings:
                attempts = rrepo.list_attempts(finding_id=f.id)
                history = frepo.history(f.id)
                finding_repairs: list[dict[str, Any]] = []
                for a in attempts:
                    patches = rrepo.patches_for_attempt(a.id)
                    tests = rrepo.tests_for_attempt(a.id)
                    repair = {
                        "attempt_id": a.id,
                        "attempt_no": a.attempt_no,
                        "status": a.status,
                        "strategy": a.strategy,
                        "error": redact(a.error) if a.error else None,
                        "worktree_path": a.worktree_path,
                        "started_at": _iso(a.started_at),
                        "finished_at": _iso(a.finished_at),
                        "review": a.review_json,
                        "test_summary": a.test_summary,
                        "patches": [
                            {
                                "patch_id": p.id,
                                "generator": p.generator,
                                "files": p.files,
                                "lines_added": p.lines_added,
                                "lines_removed": p.lines_removed,
                                "applied": p.applied,
                                "content": redact(p.content),
                            }
                            for p in patches
                        ],
                        "tests": [
                            {
                                "test_id": t.id,
                                "kind": t.kind,
                                "status": t.status,
                                "exit_code": t.exit_code,
                                "passed": t.passed,
                                "failed": t.failed,
                                "errors": t.errors,
                                "skipped": t.skipped,
                                "duration_ms": t.duration_ms,
                                "command": t.command,
                            }
                            for t in tests
                        ],
                    }
                    finding_repairs.append(repair)
                    repairs_payload.append(
                        {"finding_id": f.id, "rule_id": f.rule_id, "title": f.title, **repair}
                    )
                finding_payloads.append(
                    {
                        "id": f.id,
                        "rule_id": f.rule_id,
                        "title": f.title,
                        "category": f.category,
                        "severity": f.severity,
                        "severity_rationale": f.severity_rationale,
                        "confidence": f.confidence,
                        "status": f.status,
                        "verified": f.verified,
                        "location": {
                            "path": f.file_path,
                            "line": f.line,
                            "column": f.column,
                            "end_line": f.end_line,
                        },
                        "snippet": redact(f.snippet) if f.snippet else None,
                        "message": redact(f.message),
                        "root_cause": redact(f.root_cause) if f.root_cause else None,
                        "trigger_condition": f.trigger_condition,
                        "impact": f.impact,
                        "remediation": f.remediation,
                        "cwe": f.cwe,
                        "tags": list(f.tags or []),
                        "source": f.source,
                        "validation_method": f.validation_method,
                        "validation": f.validation_json,
                        "evidence": redact_obj(f.evidence_json),
                        "model_proposed": f.model_proposed,
                        "history": [
                            {
                                "from": h.from_status,
                                "to": h.to_status,
                                "reason": h.reason,
                                "actor": h.actor,
                                "at": _iso(h.created_at),
                            }
                            for h in history
                        ],
                        "repairs": finding_repairs,
                    }
                )
            agent_payloads = [
                {
                    "agent": a.agent_name,
                    "stage": a.stage,
                    "status": a.status,
                    "provider": a.provider_id,
                    "model": a.model_name,
                    "tokens_in": a.tokens_in,
                    "tokens_out": a.tokens_out,
                    "latency_ms": a.latency_ms,
                    "attempts": a.attempts,
                    "degraded": a.degraded,
                    "error": redact(a.error) if a.error else None,
                }
                for a in agents
            ]
            task_payload = {
                "id": task.id,
                "status": task.status,
                "mode": task.mode,
                "created_at": _iso(task.created_at),
                "started_at": _iso(task.started_at),
                "finished_at": _iso(task.finished_at),
                "error": task.error,
            }
            project_payload = {
                "id": project.id if project else None,
                "name": project.name if project else None,
                "root_path": project.root_path if project else None,
                "profile": project.profile_json if project else {},
            }

        severity_counts = Counter(f["severity"] for f in finding_payloads)
        category_counts = Counter(f["category"] for f in finding_payloads)
        status_counts = Counter(f["status"] for f in finding_payloads)
        repair_status_counts = Counter(r["status"] for r in repairs_payload)
        summary = {
            "total_findings": len(finding_payloads),
            "by_severity": dict(sorted(severity_counts.items())),
            "by_category": dict(sorted(category_counts.items())),
            "by_status": dict(sorted(status_counts.items())),
            "verified": sum(1 for f in finding_payloads if f["verified"]),
            "model_proposed": sum(1 for f in finding_payloads if f["model_proposed"]),
            "fixed": status_counts.get(FindingStatus.FIXED.value, 0),
            "verified_fixed": status_counts.get(FindingStatus.VERIFIED.value, 0),
            "repairs": {
                "attempts": len(repairs_payload),
                "by_status": dict(sorted(repair_status_counts.items())),
                "succeeded": repair_status_counts.get("succeeded", 0),
            },
            "degraded": bool(degraded or (execution.degraded if execution is not None else False)),
            "notes": list(workflow_notes or []),
        }
        arch = checkpoints.get("project_understanding", {}).get("data", {}).get("architecture", {})
        stages = [
            {
                "key": key,
                "stage": state.get("stage"),
                "status": state.get("status"),
                "duration_ms": state.get("duration_ms"),
                "attempts": state.get("attempts"),
                "error": state.get("error"),
                "summary": state.get("summary"),
            }
            for key, state in stage_states.items()
        ]
        static = checkpoints.get("static_analysis", {}).get("data", {})
        report: dict[str, Any] = {
            "report_id": report_id,
            "task_id": task_id,
            "generated_at": datetime.now(UTC).isoformat(),
            "tool": {"name": "CodeSentinel", "version": __version__},
            "task": task_payload,
            "project": project_payload,
            "summary": summary,
            "workflow": {
                "execution_id": execution.id if execution is not None else None,
                "status": execution.status if execution is not None else None,
                "current_stage": execution.current_stage if execution is not None else None,
                "stages": stages,
            },
            "analyzers": static.get("stats", static.get("analyzers", [])),
            "architecture": arch,
            "agents": agent_payloads,
            "findings": finding_payloads,
            "repairs": repairs_payload,
        }
        clean = redact_obj(report)
        if not isinstance(clean, dict):
            raise ValueError("report could not be serialized safely")
        report = clean
        report["markdown"] = self.render_markdown(report)
        return report

    # ---- markdown rendering ------------------------------------------------
    def render_markdown(self, report: dict[str, Any]) -> str:
        s = report["summary"]
        proj = report["project"]
        lines: list[str] = []
        lines.append(f"# CodeSentinel Audit Report — {proj.get('name') or report['task_id']}")
        lines.append("")
        lines.append(f"- **Report ID:** `{report['report_id']}`")
        lines.append(f"- **Task ID:** `{report['task_id']}`")
        lines.append(f"- **Project:** `{proj.get('root_path')}`")
        lines.append(f"- **Generated:** {report['generated_at']}")
        lines.append(f"- **Tool:** {report['tool']['name']} {report['tool']['version']}")
        lines.append(
            f"- **Mode:** {report['task']['mode']} · **Status:** {report['task']['status']}"
        )
        if s["degraded"]:
            lines.append("- **Degraded mode:** yes (AI audit was skipped or partially unavailable)")
        lines.append("")
        lines.append("## Summary")
        lines.append("")
        lines.append("| Metric | Value |")
        lines.append("| --- | --- |")
        lines.append(f"| Total findings | {s['total_findings']} |")
        lines.append(f"| Evidence matched (not repair verification) | {s['verified']} |")
        lines.append(f"| Model-proposed findings | {s['model_proposed']} |")
        lines.append(f"| Fixed (unverified) | {s['fixed']} |")
        lines.append(f"| Fixed & verified | {s['verified_fixed']} |")
        lines.append(
            f"| Repair attempts | {s['repairs']['attempts']} (succeeded: {s['repairs']['succeeded']}) |"
        )
        lines.append("")
        if s["by_severity"]:
            lines.append(
                "**By severity:** " + ", ".join(f"{k}: {v}" for k, v in s["by_severity"].items())
            )
            lines.append("")
        if s["by_category"]:
            lines.append(
                "**By category:** " + ", ".join(f"{k}: {v}" for k, v in s["by_category"].items())
            )
            lines.append("")
        if s.get("notes"):
            lines.append("### Notes")
            for note in s["notes"][:20]:
                lines.append(f"- {note}")
            lines.append("")

        arch = report.get("architecture") or {}
        if arch:
            lines.append("## Architecture")
            lines.append("")
            lines.append(
                f"- Modules: {arch.get('nodes', 0)}, dependency edges: {arch.get('edges', 0)}"
            )
            lines.append(f"- Import cycles: {len(arch.get('cycles', []))}")
            if arch.get("layers"):
                lines.append(
                    "- Layers: " + ", ".join(f"{k} ({v})" for k, v in arch["layers"].items())
                )
            for risk in arch.get("risks", [])[:10]:
                lines.append(
                    f"- **[{risk.get('severity')}] {risk.get('title')}:** {risk.get('detail')}"
                )
            if arch.get("strengths"):
                lines.append("- Strengths: " + "; ".join(arch["strengths"][:6]))
            lines.append("")

        stages = report.get("workflow", {}).get("stages", [])
        if stages:
            lines.append("## Workflow stages")
            lines.append("")
            lines.append("| Stage | Status | Duration (ms) | Notes |")
            lines.append("| --- | --- | --- | --- |")
            for st in stages:
                note = (st.get("error") or "").replace("|", "/")[:120]
                lines.append(
                    f"| {st['key']} | {st['status']} | {st.get('duration_ms') or 0} | {note} |"
                )
            lines.append("")

        lines.append("## Findings")
        lines.append("")
        if not report["findings"]:
            lines.append("_No findings were reported._")
            lines.append("")
        by_sev: dict[str, list[dict[str, Any]]] = {}
        for f in report["findings"]:
            by_sev.setdefault(f["severity"], []).append(f)
        for sev in sorted(by_sev, key=lambda x: Severity.from_label(x).rank):
            lines.append(f"### {_SEVERITY_TITLES.get(sev, sev)}")
            lines.append("")
            for f in by_sev[sev]:
                loc = f["location"]
                flag = "evidence matched" if f["verified"] else "needs confirmation"
                lines.append(f"#### `{f['id']}` {f['title']}")
                lines.append("")
                lines.append(
                    f"- **Rule:** `{f['rule_id']}` · **Category:** {f['category']} · **Confidence:** {f['confidence']:.2f} · **Status:** {f['status']} ({flag})"
                )
                lines.append(f"- **Location:** `{loc['path']}:{loc['line']}`")
                if f.get("cwe"):
                    lines.append(f"- **CWE:** {f['cwe']}")
                lines.append(
                    f"- **Source:** {f['source']} · **Validation:** {f['validation_method']}"
                )
                if f.get("severity_rationale"):
                    lines.append(f"- **Severity rationale:** {f['severity_rationale']}")
                lines.append("")
                lines.append(f["message"])
                if f.get("snippet"):
                    lines.append("")
                    lines.append("```text")
                    lines.append(f["snippet"])
                    lines.append("```")
                for label, key in (
                    ("Root cause", "root_cause"),
                    ("Trigger", "trigger_condition"),
                    ("Impact", "impact"),
                    ("Remediation", "remediation"),
                ):
                    if f.get(key):
                        lines.append(f"- **{label}:** {f[key]}")
                if f["repairs"]:
                    lines.append("")
                    lines.append("**Repair attempts:**")
                    for r in f["repairs"]:
                        lines.append(
                            f"- Attempt {r['attempt_no']}: `{r['status']}` · strategy `{r['strategy']}` · generator `{r['patches'][0]['generator'] if r['patches'] else 'n/a'}`"
                        )
                        if r.get("error"):
                            lines.append(f"  - Error: {r['error']}")
                        for run in r["tests"]:
                            lines.append(
                                f"  - {run['kind']}: {run['status']} · passed {run['passed']}, failed {run['failed']}, errors {run['errors']}, skipped {run['skipped']} (exit {run['exit_code']})"
                            )
                        if (r.get("review") or {}).get("verdict"):
                            lines.append(f"  - Independent review: {r['review']['verdict']}")
                        for p in r["patches"]:
                            lines.append("")
                            lines.append("```diff")
                            lines.append(p["content"].rstrip())
                            lines.append("```")
                lines.append("")

        agents = report.get("agents", [])
        if agents:
            lines.append("## Agents")
            lines.append("")
            lines.append(
                "| Agent | Stage | Status | Provider/Model | Tokens in/out | Latency (ms) | Degraded |"
            )
            lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            for a in agents:
                pm = f"{a.get('provider') or '-'}/{a.get('model') or '-'}"
                lines.append(
                    f"| {a['agent']} | {a['stage']} | {a['status']} | {pm} | {a['tokens_in']}/{a['tokens_out']} | {a['latency_ms']} | {a['degraded']} |"
                )
            lines.append("")

        analyzers = report.get("analyzers", [])
        if analyzers:
            lines.append("## Analyzers")
            lines.append("")
            lines.append("| Analyzer | Ran | Findings | Duration (ms) | Skipped reason |")
            lines.append("| --- | --- | --- | --- | --- |")
            for a in analyzers:
                lines.append(
                    f"| {a.get('name')} | {a.get('ran')} | {a.get('findings')} | {a.get('duration_ms')} | {a.get('skipped_reason') or ''} |"
                )
            lines.append("")
        lines.append("---")
        lines.append(
            "_Generated by CodeSentinel. Findings marked 'needs confirmation' are model proposals or pattern matches that were not statically verified._"
        )
        lines.append("")
        return redact("\n".join(lines))

    # ---- persistence -------------------------------------------------------
    def build_and_save(
        self, task_id: str, *, workflow_notes: list[str] | None = None, degraded: bool = False
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        report = self.collect(task_id, workflow_notes=workflow_notes, degraded=degraded)
        with self.db.session() as session:
            self.persist(session, report)
        return report["report_id"], self.paths(task_id), dict(report["summary"])

    def paths(self, task_id: str) -> dict[str, str]:
        folder = self.settings.resolved_data_dir() / "reports"
        folder.mkdir(parents=True, exist_ok=True)
        return {"markdown": str(folder / f"{task_id}.md"), "json": str(folder / f"{task_id}.json")}

    @staticmethod
    def _write(path: Path, data: str) -> None:
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as tmp:
            staged = Path(tmp.name)
            try:
                tmp.write(data)
                tmp.close()
                staged.replace(path)
            finally:
                staged.unlink(missing_ok=True)

    def persist(self, session: Session, snapshot: dict[str, Any]) -> None:
        """Store the SQL snapshot in the caller's transaction. File exports are caches."""
        report = dict(snapshot)
        report.pop("markdown", None)
        task_id = report["task_id"]
        paths = self.paths(task_id)
        existing = ReportRepository(session).get_by_task(task_id)
        if existing is not None and existing.id != report["report_id"]:
            raise ValueError("report changed during collection")
        clean = redact_obj(report)
        if not isinstance(clean, dict):
            raise ValueError("invalid report structure")
        report = clean
        markdown = self.render_markdown(report)
        if existing is not None:
            existing.format = "json"
            existing.path = paths["json"]
            existing.content_json = report
            existing.markdown = markdown
        else:
            ReportRepository(session).add(
                AuditReport(
                    id=report["report_id"],
                    task_id=task_id,
                    format="json",
                    path=paths["json"],
                    content_json=report,
                    markdown=markdown,
                )
            )
        task = TaskRepository(session).get(task_id)
        if task is not None and task.status == "completed":
            task.summary_json = report["summary"]
        session.flush()
        self._write(Path(paths["markdown"]), markdown)
        self._write(
            Path(paths["json"]), json.dumps(report, indent=2, ensure_ascii=False, default=str)
        )

    def get_report(self, report_id: str) -> dict[str, Any] | None:
        with self.db.session() as s:
            row = ReportRepository(s).get(report_id)
            if row is None:
                return None
            return {
                "id": row.id,
                "task_id": row.task_id,
                "created_at": row.created_at.isoformat(),
                "content": row.content_json,
                "markdown": row.markdown,
                "path": row.path,
            }
