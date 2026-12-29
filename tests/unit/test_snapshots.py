"""Snapshot contracts independent of scanners, live finding state and the OS."""

import json

import pytest

from codesentinel.core.enums import Severity
from codesentinel.core.errors import ConflictError, ValidationError
from codesentinel.reporting.snapshots import Snapshot, compare_snapshots
from codesentinel.services.report_service import ReportService


def hit(num, line=1, column=None, path="lib/file.py", **fields):
    return {
        "id": str(num),
        "rule_id": "test:rule",
        "category": "bug",
        "severity": "P3",
        "status": "confirmed",
        "verified": True,
        "title": "private title",
        "location": {"path": path, "line": line, "column": column},
        "snippet": "private code",
        "history": [{"user": "private name"}],
        **fields,
    }


def report(key, entries, degraded=False, version="0.2.0"):
    return {
        "task_id": key,
        "task": {"id": key, "status": "completed"},
        "report_id": "r" + key,
        "tool": {"version": version},
        "project": {"id": "p", "root_path": "private path"},
        "summary": {
            "total_findings": len(entries),
            "degraded": degraded,
            "notes": ["private note"],
            "by_severity": {"private-key": 30},
            "by_status": {"verified": 55},
        },
        "analyzers": [{"name": "private tool", "ran": True}],
        "findings": entries,
        "generated_at": "private date",
        "repairs": [{"patch": "private patch"}],
    }


def read(key, data):
    return Snapshot.read("r" + key, key, "p", "completed", data)


def test_reordered_duplicates_nearby_and_title_only():
    old = read(
        "a", report("a", [hit(1, column=0), hit(2), hit(3, 2), hit(4, rule_id="test:rule:x")])
    )
    new = read(
        "b",
        report(
            "b",
            [hit(6, 3), hit(8, title="different"), hit(9, column=0), hit(10, category="quality")],
        ),
    )
    items, notes = compare_snapshots(old, new)
    assert [
        (i.kind, i.before.id if i.before else None, i.after.id if i.after else None) for i in items
    ] == [
        ("added", None, "10"),
        ("added", None, "6"),
        ("removed", "4", None),
        ("removed", "3", None),
        ("unchanged", "2", "8"),
        ("unchanged", "1", "9"),
    ]
    assert len(notes) == 1
    assert "private code" not in json.dumps([item.model_dump(mode="json") for item in items])


@pytest.mark.parametrize(
    "change", [{"severity": "P0"}, {"status": "verified"}, {"verified": False}]
)
def test_changes_are_not_additions(change):
    old = read("a", report("a", [hit(1)]))
    new = read("b", report("b", [hit(2, **change)]))
    items, _ = compare_snapshots(old, new)
    assert [i.kind for i in items] == ["changed"]
    assert items[0].after.id == "2"


def test_degraded_cross_version_skipped_analyzers_and_no_findings():
    a = report("a", [], True, "0.1.0")
    a["analyzers"][0]["ran"] = False
    items, warnings = compare_snapshots(read("a", a), read("b", report("b", [])))
    assert items == []
    assert len(warnings) == 5
    assert "private" not in str(warnings)
    assert "degraded" in " ".join(warnings)


def test_counts_are_recomputed_from_hits_not_report_summary():
    snap = read(
        "before", report("before", [hit(1), hit(2, 2, status="fixed", verified=False)], True)
    )
    assert snap.counts_only() == {
        "total_findings": 2,
        "by_severity": {"P0": 0, "P1": 0, "P2": 0, "P3": 2, "P4": 0},
        "by_status": {
            "confirmed": 1,
            "fixed": 1,
            "verified": 0,
            "detected": 0,
            "unresolved": 0,
            "fix_planned": 0,
            "suppressed": 0,
            "failed": 0,
        },
        "evidence_matched": 1,
        "degraded_reports": 1,
        "analyzers_run": 1,
        "analyzers_skipped": 0,
    }


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "private-status"},
        {"column": False},
        {"line": 0},
        {"path": ""},
        {"verified": 1},
        {"severity": "P5"},
        {"category": "invalid"},
        {"severity": None},
        {"location": {}},
    ],
)
def test_unknown_or_malformed_fields_fail_closed(fields):
    with pytest.raises(ConflictError, match="inconsistent") as exc:
        read("a", report("a", [hit(1, **fields)]))
    assert "private" not in str(exc.value)


def test_ambiguous_sites_and_identity_checks():
    with pytest.raises(ConflictError, match="Ambiguous"):
        read("a", report("a", [hit(1), hit(2)])).by_site()
    with pytest.raises(ConflictError, match="inconsistent"):
        read("a", report("a", [hit(1), hit(1, 2)]))
    with pytest.raises(ConflictError, match="identity"):
        read("a", report("b", []))
    a = read("a", report("a", []))
    with pytest.raises(ConflictError, match="different"):
        compare_snapshots(a, a)


@pytest.mark.parametrize("threshold", list(Severity))
@pytest.mark.parametrize("new", list(Severity))
def test_thresholds(threshold, new):
    counts = {s.value: int(s == new) for s in Severity}
    delta = {"added_by_severity": counts, "items": []}
    assert ReportService.exceeds_threshold(delta, threshold) == (new.value <= threshold.value)


def test_paging_over_full_inventory(container, monkeypatch):
    a = read("a", report("a", []))
    b = read("b", report("b", [hit(i, line=i, path="long.py") for i in range(205, 0, -1)]))
    monkeypatch.setattr(container.reports, "_read", lambda *args, **kw: (a, b))
    for page, n in enumerate([100, 100, 5, 0], start=1):
        result = container.reports.compare("b", "a", page=page, page_size=100)
        assert result["total"] == 205
        assert result["pages"] == 3
        assert len(result["items"]) == n
        if n:
            assert result["items"][0]["after"]["line"] == (page - 1) * 100 + 1
    with pytest.raises(ValidationError):
        container.reports.compare("b", "a", page_size=101)
