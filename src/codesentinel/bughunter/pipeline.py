"""Finding pipeline: evidence validation, deduplication and context-aware severity assessment."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from codesentinel.core.enums import (
    FindingCategory,
    Severity,
    ValidationMethod,
)
from codesentinel.core.models import FindingDraft
from codesentinel.core.redaction import redact
from codesentinel.discovery.structure import is_test_path
from codesentinel.scanner.walker import FileInventory

_SEVERITY_BY_RANK = [Severity.P0, Severity.P1, Severity.P2, Severity.P3, Severity.P4]

_SENSITIVE_PATH_HINTS = (
    "auth",
    "login",
    "password",
    "passwd",
    "crypto",
    "token",
    "session",
    "security",
    "admin",
)
_ENTRY_LAYER_HINTS = (
    "api/",
    "routes/",
    "routers/",
    "handlers/",
    "controllers/",
    "endpoints/",
    "views/",
)
_DOWNRANK_PATH_HINTS = (
    "migrations/",
    "vendor/",
    "third_party/",
    "generated/",
    "examples/",
    "docs/",
)


@dataclass
class ProcessedFinding:
    draft: FindingDraft
    verified: bool
    status: str  # "confirmed" | "detected"
    validation: dict[str, Any] = field(default_factory=dict)
    severity_rationale: str = ""
    sources: list[str] = field(default_factory=list)
    record_id: str | None = None  # preserve the winning row across validation and resume

    @property
    def confidence(self) -> float:
        return self.draft.confidence


@dataclass
class FindingsResult:
    findings: list[ProcessedFinding] = field(default_factory=list)
    rejected: list[dict[str, Any]] = field(default_factory=list)
    duplicates_removed: int = 0
    duplicates: list[dict[str, Any]] = field(default_factory=list)


def _norm(text: str) -> str:
    return " ".join(text.split())


def _shift(severity: Severity, delta: int) -> Severity:
    """delta > 0 raises severity (towards P0); delta < 0 lowers it (towards P4)."""
    idx = max(0, min(len(_SEVERITY_BY_RANK) - 1, severity.rank - delta))
    return _SEVERITY_BY_RANK[idx]


def validate_findings(
    drafts: list[FindingDraft], inventory: FileInventory, *, test_patterns: list[str] | None = None
) -> tuple[list[ProcessedFinding], list[dict[str, Any]]]:
    """Check every draft against the real file content; drop or flag unverifiable ones."""
    files = {f.rel_path: f for f in inventory.files}
    accepted: list[ProcessedFinding] = []
    rejected: list[dict[str, Any]] = []
    last_path: str | None = None
    lines: list[str] = []
    for draft in drafts:
        path = draft.location.path
        sf = files.get(path)
        if sf is None:
            rejected.append(
                {
                    "rule_id": draft.rule_id,
                    "path": path,
                    "line": draft.location.line,
                    "reason": "file not in inventory",
                }
            )
            continue
        if last_path != path:
            lines = sf.read_text().splitlines()
            last_path = path
        if not lines:
            rejected.append(
                {
                    "rule_id": draft.rule_id,
                    "path": path,
                    "line": draft.location.line,
                    "reason": "empty file",
                }
            )
            continue
        line_no = min(max(1, draft.location.line), len(lines))
        actual = lines[line_no - 1]
        clamped = draft.location.line != line_no
        if clamped:
            draft.location.line = line_no
        snippet_matches: bool | None = None
        if draft.snippet is not None:
            cited = _norm(draft.snippet)
            source = _norm(actual)
            snippet_matches = bool(cited and source and (cited in source or source in cited))
        method = draft.validation_method
        notes: list[str] = []
        if clamped:
            level = "line_adjusted"
            verified = False
            notes.append("out-of-range line adjusted for display only; recheck required")
        elif draft.model_proposed and method is not ValidationMethod.MODEL_REVIEW:
            level = "unverified"
            verified = False
            notes.append("model proposal cannot claim independent evidence")
        elif method in (ValidationMethod.STATIC_AST, ValidationMethod.STATIC_TOOL):
            level = "static_verified"
            verified = True
            if snippet_matches is False:
                level = "unverified"
                verified = False
                notes.append("snippet differs from current line content")
        elif method is ValidationMethod.STATIC_PATTERN:
            if snippet_matches is False:
                level = "unverified"
                verified = False
                notes.append("pattern snippet no longer matches the cited line")
            elif snippet_matches is None or any("pattern" in ev.data for ev in draft.evidence):
                level = "pattern_candidate"
                verified = False
                notes.append("text match only; intent and execution require review")
            else:
                level = "pattern_verified"
                verified = True
                notes.append("regex match confirmed against the cited source line")
        else:  # MODEL_REVIEW or UNVERIFIED
            if snippet_matches is False:
                level = "unverified"
                verified = False
                notes.append("model snippet does not match the cited line")
            else:
                level = "model_checked"
                verified = False
                notes.append(
                    "model proposal checked against file location; requires human confirmation"
                )
        if level == "unverified":
            rejected.append(
                {
                    "rule_id": draft.rule_id,
                    "path": path,
                    "line": line_no,
                    "reason": "; ".join(notes),
                }
            )
            continue
        draft.snippet = redact(actual.strip()[:300])
        draft.message = redact(draft.message)
        for ev in draft.evidence:
            if ev.snippet:
                ev.snippet = redact(ev.snippet)
        validation = {
            "level": level,
            "method": method.value,
            "notes": notes,
            "snippet_matches": snippet_matches,
            "line_count": len(lines),
            "source_sha256": sf.sha256,
            "source_bytes": sf.size,
            "checked_at": None,
        }
        accepted.append(
            ProcessedFinding(
                draft=draft,
                verified=verified,
                status="confirmed" if verified else "detected",
                validation=validation,
                sources=[draft.source],
            )
        )
    return accepted, rejected


def _tokens(text: str) -> set[str]:
    return {
        t for t in "".join(c.lower() if c.isalnum() else " " for c in text).split() if len(t) > 2
    }


def _similar(a: FindingDraft, b: FindingDraft) -> bool:
    if (
        a.model_proposed
        and b.model_proposed
        and a.location == b.location
        and _norm(a.title) == _norm(b.title)
        and _norm(a.message) == _norm(b.message)
    ):
        return True
    if a.location.path != b.location.path or a.category is not b.category:
        return False
    if a.location.line != b.location.line:
        return False
    if a.rule_id == b.rule_id:
        return a.location.column == b.location.column
    ta, tb = _tokens(a.title), _tokens(b.title)
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= 0.6


def deduplicate_findings(
    findings: list[ProcessedFinding],
) -> tuple[list[ProcessedFinding], list[dict[str, Any]]]:
    """Merge findings that describe the same problem, keeping the strongest evidence."""
    kept: list[ProcessedFinding] = []
    duplicates: list[dict[str, Any]] = []
    sites: dict[tuple[str, int], list[int]] = {}
    for item in findings:
        location = item.draft.location
        slots = sites.setdefault((location.path, location.line), [])
        slot = next((i for i in slots if _similar(kept[i].draft, item.draft)), None)
        if slot is None:
            slots.append(len(kept))
            kept.append(item)
            continue
        match = kept[slot]

        # Merge into the stronger finding (verified > confidence > severity).
        def strength(pf: ProcessedFinding) -> tuple[int, float, int]:
            return (1 if pf.verified else 0, pf.draft.confidence, -pf.draft.severity.rank)

        winner, loser = (match, item) if strength(match) >= strength(item) else (item, match)
        winner.draft.confidence = max(winner.draft.confidence, loser.draft.confidence)
        winner.draft.tags = sorted(
            set(winner.draft.tags) | set(loser.draft.tags) | {"deduplicated"}
        )
        winner.draft.evidence = [*winner.draft.evidence, *loser.draft.evidence][:10]
        winner.sources = sorted(set(winner.sources) | set(loser.sources))
        winner.verified = winner.verified or loser.verified
        if winner.status != "confirmed" and loser.verified:
            winner.status = "confirmed"
        if winner is not match:
            kept[slot] = winner
        duplicates.append(
            {
                "merged_rule_id": loser.draft.rule_id,
                "into_rule_id": winner.draft.rule_id,
                "path": winner.draft.location.path,
                "line": winner.draft.location.line,
                "sources": loser.sources,
            }
        )
    return kept, duplicates


def assess_severity(item: ProcessedFinding, *, test_patterns: list[str] | None = None) -> str:
    """Adjust severity by context and return a human-readable rationale."""
    draft = item.draft
    base = draft.severity
    reasons: list[str] = [f"rule base severity {base.value} ({base.label})"]
    delta = 0
    path = draft.location.path
    low = path.lower()

    if is_test_path(path, test_patterns):
        delta -= 1
        reasons.append("test file → downranked")
    if any(h in low for h in _DOWNRANK_PATH_HINTS):
        delta -= 1
        reasons.append("example/generated/migration path → downranked")
    if draft.category is FindingCategory.SECURITY and any(h in low for h in _SENSITIVE_PATH_HINTS):
        delta += 1
        reasons.append("security issue in sensitive module → upranked")
    if (
        draft.category is FindingCategory.SECURITY
        and draft.cwe in ("CWE-78", "CWE-89", "CWE-95", "CWE-502", "CWE-798")
        and any(h in low for h in _ENTRY_LAYER_HINTS)
    ):
        delta += 1
        reasons.append("injection-class issue in request-handling layer → upranked")
    if draft.model_proposed:
        delta = min(delta, 0)
        reasons.append("model-only finding is never upranked")
    if draft.confidence < 0.6:
        delta -= 1
        reasons.append("low confidence → downranked")
    new_severity = _shift(base, delta) if delta else base
    draft.severity = new_severity
    if new_severity is not base:
        reasons.append(f"final severity {new_severity.value} ({new_severity.label})")
    rationale = "; ".join(reasons)
    item.severity_rationale = rationale
    return rationale


def process_findings(
    drafts: list[FindingDraft], inventory: FileInventory, *, test_patterns: list[str] | None = None
) -> FindingsResult:
    """Full pipeline: validate → deduplicate → assess severity."""
    accepted, rejected = validate_findings(drafts, inventory, test_patterns=test_patterns)
    deduped, duplicates = deduplicate_findings(accepted)
    for item in deduped:
        assess_severity(item, test_patterns=test_patterns)
        item.validation["checked_at"] = None
    deduped.sort(
        key=lambda p: (
            p.draft.severity.rank,
            -p.draft.confidence,
            p.draft.location.path,
            p.draft.location.line,
        )
    )
    return FindingsResult(
        findings=deduped,
        rejected=rejected,
        duplicates_removed=len(duplicates),
        duplicates=duplicates,
    )
