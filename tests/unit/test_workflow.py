"""Workflow engine tests: full runs, repair rounds, resume, timeouts and recoverable failures."""

from __future__ import annotations

import asyncio

import pytest

from codesentinel.core.errors import (
    ConfigError,
    ConflictError,
    NotFoundError,
    StorageUnavailable,
    ValidationError,
)
from codesentinel.workflow.handlers import StageHandlers


def stages_of(detail: dict) -> dict[str, dict]:
    return {s["key"]: s for s in detail["workflow"]["stages"]}


async def test_audit_only_workflow_completes_without_repairs(container, example_project):
    root = example_project("buggy-python")
    project = container.projects.register(root)
    task = container.audits.create(project_id=project["id"], mode="audit", start=False)
    detail = await container.audits.run(task["id"])
    assert detail["status"] == "completed"
    assert detail["error"] is None
    stages = stages_of(detail)
    for key in (
        "initialize",
        "project_discovery",
        "project_understanding",
        "static_analysis",
        "finding_validation",
        "finding_deduplication",
        "severity_assessment",
        "final_reporting",
    ):
        assert stages[key]["status"] == "succeeded", (key, stages[key])
    assert stages["ai_audit"]["status"] == "skipped"
    assert stages["repair_planning"]["status"] == "skipped"  # audit-only mode
    assert not any("#r1" in k for k in stages)
    assert detail["workflow"]["degraded"] is True  # no model provider configured
    counts = detail["finding_counts"]
    assert counts["total"] > 5
    assert counts["by_severity"]["P2"] >= 3
    rules = {
        f["rule_id"] for f in container.findings.list(task_id=task["id"], page_size=200)["items"]
    }
    assert {"CS-B001", "CS-B002", "CS-B003", "CS-B009"} <= rules
    assert container.repairs.list(task_id=task["id"])["total"] == 0
    assert container.reports.get_by_task(task["id"])["summary"]["total_findings"] == counts["total"]
    validation = stages["finding_validation"]["summary"]
    dedup = stages["finding_deduplication"]["summary"]
    assert validation["accepted"] - dedup["duplicates_removed"] == counts["total"]
    assert validation["verified"] >= 1
    assert validation["rejected"] == 0


async def test_audit_fix_repairs_verified_findings_in_worktree(container, git_project):
    root = git_project()
    project = container.projects.register(root)
    task = container.audits.create(project_id=project["id"], mode="audit_fix", start=False)
    detail = await container.audits.run(task["id"])
    assert detail["status"] == "completed", detail.get("error")
    stages = stages_of(detail)
    for key in (
        "repair_planning",
        "patch_generation#r1",
        "patch_validation#r1",
        "isolated_execution#r1",
        "regression_testing#r1",
        "independent_review#r1",
    ):
        assert stages[key]["status"] == "succeeded", (key, stages[key])
    assert stages["patch_generation#r1"]["summary"]["generated"] >= 1
    assert stages["regression_testing#r1"]["summary"]["passed"] >= 1
    assert stages["independent_review#r1"]["summary"]["approved"] >= 1
    findings = container.findings.list(task_id=task["id"], page_size=100)["items"]
    b003 = next(f for f in findings if f["rule_id"] == "CS-B003")
    assert b003["status"] == "verified"
    assert b003["verified"] is True
    detail_f = container.findings.get(b003["id"])
    tos = [h["to"] for h in detail_f["history"]]
    assert tos[:5] == ["detected", "confirmed", "fix_planned", "fixed", "verified"]
    attempt = detail_f["repairs"][0]
    assert attempt["status"] == "succeeded"
    assert attempt["strategy"] == "rule:CS-B003"
    assert [t["kind"] for t in attempt["tests"]] == ["baseline", "regression"]
    assert attempt["tests"][1]["status"] == "passed"
    assert attempt["tests"][1]["passed"] >= 1
    patch = attempt["patches"][0]
    assert patch["generator"] == "deterministic"
    assert patch["applied"] is True
    assert "is None" in patch["content"]
    assert attempt["review"]["verdict"] == "approve"
    assert attempt["review"]["checks"]["scope_limited"] is True
    # User's uncommitted edits are untouched in the original repository.
    assert "== None" in (root / "app.py").read_text()
    report = container.reports.get_by_task(task["id"])
    assert report["summary"]["verified_fixed"] == 1
    assert "```diff" in report["markdown"]
    # Isolated worktrees are cleaned up after the run.
    assert list((container.settings.resolved_data_dir() / "workspaces").iterdir()) == []


async def test_resume_after_stage_crash_keeps_checkpoints(container, example_project, monkeypatch):
    root = example_project("buggy-python")
    project = container.projects.register(root)
    task = container.audits.create(project_id=project["id"], mode="audit", start=False)

    async def boom(self, key):
        raise RuntimeError("simulated crash in static analysis")

    original = StageHandlers._stage_static_analysis
    monkeypatch.setattr(StageHandlers, "_stage_static_analysis", boom)
    detail = await container.audits.run(task["id"])
    assert detail["status"] == "failed"
    assert "simulated crash" in (detail["error"] or "")
    stages = stages_of(detail)
    assert stages["static_analysis"]["status"] == "failed"
    assert stages["project_understanding"]["status"] == "succeeded"
    assert detail["workflow"]["status"] == "failed"
    assert detail["finding_counts"]["total"] == 0  # nothing validated yet
    init_started = stages["initialize"]["started_at"]

    monkeypatch.setattr(StageHandlers, "_stage_static_analysis", original)
    resumed = await container.audits.resume(task["id"])
    assert resumed["status"] == "completed"
    assert resumed["workflow"]["id"] == detail["workflow"]["id"]
    assert stages_of(resumed)["initialize"]["started_at"] == init_started  # not re-executed
    assert resumed["finding_counts"]["total"] > 5
    assert container.reports.get_by_task(task["id"]) is not None


async def test_stage_timeout_pauses_and_resume_completes(container, example_project, monkeypatch):
    container.settings.workflow.stage_timeout_s = 0.15
    root = example_project("buggy-python")
    project = container.projects.register(root)
    task = container.audits.create(project_id=project["id"], mode="audit", start=False)

    original = StageHandlers._stage_project_understanding

    async def slow(self, key):
        await asyncio.sleep(0.6)
        return await original(self, key)

    monkeypatch.setattr(StageHandlers, "_stage_project_understanding", slow)
    detail = await container.audits.run(task["id"])
    assert detail["status"] == "paused"
    stages = stages_of(detail)
    assert stages["project_understanding"]["status"] == "timeout"
    assert "timed out" in stages["project_understanding"]["error"]
    assert detail["workflow"]["status"] == "paused"

    monkeypatch.setattr(StageHandlers, "_stage_project_understanding", original)
    container.settings.workflow.stage_timeout_s = 120
    resumed = await container.audits.resume(task["id"])
    assert resumed["status"] == "completed"
    assert stages_of(resumed)["project_understanding"]["status"] == "succeeded"


async def test_recoverable_storage_failure_retries_then_pauses(
    container, example_project, monkeypatch
):
    root = example_project("no-tests")
    project = container.projects.register(root)
    task = container.audits.create(project_id=project["id"], mode="audit", start=False)
    calls = {"n": 0}

    async def flaky(self, key):
        calls["n"] += 1
        raise StorageUnavailable("database temporarily unavailable")

    original = StageHandlers._stage_severity_assessment
    monkeypatch.setattr(StageHandlers, "_stage_severity_assessment", flaky)
    detail = await container.audits.run(task["id"])
    assert detail["status"] == "paused"
    assert calls["n"] == 2  # one initial attempt + one configured retry
    stages = stages_of(detail)
    assert stages["severity_assessment"]["status"] == "recoverable"
    assert stages["severity_assessment"]["attempts"] == 2
    # Findings discovered before the failure are preserved.
    assert detail["finding_counts"]["total"] > 0

    monkeypatch.setattr(StageHandlers, "_stage_severity_assessment", original)
    resumed = await container.audits.resume(task["id"])
    assert resumed["status"] == "completed"
    assert resumed["finding_counts"]["total"] == detail["finding_counts"]["total"]


async def test_conflicts_for_running_or_completed_tasks(container, example_project):
    root = example_project("no-tests")
    project = container.projects.register(root)
    task = container.audits.create(project_id=project["id"], mode="audit", start=False)
    await container.audits.run(task["id"])
    with pytest.raises(ConflictError):
        await container.audits.run(task["id"])
    with pytest.raises(ConflictError):
        await container.audits.resume(task["id"])


async def test_task_events_are_persisted_and_published(container, example_project):
    root = example_project("no-tests")
    project = container.projects.register(root)
    events: list[dict] = []

    async def collect():
        sub = container.events.subscribe()
        try:
            return sub
        finally:
            pass

    task = container.audits.create(project_id=project["id"], mode="audit", start=False)
    sub = container.events.subscribe(task["id"])
    await container.audits.run(task["id"])
    await asyncio.sleep(0.05)  # let call_soon_threadsafe callbacks run
    while not sub.queue.empty():
        ev = sub.queue.get_nowait()
        events.append(ev.to_dict())
    container.events.unsubscribe(sub)
    types = [e["type"] for e in events]
    assert "stage.started" in types
    assert "stage.finished" in types
    assert "finding.created" in types
    assert "report.generated" in types
    assert types[-1] in ("task.status", "stage.finished", "report.generated")
    persisted = container.audits.events(task["id"])
    assert len(persisted) >= len(events) - 1
    assert all(e["task_id"] == task["id"] for e in persisted)
    assert container.events.history(task["id"])
    assert collect  # helper referenced for clarity


async def test_run_project_tests_service(container, example_project):
    root = example_project("clean-python")
    project = container.projects.register(root)
    task = container.audits.create(project_id=project["id"], mode="audit", start=False)
    result = await container.audits.run_tests(task["id"])
    assert result["status"] == "passed"
    assert result["passed"] >= 4
    assert result["failed"] == 0

    root2 = example_project("no-tests")
    project2 = container.projects.register(root2)
    task2 = container.audits.create(project_id=project2["id"], mode="audit", start=False)
    result2 = await container.audits.run_tests(task2["id"])
    assert result2["status"] == "no_tests"
    assert result2["notes"]


async def test_finding_status_transitions_and_suppression(container, example_project):
    root = example_project("buggy-python")
    project = container.projects.register(root)
    task = container.audits.create(project_id=project["id"], mode="audit", start=False)
    await container.audits.run(task["id"])
    finding = container.findings.list(task_id=task["id"], page_size=100)["items"][0]
    updated = container.findings.update_status(
        finding["id"], "confirmed", reason="reviewed by human"
    )
    assert updated["status"] == "confirmed"
    assert updated["history"][-1]["actor"] == "user"
    with pytest.raises(ValidationError):
        container.findings.update_status(
            finding["id"], "verified"
        )  # confirmed -> verified is not allowed
    with pytest.raises(ValidationError):
        container.findings.update_status(finding["id"], "bogus")
    suppressed = container.findings.suppress(finding["id"], "false positive")
    assert suppressed["status"] == "suppressed"
    with pytest.raises(NotFoundError):
        container.findings.get("fnd_missing")


def test_config_service_updates_and_validates(container):
    public = container.config.get_public()
    assert public["repair"]["max_attempts_per_finding"] == 3
    updated = container.config.set_value("repair.max_attempts_per_finding", 2)
    assert updated["repair"]["max_attempts_per_finding"] == 2
    assert updated["runtime_overrides"]["repair.max_attempts_per_finding"] == 2
    assert container.repair_engine.settings.max_attempts_per_finding == 2
    with pytest.raises(ConfigError):
        container.config.set_value("repair.max_attempts_per_finding", 999)
    with pytest.raises(ConfigError):
        container.config.set_value("audit.nonexistent_field", 1)
    with pytest.raises(ConfigError):
        container.config.set_value("bogus", 1)
    with pytest.raises(ConfigError):
        container.config.set_value("audit.severity_threshold", "P9")
    updated2 = container.config.set_value("sandbox.memory_mb", 512)
    assert updated2["sandbox"]["memory_mb"] == 512
    assert container.test_runner.policy.memory_mb == 512
    providers = container.config.providers()
    assert providers["providers"] == []
    assert providers["router"]["available"] == []


def test_runtime_overrides_survive_container_restart(container, settings):
    container.config.set_value("audit.max_ai_files", 4)
    from codesentinel.services import build_container

    fresh = build_container(settings, load_plugins=False)
    try:
        assert fresh.settings.audit.max_ai_files == 4
    finally:
        fresh.close()
