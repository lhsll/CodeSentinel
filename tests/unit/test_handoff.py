"""Evidence policy with detached rows: no DB, checkout, tests or model required."""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime

import pytest

from codesentinel.core.errors import ConflictError, ValidationError
from codesentinel.repair.patch import make_unified_diff
from codesentinel.repair.receipt import patch_receipt, run_counts
from codesentinel.services.handoff import inspect_attempt
from codesentinel.storage.models import (
    AuditTask,
    Finding,
    Patch,
    Project,
    RepairAttempt,
    TestExecution,
)

OLD = "def label(): return '旧'"
NEW = "def label(): return '新'"
DIFF = make_unified_diff("cart.py", OLD, NEW)
SOURCE = hashlib.sha256(OLD.encode()).hexdigest()
HASH = hashlib.sha256(DIFF.encode()).hexdigest()


@pytest.fixture
def record(tmp_path):
    root = tmp_path / "cart"
    root.mkdir()
    project = Project(id="p", root_path=str(root))
    task = AuditTask(id="t", project=project, project_id="p", status="completed")
    finding = Finding(
        id="f",
        task=task,
        task_id="t",
        project_id="p",
        status="verified",
        verified=True,
        model_proposed=False,
        file_path="cart.py",
        validation_json={"source_sha256": SOURCE},
    )
    checks = dict.fromkeys(
        [
            "diff_non_empty",
            "scope_limited",
            "size_within_limit",
            "no_test_modification",
            "tests_not_weakened",
            "no_dangerous_patterns",
            "change_is_real",
            "syntax_valid",
            "tests_not_failing",
        ],
        True,
    )
    attempt = RepairAttempt(
        id="a",
        finding=finding,
        finding_id="f",
        task_id="t",
        status="succeeded",
        finished_at=datetime.now(UTC),
        review_json={"checks": checks, "verdict": "approve", "reasons": []},
    )
    evidence = {"applied": True, "receipt": patch_receipt("a", finding.validation_json, DIFF)}
    attempt.patches = [
        Patch(
            id="d",
            repair_attempt_id="a",
            finding_id="f",
            content=DIFF,
            applied=True,
            format="unified_diff",
            files=["cart.py"],
            lines_added=1,
            lines_removed=1,
            validation_json=evidence,
        )
    ]
    base = {
        "kind": "baseline",
        "status": "failed",
        "command": ["pytest"],
        "exit_code": 1,
        "passed": 1,
        "failed": 1,
        "errors": 0,
        "skipped": 0,
    }
    after = {
        **base,
        "kind": "regression",
        "status": "passed",
        "exit_code": 0,
        "passed": 2,
        "failed": 0,
    }
    attempt.test_summary = {
        "baseline": run_counts(base),
        "after": run_counts(after),
        "regression": {"status": "passed", "ok": True},
    }
    attempt.tests = [TestExecution(task_id="t", repair_attempt_id="a", **t) for t in (base, after)]
    return attempt


def inspect(record):
    return inspect_attempt(record, limit=20)


def test_exact_bytes_and_metadata(record, tmp_path):
    item = inspect(record)
    assert "cart.py" not in repr(item)
    assert item.metadata() == {
        "reason": "ready",
        "available": True,
        "sha256": HASH,
        "bytes": len(DIFF.encode()),
        "source_sha256": SOURCE,
        "baseline": {"passed": 1, "failed": 1, "errors": 0, "skipped": 0},
        "regression": {"passed": 2, "failed": 0, "errors": 0, "skipped": 0},
    }
    assert item.require() == item.require(HASH) == DIFF.encode()
    item.save(tmp_path / "fix.patch", HASH)
    assert (tmp_path / "fix.patch").read_bytes() == DIFF.encode()
    assert (tmp_path / "fix.patch").stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValidationError):
        item.require(HASH.upper())
    with pytest.raises(ConflictError):
        item.save(tmp_path / "other", "0" * 64)
    assert not (tmp_path / "other").exists()
    assert not inspect_attempt(record, limit=1).metadata()["available"]


def test_staged_requires_scope_and_execution(record):
    flags = record.patches[0].validation_json
    flags.update(applies=True, scope_ok=True, max_lines_ok=True)
    assert not inspect(record).metadata()["available"]
    flags.pop("applied")
    record.test_summary.update(applied=True, executed=True, changed_files=["cart.py"])
    record.tests.reverse()
    assert inspect(record).require() == DIFF.encode()
    flags["scope_ok"] = False
    assert not inspect(record).metadata()["available"]
    flags["scope_ok"] = True
    record.test_summary["changed_files"].append("b.py")
    assert not inspect(record).metadata()["available"]


@pytest.mark.parametrize(
    ("target", "key", "value"),
    [
        ("attempt", "status", "rolled_back"),
        ("attempt", "status", "rejected"),
        ("attempt", "finished_at", None),
        ("attempt", "error", "failed"),
        ("task", "status", "running"),
        ("task", "project_id", "p2"),
        ("finding", "task_id", "t2"),
        ("finding", "status", "fixed"),
        ("finding", "status", "suppressed"),
        ("finding", "verified", False),
        ("finding", "model_proposed", True),
        ("attempt", "review_json", []),
        ("review", "verdict", "reject"),
        ("review", "reasons", ["unknown"]),
        ("review", "checks", {}),
        ("checks", "tests_not_failing", False),
        ("checks", "change_is_real", 1),
        ("attempt", "patches", []),
        ("patch", "applied", False),
        ("patch", "finding_id", "f2"),
        ("patch", "repair_attempt_id", "a2"),
        ("patch", "files", ["b.py"]),
        ("patch", "lines_added", 0),
        ("patch", "validation_json", {}),
        ("patch", "validation_json", ["receipt"]),
        ("finding", "validation_json", None),
        ("source", "source_sha256", None),
        ("source", "source_sha256", "1" * 64),
        ("receipt", "repair_id", "a2"),
        ("receipt", "version", True),
        ("patch", "content", DIFF.replace("新", "改")),
        ("patch", "content", DIFF.replace("新", "[REDACTED]")),
        ("patch", "content", DIFF.replace("新", "\ud802")),
        ("patch", "content", DIFF.rstrip()),
        ("attempt", "test_summary", []),
        ("attempt", "tests", []),
        ("test", "kind", "baseline"),
        ("test", "task_id", "t2"),
        ("test", "repair_attempt_id", "a2"),
        ("test", "command", []),
        ("test", "command", ["other"]),
        ("test", "errors", 1),
        ("test", "exit_code", 127),
        ("test", "passed", 0),
        ("test", "passed", 3),
        ("test", "passed", True),
        ("test", "skipped", -1),
        ("baseline", "exit_code", 126),
        ("baseline", "status", "no_tests"),
        ("baseline", "failed", 0),
        ("baseline", "status", "passed"),
        ("summary", "baseline", None),
        ("summary", "after", None),
        ("regression", "ok", 1),
        ("regression", "status", "no_tests"),
    ],
)
def test_inconsistent_evidence_denied(record, target, key, value):
    f = record.finding
    p = record.patches[0]
    row = {
        "attempt": record,
        "task": f.task,
        "finding": f,
        "review": record.review_json,
        "checks": record.review_json["checks"],
        "patch": p,
        "receipt": p.validation_json["receipt"],
        "source": f.validation_json,
        "summary": record.test_summary,
        "regression": record.test_summary["regression"],
        "test": record.tests[1],
        "baseline": record.tests[0],
    }[target]
    if isinstance(row, dict):
        row[key] = value
    else:
        setattr(row, key, value)
    item = inspect(record)
    assert item.metadata()["available"] is False
    assert item.sha256 is None
    with pytest.raises(ConflictError):
        item.require()


def test_no_dropped_tests_even_when_summaries_agree(record):
    record.tests[1].passed = 1
    record.test_summary["after"]["passed"] = 1
    with pytest.raises(ConflictError):
        inspect(record).require()


def test_passing_baseline(record):
    record.tests[0].status = "passed"
    record.tests[0].failed = 0
    record.tests[0].exit_code = 0
    record.test_summary["baseline"].update(status="passed", failed=0, exit_code=0)
    assert inspect(record).require() == DIFF.encode()


def test_no_clobber_no_project_write(record, tmp_path, monkeypatch):
    item = inspect(record)
    target = tmp_path / "existing"
    target.write_bytes(b"keep")
    link = tmp_path / "link"
    link.symlink_to(target)
    for path in (target, link):
        with pytest.raises(ConflictError):
            item.save(path)
    assert link.is_symlink()
    assert target.read_bytes() == b"keep"
    (tmp_path / "alias").symlink_to(tmp_path / "cart")
    for path in (
        tmp_path / "missing" / "x",
        tmp_path / "alias" / "x",
        tmp_path / "cart" / "fix",
        tmp_path / "..",
    ):
        with pytest.raises(ValidationError):
            item.save(path)
    assert not list((tmp_path / "cart").iterdir())

    def full(_):
        raise OSError("no space")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(ValidationError):
        item.save(tmp_path / "partial.patch")
    assert not (tmp_path / "partial.patch").exists()
    assert not list(tmp_path.glob(".patch-*"))
