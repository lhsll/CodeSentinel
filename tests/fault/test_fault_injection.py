"""Fault-injection tests: provider outages, sandbox failures, bad patches, corrupted checkpoints."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from codesentinel.core.config import Settings
from codesentinel.services import build_container
from codesentinel.storage.repositories import TaskRepository, WorkflowRepository


def _settings(tmp_path: Path, **extra) -> Settings:
    overrides = {"data_dir": str(tmp_path / "data"), **extra}
    s = Settings.load(overrides=overrides)
    s.ensure_dirs()
    return s


def _ai_settings(
    tmp_path: Path, base_url: str, *, timeout_s: float = 10.0, max_attempts: int = 2
) -> Settings:
    return _settings(
        tmp_path,
        models={
            "providers": [
                {
                    "id": "fake",
                    "type": "openai",
                    "base_url": base_url,
                    "api_key": "test-key",
                    "model": "m",
                    "max_retries": 0,
                    "timeout_s": timeout_s,
                }
            ],
            "routing": {"default": ["fake"]},
        },
        repair={"max_attempts_per_finding": max_attempts},
    )


def buggy_default_project(tmp_path: Path) -> Path:
    """A project whose tests encode the buggy behaviour, so a correct fix breaks them."""
    root = tmp_path / "default-bug"
    root.mkdir()
    (root / "app.py").write_text(
        "def add(x, items=[]):\n    items.append(x)\n    return items\n", encoding="utf-8"
    )
    (root / "test_app.py").write_text(
        "from app import add\n\n\ndef test_reuses_default_list():\n    assert add(1) == [1]\n    assert add(2) == [1, 2]\n",
        encoding="utf-8",
    )
    return root


async def test_regression_failure_rolls_back_and_marks_finding_failed(tmp_path):
    container = build_container(_settings(tmp_path), load_plugins=False)
    try:
        root = buggy_default_project(tmp_path)
        project = container.projects.register(root)
        task = container.audits.create(project_id=project["id"], mode="audit_fix", start=False)
        detail = await container.audits.run(task["id"])
        assert detail["status"] == "completed"
        findings = container.findings.list(task_id=task["id"], page_size=100)["items"]
        b001 = next(f for f in findings if f["rule_id"] == "CS-B001")
        assert b001["status"] == "failed"
        repairs = container.repairs.list(finding_id=b001["id"])["items"]
        assert repairs
        assert all(r["status"] == "rolled_back" for r in repairs)
        assert "regression tests failed" in (repairs[0]["error"] or "")
        tests = repairs[0]["tests"]
        assert tests[0]["kind"] == "baseline"
        assert tests[0]["status"] == "passed"
        assert tests[1]["kind"] == "regression"
        assert tests[1]["status"] == "failed"
        assert "items=[]" in (root / "app.py").read_text()  # rolled back, original intact
        assert list((container.settings.resolved_data_dir() / "workspaces").iterdir()) == []
    finally:
        container.close()


async def test_sandbox_test_runner_missing_marks_finding_failed(tmp_path, monkeypatch):
    from codesentinel.testing.runner import TestRunner

    monkeypatch.setattr(
        TestRunner,
        "resolve_command",
        lambda self, command: (None, "test runner binary not available: fake"),
    )
    container = build_container(_settings(tmp_path), load_plugins=False)
    try:
        root = buggy_default_project(tmp_path)
        project = container.projects.register(root)
        task = container.audits.create(project_id=project["id"], mode="audit_fix", start=False)
        detail = await container.audits.run(task["id"])
        assert detail["status"] == "completed"
        findings = container.findings.list(task_id=task["id"], page_size=100)["items"]
        b001 = next(f for f in findings if f["rule_id"] == "CS-B001")
        assert b001["status"] == "failed"
        repairs = container.repairs.list(finding_id=b001["id"])["items"]
        assert repairs
        assert repairs[0]["status"] == "rolled_back"
        assert [t["kind"] for t in repairs[0]["tests"]] == ["baseline", "regression"]
        assert all(t["status"] == "error" for t in repairs[0]["tests"])
        assert "regression tests failed" in (repairs[0]["error"] or "")
        assert "items=[]" in (root / "app.py").read_text()
    finally:
        container.close()


async def test_test_timeout_is_handled_as_failure(tmp_path):
    container = build_container(_settings(tmp_path, sandbox={"timeout_s": 1.0}), load_plugins=False)
    try:
        root = tmp_path / "slow-tests"
        root.mkdir()
        (root / "app.py").write_text(
            "def f(x):\n    if x == None:\n        return 1\n    return 2\n", encoding="utf-8"
        )
        (root / "test_app.py").write_text(
            "import time\nfrom app import f\n\n\ndef test_slow():\n    time.sleep(10)\n    assert f(None) == 1\n",
            encoding="utf-8",
        )
        project = container.projects.register(root)
        task = container.audits.create(project_id=project["id"], mode="audit_fix", start=False)
        detail = await container.audits.run(task["id"])
        assert detail["status"] == "completed"
        findings = container.findings.list(task_id=task["id"], page_size=100)["items"]
        b003 = next(f for f in findings if f["rule_id"] == "CS-B003")
        assert b003["status"] == "failed"
        repairs = container.repairs.list(finding_id=b003["id"])["items"]
        assert repairs[0]["status"] == "rolled_back"
        assert repairs[0]["tests"][0]["status"] == "timeout"
        assert "== None" in (root / "app.py").read_text()
    finally:
        container.close()


async def test_provider_timeout_degrades_ai_audit(tmp_path, example_project):
    async def slow_handler(reader, writer):
        try:
            await asyncio.sleep(3)
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(slow_handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    container = build_container(
        _ai_settings(tmp_path, f"http://127.0.0.1:{port}/v1", timeout_s=0.3), load_plugins=False
    )
    try:
        root = example_project("no-tests")
        project = container.projects.register(root)
        task = container.audits.create(project_id=project["id"], mode="audit", start=False)
        detail = await container.audits.run(task["id"])
        assert detail["status"] == "completed"
        stages = {s["key"]: s for s in detail["workflow"]["stages"]}
        assert stages["ai_audit"]["status"] == "succeeded"
        assert stages["ai_audit"]["summary"]["degraded"] is True
        assert detail["workflow"]["degraded"] is True
        assert detail["finding_counts"]["total"] > 0
    finally:
        container.close()
        server.close()
        await server.wait_closed()


async def test_unappliable_model_patch_exhausts_attempts_without_crash(tmp_path, fake_llm):
    root = tmp_path / "unappliable"
    root.mkdir()
    (root / "app.py").write_text(
        "def f(p):\n    fh = open(p)\n    return fh.read()\n", encoding="utf-8"
    )

    def responder(body, path):
        prompt = body["messages"][-1]["content"]
        if "Fix the following finding" in prompt:
            bad = "--- a/app.py\n+++ b/app.py\n@@ -1,3 +1,3 @@\n def f(p):\n-    fh = open_missing_context(p)\n+    with open(p) as fh:\n     return fh.read()\n"
            return json.dumps(
                {"analysis": "x", "unified_diff": bad, "summary": "x", "confidence": 0.9}
            )
        return json.dumps({"verdict": "approve", "reasons": [], "risk_notes": []})

    fake_llm.content_fn = responder
    container = build_container(
        _ai_settings(tmp_path, fake_llm.base_url, max_attempts=2), load_plugins=False
    )
    try:
        project = container.projects.register(root)
        task = container.audits.create(project_id=project["id"], mode="audit_fix", start=False)
        detail = await container.audits.run(task["id"])
        assert detail["status"] == "completed"
        findings = container.findings.list(task_id=task["id"], page_size=100)["items"]
        b005 = next(f for f in findings if f["rule_id"] == "CS-B005")
        assert b005["status"] == "failed"
        repairs = container.repairs.list(finding_id=b005["id"])["items"]
        assert len(repairs) == 2
        assert all(r["status"] == "failed" for r in repairs)
        assert "does not apply" in (repairs[0]["error"] or "")
        assert "fh = open(p)" in (root / "app.py").read_text()
        # Round 2 asked the model again with feedback from round 1.
        prompts = [
            r["body"]["messages"][-1]["content"] for r in fake_llm.requests_to("/chat/completions")
        ]
        assert sum("Fix the following finding" in p for p in prompts) >= 2
        assert any("Previous failed attempts" in p for p in prompts)
    finally:
        container.close()


async def test_event_persistence_failure_does_not_break_workflow(
    tmp_path, example_project, monkeypatch
):
    container = build_container(_settings(tmp_path), load_plugins=False)
    try:

        def broken_persist(event_type, task_id, payload):
            raise RuntimeError("event store offline")

        monkeypatch.setattr(container, "_persist_event", broken_persist)
        root = example_project("no-tests")
        project = container.projects.register(root)
        task = container.audits.create(project_id=project["id"], mode="audit", start=False)
        detail = await container.audits.run(task["id"])
        assert detail["status"] == "completed"
        assert detail["finding_counts"]["total"] > 0
        assert container.reports.get_by_task(task["id"]) is not None
    finally:
        container.close()


async def test_corrupted_ai_checkpoint_is_ignored_on_resume(
    tmp_path, fake_llm, example_project, monkeypatch
):
    from codesentinel.workflow.handlers import StageHandlers

    fake_llm.set_findings([{"title": "x", "file_path": "app.py", "line": 1, "message": "m"}])
    container = build_container(_ai_settings(tmp_path, fake_llm.base_url), load_plugins=False)
    try:
        root = example_project("buggy-python")
        project = container.projects.register(root)
        task = container.audits.create(project_id=project["id"], mode="audit", start=False)

        original = StageHandlers._stage_finding_validation

        async def boom(self, key):
            raise RuntimeError("crash before validation")

        monkeypatch.setattr(StageHandlers, "_stage_finding_validation", boom)
        failed = await container.audits.run(task["id"])
        assert failed["status"] == "failed"
        # Corrupt the AI checkpoint (simulating a partially written / tampered checkpoint).
        with container.db.session() as s:
            wf = WorkflowRepository(s).get_latest_for_task(task["id"])
            cps = dict(wf.checkpoints)
            cps["ai_audit"]["data"]["ai_drafts"] = ["not-a-draft", {"broken": True}, 42]
            wf.checkpoints = cps

        monkeypatch.setattr(StageHandlers, "_stage_finding_validation", original)
        resumed = await container.audits.resume(task["id"])
        assert resumed["status"] == "completed"
        assert resumed["finding_counts"]["total"] > 0
        assert all(
            not f["model_proposed"]
            for f in container.findings.list(task_id=task["id"], page_size=200)["items"]
        )
    finally:
        container.close()


async def test_database_unavailable_is_reported_as_recoverable(
    tmp_path, example_project, monkeypatch
):
    from codesentinel.core.errors import StorageUnavailable
    from codesentinel.workflow.handlers import StageHandlers

    container = build_container(_settings(tmp_path), load_plugins=False)
    try:
        root = example_project("no-tests")
        project = container.projects.register(root)
        task = container.audits.create(project_id=project["id"], mode="audit", start=False)
        original = StageHandlers._stage_finding_validation
        calls = {"n": 0}

        async def flaky(self, key):
            calls["n"] += 1
            raise StorageUnavailable("disk I/O error")

        monkeypatch.setattr(StageHandlers, "_stage_finding_validation", flaky)
        detail = await container.audits.run(task["id"])
        assert detail["status"] == "paused"
        assert calls["n"] == 2
        assert detail["workflow"]["status"] == "paused"
        stages = {s["key"]: s for s in detail["workflow"]["stages"]}
        assert stages["finding_validation"]["status"] == "recoverable"
        with container.db.session() as s:
            row = TaskRepository(s).get(task["id"])
            assert row.status == "paused"
        monkeypatch.setattr(StageHandlers, "_stage_finding_validation", original)
        resumed = await container.audits.resume(task["id"])
        assert resumed["status"] == "completed"
        assert resumed["finding_counts"]["total"] > 0
    finally:
        container.close()
