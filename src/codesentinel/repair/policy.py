"""Shared gates for staged and on-demand repairs. Only plain single-source edits."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from codesentinel.core.redaction import redact
from codesentinel.discovery.structure import is_test_path


def eligible(name: str) -> bool:
    return bool(
        re.fullmatch(r"[\w./-]+\.(?:py|js|ts|jsx|tsx|java|go|rs)", name)
        and not name.startswith("/")
        and not any(part.startswith(".") or not part for part in name.split("/"))
        and not is_test_path(name)
        and Path(name).name not in {"setup.py", "build.rs"}
    )


def patch_allowed(diff: str, name: str, limit: int) -> bool:
    if not eligible(name) or redact(diff) != diff or "\x00" in diff or len(diff) > 256_000:
        return False
    lines = diff.splitlines()
    if lines and lines[0] == f"diff --git a/{name} b/{name}":
        lines.pop(0)
        if lines and re.fullmatch(r"index [a-f0-9]+\.\.[a-f0-9]+(?: 100644)?", lines[0]):
            lines.pop(0)
    if (
        lines[:2] != [f"--- a/{name}", f"+++ b/{name}"]
        or len(lines) < 4
        or not lines[2].startswith("@@ ")
    ):
        return False
    changed = 0
    for line in lines[2:]:
        if line.startswith(("+++ ", "--- ")):
            return False
        if line.startswith(("-", "+")):
            changed += 1
        elif not line.startswith(("@@ ", " ", "\\ No newline at end of file")):
            return False
    return 0 < changed <= limit


def compare_tests(baseline: dict[str, Any] | None, after: dict[str, Any]) -> tuple[bool, str]:
    status = after.get("status")
    if status == "no_tests" and (not baseline or baseline.get("status") == "no_tests"):
        return True, "no_tests"
    if not baseline or baseline.get("status") not in {"passed", "failed"}:
        return False, "failed"
    previous = sum(int(baseline.get(k, 0)) for k in ("passed", "failed", "errors"))
    if (
        status == "passed"
        and after.get("exit_code", 0) == 0
        and not after.get("errors")
        and not after.get("failed")
        and int(after.get("passed", 0)) >= previous > 0
    ):
        return True, "passed"
    return False, "failed"
