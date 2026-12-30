"""Private patch handoff. Only stored, matching evidence can authorize a download."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codesentinel.core.errors import ConflictError, ValidationError
from codesentinel.repair.patch import diff_files, diff_line_counts
from codesentinel.repair.policy import compare_tests, patch_allowed
from codesentinel.repair.receipt import RUN_FIELDS, patch_receipt
from codesentinel.services.private_file import write_new
from codesentinel.storage.models import RepairAttempt, TestExecution

_DIGEST = re.compile(r"[0-9a-f]{64}")
_COUNTS = ("passed", "failed", "errors", "skipped")
_REQUIRED = frozenset(
    {
        "diff_non_empty",
        "scope_limited",
        "size_within_limit",
        "no_test_modification",
        "tests_not_weakened",
        "no_dangerous_patterns",
        "change_is_real",
        "syntax_valid",
        "tests_not_failing",
    }
)


@dataclass(frozen=True)
class Handoff:
    reason: str
    sha256: str | None = None
    source_sha256: str | None = None
    baseline: dict[str, int] | None = None
    regression: dict[str, int] | None = None
    _payload: bytes = field(default=b"", repr=False)
    _root: str = field(default="", repr=False)

    def metadata(self) -> dict[str, Any]:
        """Explicit allowlist; never serialize the object itself."""
        return {
            "available": bool(self._payload),
            "reason": self.reason,
            "sha256": self.sha256,
            "source_sha256": self.source_sha256,
            "bytes": len(self._payload),
            "baseline": self.baseline,
            "regression": self.regression,
        }

    def require(self, expected: str | None = None) -> bytes:
        if expected is not None and not _DIGEST.fullmatch(expected):
            raise ValidationError("Expected a lowercase SHA-256 digest.")
        if not self._payload:
            raise ConflictError(self.reason)
        if expected is not None and self.sha256 != expected:
            raise ConflictError("Patch digest mismatch. Inspect the repair again.")
        return self._payload

    def save(self, path: Path, expected: str | None = None) -> None:
        write_new(path, self.require(expected), project_root=Path(self._root))


def _approved(review: Any) -> bool:
    if (
        not isinstance(review, dict)
        or review.get("verdict") != "approve"
        or review.get("reasons") != []
    ):
        return False
    checks = review.get("checks")
    return (
        isinstance(checks, dict)
        and _REQUIRED.issubset(checks)
        and all(v is True for v in checks.values())
    )


def _counts(test: TestExecution) -> dict[str, int]:
    return {k: getattr(test, k) for k in _COUNTS}


def _pair(a: RepairAttempt) -> tuple[dict[str, int], dict[str, int]] | None:
    if len(a.tests) != 2 or not isinstance(a.test_summary, dict):
        return None
    rows = {t.kind: t for t in a.tests}
    if set(rows) != {"baseline", "regression"}:
        return None
    before, after = rows["baseline"], rows["regression"]
    for t in (before, after):
        if (
            t.task_id != a.task_id
            or t.repair_attempt_id != a.id
            or type(t.exit_code) is not int
            or any(type(n) is not int or n < 0 for n in _counts(t).values())
            or not isinstance(t.command, list)
            or not t.command
            or not all(isinstance(arg, str) and arg for arg in t.command)
        ):
            return None
    if before.command != after.command or before.status not in ("passed", "failed"):
        return None
    if before.status == "passed":
        if before.exit_code != 0 or before.failed or before.errors:
            return None
    elif not (before.failed or before.errors) or before.exit_code not in range(1, 126):
        return None
    base, reg = a.test_summary.get("baseline"), a.test_summary.get("regression")
    if not isinstance(base, dict) or not isinstance(reg, dict):
        return None
    for row, summary in ((before, base), (after, a.test_summary.get("after"))):
        if not isinstance(summary, dict):
            return None
        for key in RUN_FIELDS:
            value = getattr(row, key)
            if type(summary.get(key)) is not type(value) or summary[key] != value:
                return None
    post = {**_counts(after), "status": after.status, "exit_code": after.exit_code}
    if (
        reg.get("ok") is not True
        or reg.get("status") != "passed"
        or compare_tests(base, post) != (True, "passed")
    ):
        return None
    return _counts(before), _counts(after)


def inspect_attempt(a: RepairAttempt, *, limit: int) -> Handoff:
    """Evaluate the original record, not a redacted serialization or the current checkout."""
    if a.status != "succeeded" or not a.finished_at or a.error is not None:
        return Handoff("Only a successful, finished repair can be exported.")
    f = a.finding
    if (
        not f
        or f.id != a.finding_id
        or f.task_id != a.task_id
        or not f.task
        or f.task.id != a.task_id
        or f.task.project_id != f.project_id
        or not f.task.project
        or f.task.project.id != f.project_id
        or not f.task.project.root_path
        or not Path(f.task.project.root_path).is_absolute()
        or f.task.status != "completed"
    ):
        return Handoff("This repair needs a matching completed audit.")
    if f.status != "verified" or f.verified is not True or f.model_proposed is not False:
        return Handoff("A fix without verified regression evidence cannot be exported.")
    if not _approved(a.review_json):
        return Handoff("Independent approval and all review checks are required.")
    if len(a.patches) != 1:
        return Handoff("Exactly one applied patch is required.")
    p = a.patches[0]
    if (
        p.applied is not True
        or p.finding_id != f.id
        or p.repair_attempt_id != a.id
        or p.format != "unified_diff"
        or p.files != [f.file_path]
    ):
        return Handoff("The patch does not match this repair.")
    evidence = p.validation_json
    if not isinstance(evidence, dict) or "receipt" not in evidence:
        return Handoff("No patch receipt. Run a new audit and repair with this version.")
    if not isinstance(f.validation_json, dict):
        return Handoff("Missing source snapshot.")
    source = f.validation_json.get("source_sha256")
    if not isinstance(source, str) or not _DIGEST.fullmatch(source):
        return Handoff("Missing source snapshot.")
    diff = p.content
    mismatch = Handoff("Patch bytes or source fingerprint do not match the stored receipt.")
    if (
        not isinstance(diff, str)
        or len(diff) > 256_000
        or not diff.endswith("\n")
        or "\r" in diff
        or "[REDACTED" in diff
        or not patch_allowed(diff, f.file_path, limit)
        or diff_files(diff) != [f.file_path]
        or diff_line_counts(diff) != (p.lines_added, p.lines_removed)
    ):
        return Handoff("Patch content or scope does not meet the current policy.")
    try:
        receipt = patch_receipt(a.id, f.validation_json, diff)
    except UnicodeError:
        return mismatch
    saved = evidence["receipt"]
    if saved != receipt or type(saved["version"]) is not int:
        return mismatch
    if evidence.get("applied") is True:
        # On-demand repair has a single apply phase, not a workflow checkpoint.
        if "applies" in evidence:
            return mismatch
    elif (
        not all(evidence.get(k) is True for k in ("applies", "scope_ok", "max_lines_ok"))
        or not isinstance(a.test_summary, dict)
        or a.test_summary.get("applied") is not True
        or a.test_summary.get("executed") is not True
        or a.test_summary.get("changed_files") != [f.file_path]
    ):
        return mismatch
    pair = _pair(a)
    if not pair:
        return Handoff("Matching baseline and passing regression runs are required.")
    return Handoff(
        "ready", receipt["sha256"], source, *pair, diff.encode("utf-8"), f.task.project.root_path
    )
