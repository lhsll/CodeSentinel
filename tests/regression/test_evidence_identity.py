"""Independent sites are not duplicates, and source text alone is not proof of intent."""

from __future__ import annotations

import subprocess

import pytest

from codesentinel.analyzers import mypy_adapter, ruff_adapter
from codesentinel.analyzers.base import ScanContext
from codesentinel.bughunter.pipeline import validate_findings
from codesentinel.core.config import AuditSettings
from codesentinel.core.enums import FindingCategory, Severity
from codesentinel.core.models import CodeLocation, FindingDraft
from codesentinel.discovery import ProjectDetector
from codesentinel.scanner.walker import walk_project
from codesentinel.workflow.handlers import StageHandlers


async def test_adjacent_hits_and_comments(container, tmp_path):
    path = tmp_path / "ts"
    path.mkdir()
    (path / "index.ts").write_text(
        "// if (v == NaN)\nfunction run(v:number){\n"
        "    if(v !== NaN) return add(v);\n"
        "    if(v === NaN) return add(0);\n}\n"
        "const test = x === NaN || y === NaN;\n"
    )
    key = container.audits.create(path=str(path))["id"]
    task = await container.audits.run(key)
    stages = {s["key"]: s for s in task["workflow"]["stages"]}
    findings = container.findings.list(task_id=key)
    rows = [r for r in findings["items"] if r["rule_id"] == "CS-B102"]
    assert sorted(r["location"]["line"] for r in rows) == [3, 4, 6, 6]
    assert len({r["fingerprint"] for r in rows}) == 4
    assert stages["finding_deduplication"]["summary"]["remaining"] == findings["total"]
    assert all(r["status"] == "detected" and not r["verified"] for r in rows)
    assert all("inequality" in r["message"] for r in rows)
    assert all(r["evidence"][1]["kind"] == "code" for r in rows)
    assert {r["id"] for r in container.reports.get_by_task(key)["content"]["findings"]} == {
        r["id"] for r in findings["items"]
    }


@pytest.mark.parametrize(
    ("line", "quote"), [(1, "stale()"), (99, "actual()"), (2, "stale()"), (1, "   ")]
)
def test_contradictory_ast_evidence_cannot_confirm(tmp_path, line, quote):
    (tmp_path / "test.py").write_text("actual()\n\nactual()\n")
    item = FindingDraft(
        rule_id="DEMO",
        title="Test",
        severity=Severity.P3,
        category=FindingCategory.BUG,
        message="Call",
        confidence=0.9,
        location=CodeLocation(path="test.py", line=line),
        snippet=quote,
    )
    accepted, rejected = validate_findings([item], walk_project(tmp_path))
    assert accepted or rejected
    assert not any(f.verified for f in accepted)


async def test_commit_then_interrupt_reuses_detection_rows(container, tmp_path, monkeypatch):
    root = tmp_path / "src"
    root.mkdir()
    (root / "cart.py").write_text("def cart(x=[]):\n    return x\n")
    container.settings.audit.enabled_analyzers = ["rules"]
    key = container.audits.create(path=str(root))["id"]
    original = StageHandlers._stage_finding_validation
    captured = []

    async def fail_once(self, key):
        result = await original(self, key)
        captured.append(result.data["finding_ids"])
        if len(captured) == 1:
            raise RuntimeError("interrupted after commit")
        return result

    monkeypatch.setattr(StageHandlers, "_stage_finding_validation", fail_once)
    task = await container.audits.run(key)
    if task["status"] != "completed":
        task = await container.audits.resume(key)
    assert task["status"] == "completed"
    assert len(captured) == 2
    assert captured[0] == captured[1]
    found = container.findings.list(task_id=key)
    assert found["total"] == 1
    assert found["items"][0]["status"] == "confirmed"


@pytest.mark.parametrize(
    ("adapter", "code", "text"),
    [
        ("mypy", 2, ""),
        ("mypy", 1, "invalid"),
        ("mypy", 1, "{"),
        ("mypy", -1, ""),
        ("ruff", 2, "[]"),
        ("ruff", 0, "{}"),
        ("ruff", 0, ""),
        ("ruff", 0, "invalid"),
    ],
)
def test_adapter_error_is_not_a_clean_result(tmp_path, monkeypatch, adapter, code, text):
    (tmp_path / "a.py").write_text("value=1\n")
    scan = ScanContext(
        tmp_path, walk_project(tmp_path), ProjectDetector().detect(tmp_path), AuditSettings()
    )
    analyzer = mypy_adapter.MypyAdapter() if adapter == "mypy" else ruff_adapter.RuffAdapter()

    def result(*args, **kwargs):
        if code == -1:
            raise subprocess.TimeoutExpired(["mypy", "private-marker"], 1)
        return subprocess.CompletedProcess([], code, stdout=text, stderr="private-marker")

    monkeypatch.setattr(subprocess, "run", result)
    items, stats = analyzer.timed_analyze(scan)
    assert not items
    assert stats.error
    assert "private-marker" not in stats.error
    assert not stats.ran


async def test_repair_refuses_edits_outside_the_cited_line(container, example_project):
    root = example_project("cart")
    container.settings.audit.enabled_analyzers = ["rules"]
    key = container.audits.create(path=str(root))["id"]
    await container.audits.run(key)
    item = container.findings.list(task_id=key)["items"][0]
    file = root / "cart.py"
    new = file.read_text().replace("Teaching", "Learning")
    file.write_text(new)
    result = await container.repairs.repair_finding(item["id"])
    assert result["outcome"]["status"] == "failed"
    assert "rescan" in result["outcome"]["message"]
    assert result["outcome"]["attempts"] == []
    assert file.read_text() == new
    assert not any((container.settings.resolved_data_dir() / "workspaces").iterdir())


async def test_staged_repair_fails_on_revision_drift(container, example_project, monkeypatch):
    root = example_project("cart")
    container.settings.audit.enabled_analyzers = ["rules"]
    key = container.audits.create(path=str(root), mode="audit_fix")["id"]
    original = StageHandlers._stage_patch_generation
    file = root / "cart.py"
    new = file.read_text().replace("Teaching", "Learning")

    async def change(self, key):
        value = await original(self, key)
        file.write_text(new)
        return value

    monkeypatch.setattr(StageHandlers, "_stage_patch_generation", change)
    result = await container.audits.run(key)
    assert result["status"] == "failed"
    assert "rescan" in result["error"]
    assert not any((container.settings.resolved_data_dir() / "workspaces").iterdir())
    assert file.read_text() == new
    assert not any(
        f["status"] in ("fixed", "verified") for f in container.findings.list(task_id=key)["items"]
    )


async def test_all_analyzers_unusable_is_not_success(container, example_project, monkeypatch):
    root = example_project("cart")
    container.settings.audit.enabled_analyzers = ["rules"]
    key = container.audits.create(path=str(root))["id"]

    def broken(*args):
        raise RuntimeError("private-marker")

    rules = next(a for a in container.analyzers.adapters if a.name == "rules")
    monkeypatch.setattr(rules, "analyze", broken)
    result = await container.audits.run(key)
    assert result["status"] == "failed"
    assert "private-marker" not in str(result)


async def test_exact_duplicate_winner_is_preserved(container, example_project, monkeypatch):
    root = example_project("cart")
    container.settings.audit.enabled_analyzers = ["rules"]
    key = container.audits.create(path=str(root))["id"]
    rules = next(a for a in container.analyzers.adapters if a.name == "rules")
    original = rules.analyze

    def duplicate(ctx):
        item = original(ctx)[0]
        weaker = item.model_copy(update={"title": "weak", "confidence": 0.15})
        return [weaker, item]

    monkeypatch.setattr(rules, "analyze", duplicate)
    result = await container.audits.run(key)
    assert result["status"] == "completed"
    findings = container.findings.list(task_id=key)
    assert findings["total"] == 1
    assert findings["items"][0]["title"] == "Mutable default argument"
    assert findings["items"][0]["status"] == "confirmed"
    assert "deduplicated" in findings["items"][0]["tags"]
