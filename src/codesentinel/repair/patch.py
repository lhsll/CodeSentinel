"""Unified diff generation, normalisation and safe application via ``git apply``."""

from __future__ import annotations

import difflib
import os
import re
import subprocess
from pathlib import Path

from codesentinel.core.errors import PatchError
from codesentinel.core.redaction import redact

_FENCE = re.compile(r"```(?:diff|patch)?\s*\n(.*?)```", re.S)
_HEADER = re.compile(r"^(---|\+\+\+)\s+(\S+)", re.M)


def make_unified_diff(rel_path: str, old_text: str, new_text: str) -> str:
    """Create a git-style unified diff for one file (handles missing trailing newlines)."""
    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    raw = difflib.unified_diff(
        old_lines, new_lines, fromfile=f"a/{rel_path}", tofile=f"b/{rel_path}", n=3
    )
    out: list[str] = []
    for line in raw:
        if line.endswith("\n"):
            out.append(line)
        else:
            out.append(line + "\n")
            out.append("\\ No newline at end of file\n")
    return "".join(out)


def normalize_diff(diff: str, file_path: str) -> str:
    """Clean a model-produced diff: strip fences and normalise a/ b/ prefixes."""
    text = diff.replace("\r\n", "\n").strip("\n")
    m = _FENCE.search(text)
    if m:
        text = m.group(1).strip("\n")
    if not text.startswith(("diff --git", "--- ")):
        start = text.find("--- ")
        if start == -1:
            return text
        text = text[start:]
    lines = text.splitlines()
    out: list[str] = []
    for line in lines:
        if line in ("--- /dev/null", "+++ /dev/null"):
            out.append(line)
            continue
        if line.startswith("--- ") and not line.startswith("--- a/"):
            path = line[4:].strip().split("\t")[0]
            path = path[2:] if path.startswith(("a/", "b/")) else path
            line = f"--- a/{path}"
        elif line.startswith("+++ ") and not line.startswith("+++ b/"):
            path = line[4:].strip().split("\t")[0]
            path = path[2:] if path.startswith(("a/", "b/")) else path
            line = f"+++ b/{path}"
        out.append(line)
    normalized = "\n".join(out)
    if normalized and not normalized.endswith("\n"):
        normalized += "\n"
    return normalized


def diff_files(diff: str) -> list[str]:
    files: list[str] = []
    for m in _HEADER.finditer(diff):
        kind, path = m.group(1), m.group(2)
        if kind == "+++":
            clean = path[2:] if path.startswith("b/") else path
            if clean != "/dev/null":
                files.append(clean)
    return files


def diff_line_counts(diff: str) -> tuple[int, int]:
    added = removed = 0
    for line in diff.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return added, removed


def _git_env() -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    return env


def _run_git_apply(workdir: Path, diff: str, *, check: bool) -> subprocess.CompletedProcess[str]:
    args = ["git", "apply", "--whitespace=nowarn"]
    if check:
        args.append("--check")
    args.append("-")
    try:
        return subprocess.run(
            args,
            input=diff,
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=60,
            env=_git_env(),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise PatchError("git apply timed out") from exc


def check_patch(workdir: Path, diff: str) -> tuple[bool, str]:
    if not diff.strip():
        return False, "empty patch"
    proc = _run_git_apply(workdir, diff, check=True)
    return proc.returncode == 0, redact((proc.stderr or proc.stdout).strip())[:500]


def apply_patch(workdir: Path, diff: str) -> tuple[bool, str]:
    ok, message = check_patch(workdir, diff)
    if not ok:
        return False, message
    proc = _run_git_apply(workdir, diff, check=False)
    if proc.returncode != 0:
        return False, redact((proc.stderr or proc.stdout).strip())[:500]
    return True, "applied"


def patch_stats(diff: str) -> dict[str, object]:
    added, removed = diff_line_counts(diff)
    return {"files": diff_files(diff), "lines_added": added, "lines_removed": removed}
