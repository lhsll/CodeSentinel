"""Storage, reporting and plugin tests."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

from codesentinel.analyzers.base import ScanContext
from codesentinel.core.enums import FindingStatus
from codesentinel.core.errors import NotFoundError
from codesentinel.core.ids import new_id
from codesentinel.discovery import ProjectDetector
from codesentinel.plugins.loader import PluginManager
from codesentinel.reporting.builder import ReportBuilder
from codesentinel.scanner.walker import walk_project
from codesentinel.storage.db import Database
from codesentinel.storage.models import (
    AgentExecution,
    AuditTask,
    EventLog,
    Finding,
    ModelProvider,
    Patch,
    Project,
    RepairAttempt,
    TestExecution,
    WorkflowExecution,
)
from codesentinel.storage.repositories import (
    AgentExecutionRepository,
    ConfigRepository,
    EventRepository,
    FindingRepository,
    ProjectRepository,
    ProviderRepository,
    RepairRepository,
    ReportRepository,
    TaskRepository,
    WorkflowRepository,
)


def test_alembic_upgrade_creates_schema(tmp_path):
    data = tmp_path / "alembic-data"
    data.mkdir()
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "CODESENTINEL_DATA_DIR": str(data),
    }
    root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    db = Database(f"sqlite:///{data / 'codesentinel.db'}")
    import sqlite3

    con = sqlite3.connect(data / "codesentinel.db")
    tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    con.close()
    assert {
        "projects",
        "audit_tasks",
        "findings",
        "repair_attempts",
        "patches",
        "test_executions",
        "audit_reports",
        "event_log",
        "alembic_version",
    } <= tables
    assert db.ping() is True
    db.dispose()


def test_repositories_crud_and_history(tmp_path):
    db = Database(f"sqlite:///{tmp_path / 'repo.db'}")
    db.create_all()
    with db.session() as s:
        projects = ProjectRepository(s)
        project = projects.add(
            Project(
                id=new_id("project"),
                name="demo",
                root_path=str(tmp_path / "demo"),
                profile_json={"k": 1},
            )
        )
        assert projects.get(project.id).name == "demo"
        assert projects.get_by_path(str(tmp_path / "demo")).id == project.id
        projects.touch_audit(project)
        assert project.last_audit_at is not None
        rows, total = projects.list(search="dem")
        assert total == 1
        assert rows[0].id == project.id

        tasks = TaskRepository(s)
        task = tasks.add(
            AuditTask(id=new_id("task"), project_id=project.id, status="pending", mode="audit")
        )
        wf = WorkflowRepository(s).add(
            WorkflowExecution(
                id=new_id("workflow"),
                task_id=task.id,
                status="running",
                stage_states={},
                checkpoints={},
            )
        )
        assert WorkflowRepository(s).get_latest_for_task(task.id).id == wf.id
        assert tasks.list(project_id=project.id, status="pending")[1] == 1

        findings = FindingRepository(s)
        finding = findings.add(
            Finding(
                id=new_id("finding"),
                task_id=task.id,
                project_id=project.id,
                fingerprint="fp1",
                rule_id="CS-B003",
                title="t",
                category="bug",
                severity="P3",
                confidence=0.9,
                status="detected",
                file_path="a.py",
                line=1,
                message="m",
            )
        )
        findings.set_status(finding, FindingStatus.CONFIRMED, "ok", "tester")
        assert finding.status == "confirmed"
        history = findings.history(finding.id)
        assert [h.to_status for h in history] == ["confirmed"]
        assert findings.list(task_id=task.id, severity="P3", category="bug", search="t")[1] == 1

        repairs = RepairRepository(s)
        attempt = repairs.add_attempt(
            RepairAttempt(
                id=new_id("repair"),
                finding_id=finding.id,
                task_id=task.id,
                attempt_no=1,
                status="applied",
            )
        )
        assert repairs.next_attempt_no(finding.id) == 2
        patch = repairs.add_patch(
            Patch(
                id=new_id("patch"),
                repair_attempt_id=attempt.id,
                finding_id=finding.id,
                content="diff",
                files=["a.py"],
            )
        )
        assert repairs.get_patch(patch.id).content == "diff"
        repairs.add_test(
            TestExecution(
                id=new_id("test"),
                task_id=task.id,
                repair_attempt_id=attempt.id,
                kind="regression",
                status="passed",
                passed=2,
            )
        )
        assert len(repairs.tests_for_attempt(attempt.id)) == 1
        assert len(repairs.tests_for_task(task.id)) == 1
        assert len(repairs.list_attempts(finding_id=finding.id)) == 1

        events = EventRepository(s)
        events.add(EventLog(task_id=task.id, type="stage.started", payload={"stage": "x"}))
        e2 = events.add(EventLog(task_id=task.id, type="finding.created", payload={}))
        assert [e.id for e in events.list(task_id=task.id, after_id=e2.id - 1)] == [e2.id]
        assert len(events.list(task_id=task.id, type_prefix="finding")) == 1

        config = ConfigRepository(s)
        config.set("override:audit.max_ai_files", {"value": 5})
        config.set("override:audit.max_ai_files", {"value": 7})
        assert config.get("override:audit.max_ai_files") == {"value": 7}
        assert config.all()["override:audit.max_ai_files"]["value"] == 7

        providers = ProviderRepository(s)
        providers.upsert(
            ModelProvider(
                id="p1",
                name="p1",
                type="openai",
                model="m",
                base_url="http://x",
                enabled=True,
                config_json={},
            )
        )
        providers.upsert(
            ModelProvider(
                id="p1",
                name="p1b",
                type="openai",
                model="m2",
                base_url="http://x",
                enabled=False,
                config_json={},
            )
        )
        assert providers.get("p1").name == "p1b"
        assert len(providers.list()) == 1
        assert providers.delete("p1") is True
        assert providers.delete("p1") is False

        agents = AgentExecutionRepository(s)
        agents.add(
            AgentExecution(
                id=new_id("agent"),
                task_id=task.id,
                stage="ai_audit",
                agent_name="bug_hunter",
                status="succeeded",
            )
        )
        assert len(agents.list_by_task(task.id)) == 1

        reports = ReportRepository(s)
        assert reports.get_by_task(task.id) is None
        reports.add(
            __import__("codesentinel.storage.models", fromlist=["AuditReport"]).AuditReport(
                id=new_id("report"), task_id=task.id, content_json={"summary": {}}, markdown="# r"
            )
        )
        assert reports.get_by_task(task.id) is not None
        assert reports.list()[1] == 1

        # unique (finding_id, attempt_no)
        with pytest.raises(IntegrityError):
            repairs.add_attempt(
                RepairAttempt(
                    id=new_id("repair"),
                    finding_id=finding.id,
                    task_id=task.id,
                    attempt_no=1,
                    status="failed",
                )
            )
        s.rollback()
    db.dispose()


def test_database_ping_and_missing_dir():
    db = Database("sqlite:////nonexistent-dir-xyz/db.sqlite")
    assert db.ping() is False
    db.dispose()


def _seed_task(container, example_project):
    root = example_project("dangerous-build")
    project = container.projects.register(root)
    task = container.audits.create(project_id=project["id"], mode="audit", start=False)
    return root, project, task


async def test_workflow_report_redacts_secrets_and_renders_markdown(container, example_project):
    _root, _project, task = _seed_task(container, example_project)
    detail = await container.audits.run(task["id"])
    assert detail["status"] == "completed"
    report = container.reports.get_by_task(task["id"])
    content = report["content"]
    markdown = report["markdown"]
    assert report["summary"]["total_findings"] > 0
    assert "CS-B009" in {f["rule_id"] for f in content["findings"]}
    assert "FIXTURE_PRIVATE_VALUE_001" not in json.dumps(content)
    assert "FIXTURE_PRIVATE_VALUE_001" not in markdown
    # No raw secret from the project may appear in the report.
    assert "sk-demo-9f8e7d6c5b4a39281706f5e4d3c2b1a0" not in markdown
    assert "super-secret-password-value" not in markdown
    assert "sk-demo-9f8e7d6c5b4a39281706f5e4d3c2b1a0" not in json.dumps(content)
    assert "# CodeSentinel Audit Report" in markdown
    assert "## Summary" in markdown
    assert "## Findings" in markdown
    assert content["project"]["name"]
    assert content["workflow"]["stages"]
    # Files were written to disk and are exported correctly.
    md_path = Path(container.settings.resolved_data_dir() / "reports" / f"{task['id']}.md")
    assert await asyncio.to_thread(md_path.is_file)
    md, media, filename = container.reports.export(report["id"], "markdown")
    assert media.startswith("text/markdown")
    assert filename.endswith(".md")
    assert md.startswith("# CodeSentinel")
    js, media2, _ = container.reports.export(report["id"], "json")
    assert media2 == "application/json"
    assert json.loads(js)["report_id"] == report["id"]
    with pytest.raises(NotFoundError):
        container.reports.export(report["id"], "pdf")


def test_report_builder_markdown_with_repair_diff(container, example_project):
    """ReportBuilder renders repair attempts, tests and review verdicts from DB rows."""
    from codesentinel.storage.models import AuditReport

    root = example_project("buggy-python")
    project = container.projects.register(root)
    with container.db.session() as s:
        task = TaskRepository(s).add(
            AuditTask(
                id=new_id("task"), project_id=project["id"], status="completed", mode="audit_fix"
            )
        )
        finding = FindingRepository(s).add(
            Finding(
                id=new_id("finding"),
                task_id=task.id,
                project_id=project["id"],
                fingerprint="fp",
                rule_id="CS-B003",
                title="Comparison to None",
                category="bug",
                severity="P3",
                confidence=0.9,
                status="verified",
                verified=True,
                file_path="app.py",
                line=1,
                message="use is None",
                snippet="if x == None:",
                source="rules",
                validation_method="static_ast",
                validation_json={"level": "static_verified"},
                evidence_json=[],
                tags=[],
                severity_rationale="rule base",
            )
        )
        FindingRepository(s).add_history(finding.id, None, "detected", "created", "analyzer")
        attempt = RepairAttempt(
            id=new_id("repair"),
            finding_id=finding.id,
            task_id=task.id,
            attempt_no=1,
            status="succeeded",
            strategy="rule:CS-B003",
            test_summary={"regression": {"ok": True, "status": "passed"}},
            review_json={"verdict": "approve", "checks": {"scope_limited": True}},
        )
        s.add(attempt)
        s.add(
            Patch(
                id=new_id("patch"),
                repair_attempt_id=attempt.id,
                finding_id=finding.id,
                content="--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-a\n+b\n",
                files=["app.py"],
                lines_added=1,
                lines_removed=1,
                generator="deterministic",
                applied=True,
            )
        )
        s.add(
            TestExecution(
                id=new_id("test"),
                task_id=task.id,
                repair_attempt_id=attempt.id,
                kind="regression",
                status="passed",
                passed=2,
                failed=0,
                errors=0,
                skipped=0,
                duration_ms=10,
                command=["pytest"],
            )
        )
        s.add(
            AgentExecution(
                id=new_id("agent"),
                task_id=task.id,
                stage="ai_audit",
                agent_name="bug_hunter",
                status="degraded",
                degraded=True,
                provider_id=None,
                tokens_in=0,
                tokens_out=0,
                latency_ms=5,
                attempts=1,
            )
        )
        task_id = task.id
    builder = ReportBuilder(container.db, container.settings)
    report = builder.collect(task_id, workflow_notes=["note"], degraded=True)
    md = report["markdown"]
    assert "Repair attempts" in md
    assert "```diff" in md
    assert "deterministic" in md
    assert "Agents" in md
    assert "bug_hunter" in md
    assert "Degraded mode" in md
    assert "CS-B003" in md
    assert "app.py" in md
    assert report["summary"]["verified_fixed"] == 1
    assert report["summary"]["repairs"]["succeeded"] == 1
    assert report["summary"]["degraded"] is True
    with pytest.raises(ValueError):
        builder.collect("missing-task")
    # Persist through the repository path used by the workflow stage.
    report_id, paths, summary = builder.build_and_save(task_id)
    assert Path(paths["markdown"]).is_file()
    assert Path(paths["json"]).is_file()
    with container.db.session() as s:
        row = ReportRepository(s).get(report_id)
        assert isinstance(row, AuditReport)
        assert row.markdown.startswith("# CodeSentinel")
    report_id2, _, _ = builder.build_and_save(task_id)
    assert report_id2 == report_id  # idempotent: existing report updated in place
    assert summary["total_findings"] == 1


def test_report_service_ensure_for_task_builds_on_demand(container, example_project):
    _root, _project, task = _seed_task(container, example_project)
    with pytest.raises(NotFoundError):
        container.reports.ensure_for_task(task["id"])  # pending task has no report
    import asyncio

    asyncio.run(container.audits.run(task["id"]))
    report = container.reports.ensure_for_task(task["id"])
    assert report["task_id"] == task["id"]
    listing = container.reports.list()
    assert listing["total"] == 1
    assert container.reports.get(report["id"])["id"] == report["id"]


def test_plugin_manager_loads_plugins_and_records_failures(container, tmp_path):
    plugin_dir = container.settings.resolved_data_dir() / "plugins"
    good = plugin_dir / "custom-checks"
    good.mkdir(parents=True)
    (good / "plugin.py").write_text(
        """
PLUGIN_VERSION = "1.2.3"
PLUGIN_DESCRIPTION = "demo plugin"

from codesentinel.analyzers.base import AnalyzerAdapter
from codesentinel.analyzers.rulekit import PatternRule, RuleMeta
from codesentinel.core.enums import FindingCategory, Language, Severity, ValidationMethod
from codesentinel.core.models import FindingDraft, CodeLocation


class NoopAnalyzer(AnalyzerAdapter):
    name = "noop"
    tool = "noop"
    def analyze(self, ctx):
        return []


def register(registry):
    registry.register_analyzer(NoopAnalyzer())
    registry.register_rule(PatternRule(
        RuleMeta(id="PLG-001", title="Forbidden word", category=FindingCategory.QUALITY, severity=Severity.P4,
                 description="demo", remediation="demo", languages=(Language.PYTHON,), validation_method=ValidationMethod.STATIC_PATTERN),
        r"FORBIDDEN_TOKEN", "forbidden token found"))
""",
        encoding="utf-8",
    )
    broken = plugin_dir / "broken-plugin"
    broken.mkdir()
    (broken / "plugin.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    manager = PluginManager(container)
    plugins = manager.list()
    names = {p.name: p for p in plugins}
    assert names["custom-checks"].status == "loaded"
    assert names["custom-checks"].version == "1.2.3"
    assert "analyzer:noop" in names["custom-checks"].registered
    assert "rule:PLG-001" in names["custom-checks"].registered
    assert names["broken-plugin"].status == "error"
    assert "boom" in (names["broken-plugin"].error or "")
    # The custom rule is active in the shared rule pack adapter.
    assert "noop" in container.analyzers.adapter_names()
    rule_adapter = next(a for a in container.analyzers.adapters if a.name == "rules")
    assert "plugin:custom-checks" in rule_adapter.packs


def test_plugin_rule_detects_pattern(container, tmp_path):
    plugin_dir = container.settings.resolved_data_dir() / "plugins"
    pdir = plugin_dir / "token-check"
    pdir.mkdir(parents=True)
    (pdir / "plugin.py").write_text(
        """
from codesentinel.analyzers.rulekit import PatternRule, RuleMeta
from codesentinel.core.enums import FindingCategory, Language, Severity, ValidationMethod


def register(registry):
    registry.register_rule(PatternRule(
        RuleMeta(id="PLG-002", title="Forbidden word", category=FindingCategory.QUALITY, severity=Severity.P4,
                 description="demo", remediation="demo", languages=(Language.PYTHON,), validation_method=ValidationMethod.STATIC_PATTERN),
        r"FORBIDDEN_TOKEN", "forbidden token found"))
""",
        encoding="utf-8",
    )
    manager = PluginManager(container)
    manager.load()
    project = tmp_path / "proj"
    project.mkdir()
    (project / "a.py").write_text("x = 'FORBIDDEN_TOKEN'\n", encoding="utf-8")
    inv = walk_project(project)
    profile = ProjectDetector().detect(project)
    rule_adapter = next(a for a in container.analyzers.adapters if a.name == "rules")
    findings = rule_adapter.analyze(
        ScanContext(
            root=project, inventory=inv, profile=profile, audit_settings=container.settings.audit
        )
    )
    assert any(f.rule_id == "PLG-002" for f in findings)
