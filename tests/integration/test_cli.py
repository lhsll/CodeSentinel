"""CLI integration tests using Typer's CliRunner (in-process, real services)."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from codesentinel.cli.main import app
from codesentinel.workflow.handlers import StageHandlers

runner = CliRunner()


def invoke(data_dir: Path, *args: str):
    return runner.invoke(app, ["--data-dir", str(data_dir), *args])


def test_version_and_help(data_dir):
    res = runner.invoke(app, ["--version"])
    assert res.exit_code == 0
    assert "codesentinel 0.1.0" in res.output
    res = runner.invoke(app, [])
    assert res.exit_code == 0
    assert "Usage" in res.output
    res = runner.invoke(app, ["version"])
    assert res.exit_code == 0
    assert "0.1.0" in res.output
    res = invoke(data_dir, "--help")
    assert "audit" in res.output
    assert "resume" in res.output


def test_init_creates_config_and_registers_project(data_dir, example_project):
    root = example_project("clean-python")
    res = invoke(data_dir, "init", str(root), "--json")
    assert res.exit_code == 0, res.output
    payload = json.loads(res.stdout)
    assert payload["config_created"] is True
    assert payload["project"]["primary_language"] == "python"
    config_file = root / "codesentinel.yaml"
    assert config_file.is_file()
    assert "models:" in config_file.read_text()
    config_file.write_text("# user customized\n", encoding="utf-8")
    res2 = invoke(data_dir, "init", str(root), "--json")
    assert json.loads(res2.stdout)["config_created"] is False
    assert config_file.read_text() == "# user customized\n"
    res3 = invoke(data_dir, "init", str(root), "--force")
    assert res3.exit_code == 0
    assert "models:" in config_file.read_text()
    bad = invoke(data_dir, "init", str(root / "missing"))
    assert bad.exit_code == 1
    assert "not a directory" in bad.output


def test_scan_command_human_and_json(data_dir, example_project):
    root = example_project("multilang")
    res = invoke(data_dir, "scan", str(root), "--json")
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["primary_language"] in ("go", "python", "javascript")
    assert data["architecture"]["modules"] >= 3
    human = invoke(data_dir, "scan", str(root), "--no-architecture")
    assert human.exit_code == 0
    assert "Scan:" in human.output
    assert "Architecture" not in human.output


def test_audit_status_report_flow(data_dir, example_project):
    root = example_project("no-tests")
    res = invoke(data_dir, "audit", str(root), "--json")
    assert res.exit_code == 0, res.output
    payload = json.loads(res.stdout)
    assert payload["task"]["status"] == "completed"
    task_id = payload["task"]["id"]
    assert len(payload["findings"]) > 0

    status = invoke(data_dir, "status", task_id, "--json")
    assert status.exit_code == 0
    assert json.loads(status.stdout)["task"]["id"] == task_id
    human = invoke(data_dir, "status", task_id)
    assert human.exit_code == 0
    assert "Workflow stages" in human.output

    out_file = data_dir / "report.md"
    rep = invoke(data_dir, "report", "--task", task_id, "--output", str(out_file))
    assert rep.exit_code == 0
    assert out_file.read_text().startswith("# CodeSentinel Audit Report")
    rep_json = invoke(data_dir, "report", "--task", task_id, "--format", "json")
    assert rep_json.exit_code == 0
    assert json.loads(rep_json.stdout)["task_id"] == task_id
    md_stdout = invoke(data_dir, "report", "--task", task_id)
    assert "## Findings" in md_stdout.stdout

    missing = invoke(data_dir, "status", "tsk_missing_00000000")
    assert missing.exit_code == 1
    assert "not found" in missing.output


def test_audit_fix_command_repairs_finding(data_dir, git_project):
    root = git_project()
    res = invoke(data_dir, "audit", str(root), "--fix", "--json")
    assert res.exit_code == 0, res.output
    payload = json.loads(res.stdout)
    task_id = payload["task"]["id"]
    b003 = next(f for f in payload["findings"] if f["rule_id"] == "CS-B003")
    assert b003["status"] == "verified"

    # A completed task with no remaining eligible findings is a no-op for `fix --auto`.
    fixed = invoke(data_dir, "fix", "--task", task_id, "--json")
    assert fixed.exit_code == 0
    assert json.loads(fixed.stdout)["task"]["id"] == task_id

    bad = invoke(data_dir, "fix", "--task", "tsk_missing_00000000")
    assert bad.exit_code == 1


def test_fix_finding_option_and_test_command(data_dir, git_project, example_project):
    root = git_project()
    res = invoke(data_dir, "audit", str(root), "--json")
    payload = json.loads(res.stdout)
    task_id = payload["task"]["id"]
    b003 = next(f for f in payload["findings"] if f["rule_id"] == "CS-B003")
    single = invoke(data_dir, "fix", "--task", task_id, "--finding", b003["id"], "--json")
    assert single.exit_code == 0, single.output
    single_data = json.loads(single.stdout)
    assert single_data["single"]["outcome"]["status"] == "succeeded"
    assert single_data["single"]["outcome"]["verified"] is True

    human = invoke(data_dir, "fix", "--task", task_id, "--finding", b003["id"])
    assert human.exit_code == 1  # already verified -> cannot be repaired again

    clean = example_project("clean-python")
    audit = json.loads(invoke(data_dir, "audit", str(clean), "--json").stdout)
    tests = invoke(data_dir, "test", "--task", audit["task"]["id"], "--json")
    assert tests.exit_code == 0, tests.output
    assert json.loads(tests.stdout)["status"] == "passed"
    human_test = invoke(data_dir, "test", "--task", audit["task"]["id"])
    assert human_test.exit_code == 0
    assert "Test run" in human_test.output


def test_resume_command_after_failure(data_dir, example_project, monkeypatch):
    root = example_project("no-tests")
    original = StageHandlers._stage_project_understanding

    async def boom(self, key):
        raise RuntimeError("cli simulated failure")

    monkeypatch.setattr(StageHandlers, "_stage_project_understanding", boom)
    failed = invoke(data_dir, "audit", str(root), "--json")
    assert failed.exit_code == 1
    task_id = json.loads(failed.stdout)["task"]["id"]
    assert json.loads(failed.stdout)["task"]["status"] == "failed"

    monkeypatch.setattr(StageHandlers, "_stage_project_understanding", original)
    resumed = invoke(data_dir, "resume", task_id, "--json")
    assert resumed.exit_code == 0, resumed.output
    assert json.loads(resumed.stdout)["task"]["status"] == "completed"


def test_config_and_doctor_commands(data_dir):
    cfg = invoke(data_dir, "config", "--json")
    assert cfg.exit_code == 0
    data = json.loads(cfg.stdout)
    assert data["repair"]["max_attempts_per_finding"] == 3

    get = invoke(data_dir, "config", "get", "repair.max_attempts_per_finding")
    assert get.exit_code == 0
    assert get.stdout.strip() == "3"
    missing = invoke(data_dir, "config", "get", "repair.nope")
    assert missing.exit_code == 1

    set_res = invoke(data_dir, "config", "set", "repair.max_attempts_per_finding", "2")
    assert set_res.exit_code == 0
    assert "2" in set_res.output
    invalid = invoke(data_dir, "config", "set", "audit.max_files", "not-a-number")
    assert invalid.exit_code == 1

    doctor = invoke(data_dir, "doctor", "--json")
    assert doctor.exit_code == 0
    report = json.loads(doctor.stdout)
    assert report["status"] in ("ok", "degraded")
    assert report["checks"]
    human = invoke(data_dir, "doctor")
    assert human.exit_code == 0
    assert "overall" in human.output


def test_audit_requires_path_or_project_id(data_dir):
    res = invoke(data_dir, "audit")
    assert res.exit_code == 1
    assert "PATH or --project-id" in res.output
