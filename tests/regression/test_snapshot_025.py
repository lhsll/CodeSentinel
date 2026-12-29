"""0.2.5 pins for stored-snapshot boundaries: fail closed, and keep 0.1.0 reports comparable."""

from __future__ import annotations

import json

import pytest

from codesentinel.core.errors import ConflictError
from codesentinel.reporting.snapshots import Snapshot, compare_snapshots


def finding(num: int, **over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": f"f{num}",
        "rule_id": "BH:literal-default",
        "category": "bug",
        "severity": "P2",
        "status": "confirmed",
        "verified": True,
        "title": "private title text",
        "location": {"path": "pkg/mod.py", "line": num, "column": None, "end_line": num},
    }
    base.update(over)
    return base


def stored(key: str, findings: list[dict[str, object]] | None = None, **over: object) -> dict:
    """Shape of a report written by the 0.1.0 builder: extra private keys must be ignored."""
    entries = findings if findings is not None else [finding(1)]
    base: dict[str, object] = {
        "report_id": f"rep-{key}",
        "task_id": f"task-{key}",
        "task": {"id": f"task-{key}", "status": "completed", "mode": "quality"},
        "project": {"id": "proj-1", "name": "private name", "root_path": "private root"},
        "tool": {"name": "CodeSentinel", "version": "0.1.0"},
        "summary": {"total_findings": len(entries), "degraded": False, "notes": ["private note"]},
        "analyzers": [
            {
                "name": "rules",
                "tool": "builtin",
                "ran": True,
                "findings": len(entries),
                "duration_ms": 3,
                "skipped_reason": None,
                "error": None,
            }
        ],
        "findings": entries,
        "snippet": "private code",
    }
    base.update(over)
    return base


def load(key: str, content: object) -> Snapshot:
    return Snapshot.read(f"rep-{key}", f"task-{key}", "proj-1", "completed", content)


def test_old_version_report_stays_comparable_with_warning_only() -> None:
    old = load("a", stored("a", [finding(1), finding(2, column=0)]))
    new = load(
        "b",
        stored(
            "b",
            [finding(7, column=0), finding(8, severity="P1")],
            tool={"name": "CodeSentinel", "version": "0.2.5"},
            task={"id": "task-b", "status": "completed", "mode": "quality"},
            report_id="rep-b",
            task_id="task-b",
            summary={"total_findings": 2, "degraded": False},
        ),
    )
    changes, warnings = compare_snapshots(old, new)
    assert any("versions differ" in w for w in warnings)
    assert "Some analyzers were skipped or the analyzer inventory is empty." not in warnings
    assert [(c.kind, c.after.id if c.after else c.before.id) for c in changes] == [
        ("added", "f8"),
        ("added", "f7"),
        ("removed", "f1"),
        ("removed", "f2"),
    ]
    assert old.counts_only()["analyzers_run"] == 1


def test_same_site_changed_state_is_one_change_entry() -> None:
    base = load("a", stored("a"))
    target = load(
        "b",
        stored(
            "b",
            [finding(1, status="verified")],
            report_id="rep-b",
            task_id="task-b",
            task={"id": "task-b", "status": "completed"},
            summary={"total_findings": 1, "degraded": False},
        ),
    )
    changes, _ = compare_snapshots(base, target)
    assert [(c.kind, c.before.id, c.after.id) for c in changes] == [("changed", "f1", "f1")]


@pytest.mark.parametrize(
    "content",
    [
        None,
        "[]",
        json.dumps(stored("a")),
        [stored("a")],
        7,
        stored("a", summary={"total_findings": "1", "degraded": False}),
        stored("a", summary={"total_findings": 2, "degraded": False}),
        stored("a", summary={"total_findings": 1.0, "degraded": False}),
        stored("a", summary={"total_findings": 1, "degraded": 0}),
        stored("a", summary={"total_findings": 1}),
        stored("a", findings=[finding(1), finding(1)]),
        stored("a", findings=[finding(1), finding(1, line=2)]),
        stored("a", findings=[finding(1, id="")]),
        stored("a", findings=[finding(1, verified=1)]),
        stored("a", findings=[finding(1, severity="P9")]),
        stored("a", findings=[finding(1, location=None)]),
        stored("a", findings=[finding(1, location={"line": 1})]),
        stored("a", findings=[finding(1, location={"path": "pkg/mod.py", "line": 0})]),
        stored("a", findings=[finding(1, location={"path": "pkg/mod.py", "line": True})]),
        stored("a", findings=[finding(1, location={"path": "", "line": 1})]),
        stored("a", findings=[finding(1, location={"path": "m.py", "line": 1, "column": -1})]),
        stored("a", findings=[finding(1, location={"path": "m.py", "line": 1, "column": False})]),
        stored("a", analyzers=[{"name": "rules"}]),
        stored("a", analyzers=None),
        stored("a", task={"id": "task-b", "status": "completed"}),
        stored("a", project={"id": None}),
        stored("a", tool={"version": ""}),
    ],
)
def test_malformed_stored_snapshot_fails_closed_without_echo(content: object) -> None:
    with pytest.raises(ConflictError) as caught:
        load("a", content)
    assert "private" not in str(caught.value)
    assert "Incomplete or inconsistent" in str(caught.value)


def test_stored_task_and_project_identity_must_match_the_database_row() -> None:
    with pytest.raises(ConflictError, match="identity"):
        Snapshot.read("rep-other", "task-a", "proj-1", "completed", stored("a"))
    with pytest.raises(ConflictError, match="identity"):
        Snapshot.read("rep-a", "task-a", "proj-other", "completed", stored("a"))
    with pytest.raises(ConflictError, match="completed"):
        Snapshot.read("rep-a", "task-a", "proj-1", "failed", stored("a"))
    with pytest.raises(ConflictError, match="completed"):
        Snapshot.read(
            "rep-a",
            "task-a",
            "proj-1",
            "completed",
            stored("a", task={"id": "task-a", "status": "failed"}),
        )


def test_column_null_and_zero_are_distinct_locations() -> None:
    base = load(
        "a", stored("a", [finding(1, location={"path": "m.py", "line": 1, "column": None})])
    )
    target = load(
        "b",
        stored(
            "b",
            [finding(1, location={"path": "m.py", "line": 1, "column": 0})],
            report_id="rep-b",
            task_id="task-b",
            task={"id": "task-b", "status": "completed"},
            summary={"total_findings": 1, "degraded": False},
        ),
    )
    changes, _ = compare_snapshots(base, target)
    assert sorted(c.kind for c in changes) == ["added", "removed"]


def test_other_project_snapshot_is_rejected() -> None:
    base = load("a", stored("a"))
    target = Snapshot.read(
        "rep-b",
        "task-b",
        "proj-2",
        "completed",
        stored(
            "b",
            report_id="rep-b",
            task_id="task-b",
            task={"id": "task-b", "status": "completed"},
            project={"id": "proj-2"},
        ),
    )
    with pytest.raises(ConflictError, match="same project"):
        compare_snapshots(base, target)
