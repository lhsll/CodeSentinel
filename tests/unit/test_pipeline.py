"""Finding pipeline tests: validation, deduplication and severity assessment."""

from __future__ import annotations

from pathlib import Path

from codesentinel.bughunter.pipeline import (
    ProcessedFinding,
    assess_severity,
    deduplicate_findings,
    process_findings,
    validate_findings,
)
from codesentinel.core.enums import FindingCategory, Severity, ValidationMethod
from codesentinel.core.models import CodeLocation, Evidence, FindingDraft
from codesentinel.scanner.walker import walk_project

SAMPLE = "def f(x):\n    if x == None:\n        return True\n    return False\n"


def make_inventory(tmp_path: Path, files: dict[str, str]):
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return walk_project(tmp_path)


def draft(**overrides) -> FindingDraft:
    base = {
        "rule_id": "CS-B003",
        "title": "Comparison to None with equality operator",
        "category": FindingCategory.BUG,
        "severity": Severity.P3,
        "confidence": 0.9,
        "location": CodeLocation(path="app.py", line=2),
        "message": "Use 'is None'",
        "snippet": "if x == None:",
        "evidence": [
            Evidence(kind="code", description="matched source line", snippet="if x == None:")
        ],
        "source": "rules:bughunter",
        "validation_method": ValidationMethod.STATIC_AST,
    }
    base.update(overrides)
    return FindingDraft(**base)


def test_validate_accepts_ast_finding_with_evidence(tmp_path):
    inv = make_inventory(tmp_path, {"app.py": SAMPLE})
    accepted, rejected = validate_findings([draft()], inv)
    assert len(accepted) == 1
    assert not rejected
    item = accepted[0]
    assert item.verified is True
    assert item.status == "confirmed"
    assert item.validation["level"] == "static_verified"
    assert item.draft.snippet == "if x == None:"


def test_validate_rejects_missing_and_empty_files(tmp_path):
    inv = make_inventory(tmp_path, {"app.py": SAMPLE, "empty.py": ""})
    accepted, rejected = validate_findings(
        [
            draft(location=CodeLocation(path="nope.py", line=1)),
            draft(location=CodeLocation(path="empty.py", line=1)),
        ],
        inv,
    )
    assert accepted == []
    assert {r["reason"] for r in rejected} == {"file not in inventory", "empty file"}


def test_validate_clamps_line_and_flags_snippet_mismatch(tmp_path):
    inv = make_inventory(tmp_path, {"app.py": SAMPLE})
    out_of_range = draft(location=CodeLocation(path="app.py", line=999), snippet="return False")
    accepted, _ = validate_findings([out_of_range], inv)
    assert accepted[0].draft.location.line == 4
    assert accepted[0].validation["snippet_matches"] is True

    stale_pattern = draft(
        rule_id="CS-S101",
        category=FindingCategory.SECURITY,
        severity=Severity.P1,
        validation_method=ValidationMethod.STATIC_PATTERN,
        snippet="API_KEY = 'sk-this-line-was-removed'",
        location=CodeLocation(path="app.py", line=2),
    )
    accepted, rejected = validate_findings([stale_pattern], inv)
    assert accepted == []
    assert rejected[0]["reason"].startswith("pattern snippet no longer matches")

    pattern_ok = draft(
        rule_id="CS-S101",
        category=FindingCategory.SECURITY,
        severity=Severity.P1,
        validation_method=ValidationMethod.STATIC_PATTERN,
        snippet="if x == None:",
        location=CodeLocation(path="app.py", line=2),
    )
    accepted, _ = validate_findings([pattern_ok], inv)
    assert accepted[0].verified is True
    assert accepted[0].validation["level"] == "pattern_verified"


def test_validate_model_finding_is_never_auto_verified(tmp_path):
    inv = make_inventory(tmp_path, {"app.py": SAMPLE})
    model = draft(
        rule_id="AI-BUG-001",
        validation_method=ValidationMethod.MODEL_REVIEW,
        model_proposed=True,
        confidence=0.6,
        source="bug_hunter",
    )
    accepted, _ = validate_findings([model], inv)
    assert accepted[0].verified is False
    assert accepted[0].status == "detected"
    assert accepted[0].validation["level"] == "model_checked"

    bad_model = model.model_copy(update={"snippet": "totally different line"})
    accepted, rejected = validate_findings([bad_model], inv)
    assert accepted == []
    assert "does not match" in rejected[0]["reason"]


def test_deduplicate_merges_same_and_similar_findings(tmp_path):
    inv = make_inventory(tmp_path, {"app.py": SAMPLE})
    a = draft(confidence=0.9)
    b = draft(
        rule_id="RUFF-E711",
        confidence=0.8,
        source="ruff",
        tags=["ruff"],
        evidence=[Evidence(kind="tool_output", description="ruff")],
    )
    c = draft(
        rule_id="CS-Q007",
        title="open() without explicit encoding",
        location=CodeLocation(path="app.py", line=2),
        message="different issue",
    )
    accepted, _ = validate_findings([a, b, c], inv)
    kept, dups = deduplicate_findings(accepted)
    assert len(kept) == 2
    assert len(dups) == 1
    winner = next(
        k for k in kept if k.draft.location.path == "app.py" and k.draft.rule_id == "CS-B003"
    )
    assert "deduplicated" in winner.draft.tags
    assert set(winner.sources) == {"rules:bughunter", "ruff"}
    assert len(winner.draft.evidence) >= 2


def test_deduplicate_keeps_verified_winner(tmp_path):
    inv = make_inventory(tmp_path, {"app.py": SAMPLE})
    model = draft(
        rule_id="AI-BUG-001",
        validation_method=ValidationMethod.MODEL_REVIEW,
        model_proposed=True,
        confidence=0.75,
        source="bug_hunter",
    )
    static = draft(confidence=0.9)
    accepted, _ = validate_findings([model, static], inv)
    kept, _dups = deduplicate_findings(accepted)
    assert len(kept) == 1
    assert kept[0].draft.rule_id == "CS-B003"
    assert kept[0].verified is True


def test_severity_context_adjustments():
    base = ProcessedFinding(draft=draft(severity=Severity.P2), verified=True, status="confirmed")
    assess_severity(base, test_patterns=["tests/**"])
    assert base.draft.severity is Severity.P2  # not in a test path

    test_file = ProcessedFinding(
        draft=draft(severity=Severity.P2, location=CodeLocation(path="tests/test_app.py", line=1)),
        verified=True,
        status="confirmed",
    )
    assess_severity(test_file)
    assert test_file.draft.severity is Severity.P3
    assert "test file" in test_file.severity_rationale

    auth_security = ProcessedFinding(
        draft=draft(
            rule_id="CS-S003",
            category=FindingCategory.SECURITY,
            severity=Severity.P1,
            cwe="CWE-89",
            location=CodeLocation(path="api/auth/login.py", line=10),
        ),
        verified=True,
        status="confirmed",
    )
    assess_severity(auth_security)
    assert auth_security.draft.severity is Severity.P0

    model_finding = ProcessedFinding(
        draft=draft(
            rule_id="AI-SEC-001",
            category=FindingCategory.SECURITY,
            severity=Severity.P2,
            model_proposed=True,
            location=CodeLocation(path="api/auth/login.py", line=10),
        ),
        verified=False,
        status="detected",
    )
    assess_severity(model_finding)
    assert model_finding.draft.severity is Severity.P2
    assert "never upranked" in model_finding.severity_rationale

    low_conf = ProcessedFinding(
        draft=draft(severity=Severity.P2, confidence=0.4), verified=False, status="detected"
    )
    assess_severity(low_conf)
    assert low_conf.draft.severity is Severity.P3

    example_path = ProcessedFinding(
        draft=draft(severity=Severity.P2, location=CodeLocation(path="examples/demo.py", line=1)),
        verified=True,
        status="confirmed",
    )
    assess_severity(example_path)
    assert example_path.draft.severity is Severity.P3

    floor = ProcessedFinding(
        draft=draft(
            severity=Severity.P4,
            location=CodeLocation(path="tests/test_x.py", line=1),
            confidence=0.5,
        ),
        verified=False,
        status="detected",
    )
    assess_severity(floor)
    assert floor.draft.severity is Severity.P4  # clamped at P4


def test_process_findings_sorts_by_severity(tmp_path):
    inv = make_inventory(tmp_path, {"app.py": SAMPLE, "web/a.js": "el.innerHTML = x\n"})
    drafts = [
        draft(
            rule_id="CS-Q007",
            severity=Severity.P3,
            title="open() without explicit encoding",
            message="x",
            snippet=None,
        ),
        draft(
            rule_id="CS-S102",
            category=FindingCategory.SECURITY,
            severity=Severity.P2,
            validation_method=ValidationMethod.STATIC_PATTERN,
            location=CodeLocation(path="web/a.js", line=1),
            snippet="el.innerHTML = x",
            title="Unsafe HTML sink (XSS)",
            message="xss",
        ),
    ]
    result = process_findings(drafts, inv)
    assert [f.draft.severity for f in result.findings] == sorted(
        f.draft.severity for f in result.findings
    )
    assert result.findings[0].draft.rule_id == "CS-S102"
    assert result.rejected == []
