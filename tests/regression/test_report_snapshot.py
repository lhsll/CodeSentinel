"""Durable terminal reports must agree with the task, not the pre-commit snapshot."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


async def test_completed_snapshot(container, example_project):
    key = container.audits.create(path=str(example_project("cart")))["id"]
    done = await container.audits.run(key)
    obj = container.reports.get_by_task(key)
    data = obj["content"]
    assert data["task"]["status"] == data["workflow"]["status"] == done["status"] == "completed"
    assert data["task"]["finished_at"] == done["finished_at"]
    last = data["workflow"]["stages"][-1]
    assert last["key"] == "final_reporting"
    assert last["status"] == "succeeded"
    assert last["duration_ms"] == done["workflow"]["stages"][-1]["duration_ms"]
    assert "**Status:** completed" in obj["markdown"]
    assert "## Analyzers" in obj["markdown"]
    assert any(a["ran"] for a in data["analyzers"])
    assert data["summary"] == done["summary"]
    assert obj["id"] == data["report_id"]


async def test_refresh_preserves_embedded_identity(container, example_project):
    key = container.audits.create(path=str(example_project("no-tests")))["id"]
    await container.audits.run(key)
    old = container.reports.get_by_task(key)
    rid, paths, summary = container.report_builder.build_and_save(key)
    obj = container.reports.get_by_task(key)
    check_exports(rid, old, paths, obj, summary)


def check_exports(rid, old, paths, obj, summary):
    assert (
        rid
        == old["id"]
        == json.loads(Path(paths["json"]).read_text())["report_id"]
        == obj["content"]["report_id"]
    )
    assert rid in Path(paths["markdown"]).read_text()
    assert summary["notes"] == old["summary"]["notes"]


async def test_assertions_in_test_files_are_not_application_checks(container, example_project):
    key = container.audits.create(path=str(example_project("cart")))["id"]
    await container.audits.run(key)
    rows = container.audits.findings(key)["items"]
    assert any(row["rule_id"] == "CS-B001" for row in rows)
    assert not any(row["rule_id"] == "CS-B022" for row in rows)


async def test_export_io_error_is_resumable_and_does_not_announce_success(
    container, example_project, monkeypatch
):
    from codesentinel.core.errors import NotFoundError

    key = container.audits.create(path=str(example_project("cart")))["id"]
    root = container.settings.resolved_data_dir() / "reports"
    root.rmdir()
    root.write_text("not a directory")
    failed = await container.audits.run(key)
    assert failed["status"] in {"failed", "paused"}
    assert failed["finding_counts"]["total"] >= 1
    assert not any(e["type"] == "report.generated" for e in container.audits.events(key))
    with pytest.raises(NotFoundError):
        container.reports.get_by_task(key)
    root.unlink()
    done = await container.audits.resume(key)
    assert done["status"] == "completed"
    assert container.reports.get_by_task(key)["content"]["task"]["status"] == "completed"


async def test_commit_io_fault_is_resumable(container, example_project, monkeypatch):
    from codesentinel.core.errors import NotFoundError

    key = container.audits.create(path=str(example_project("cart")))["id"]

    def refuse_export(path, data):
        raise OSError("not enough space")

    with monkeypatch.context() as mp:
        mp.setattr(container.report_builder, "_write", refuse_export)
        failed = await container.audits.run(key)
    assert failed["status"] == "paused"
    assert failed["workflow"]["stages"][-1]["status"] == "recoverable"
    assert not any(e["type"] == "report.generated" for e in container.audits.events(key))
    with pytest.raises(NotFoundError):
        container.reports.get_by_task(key)
    ids = [r["id"] for r in container.audits.findings(key)["items"]]
    done = await container.audits.resume(key)
    assert done["status"] == "completed"
    assert ids == [r["id"] for r in container.audits.findings(key)["items"]]
    assert container.reports.get_by_task(key)["content"]["workflow"]["status"] == "completed"
