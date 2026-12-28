"""Functional contract tests for unified-diff normalisation and application.

Every patch in these tests is a hand-made snippet applied to disposable files under
``tmp_path``; nothing touches a real repository history or user checkout.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from codesentinel.core.errors import PatchError
from codesentinel.repair import patch as patch_module
from codesentinel.repair.patch import (
    _git_env,
    apply_patch,
    check_patch,
    diff_files,
    diff_line_counts,
    make_unified_diff,
    normalize_diff,
    patch_stats,
)

NEW_FILE_DIFF = (
    "diff --git a/new.py b/new.py\n"
    "new file mode 100644\n"
    "--- /dev/null\n"
    "+++ b/new.py\n"
    "@@ -0,0 +1 @@\n"
    "+created = True\n"
)
DELETE_FILE_DIFF = (
    "diff --git a/app.py b/app.py\n"
    "deleted file mode 100644\n"
    "--- a/app.py\n"
    "+++ /dev/null\n"
    "@@ -1,2 +0,0 @@\n"
    "-x = 1\n"
    "-y = 2\n"
)


def _workdir(tmp_path: Path, files: dict[str, str]) -> Path:
    workdir = tmp_path / "work"
    workdir.mkdir()
    for rel, content in files.items():
        target = workdir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="")
    return workdir


# --------------------------------------------------------------------------- diff creation


def test_make_unified_diff_marks_missing_trailing_newline(tmp_path: Path) -> None:
    old_text = "x = 1"
    new_text = "x = 1\ny = 2\n"

    diff = make_unified_diff("app.py", old_text, new_text)

    assert diff.startswith("--- a/app.py\n+++ b/app.py\n@@ ")
    assert "\\ No newline at end of file\n" in diff

    workdir = _workdir(tmp_path, {"app.py": old_text})
    ok, message = apply_patch(workdir, diff)

    assert ok is True
    assert message == "applied"
    assert (workdir / "app.py").read_text(encoding="utf-8") == new_text


def test_make_unified_diff_of_identical_text_is_empty() -> None:
    diff = make_unified_diff("app.py", "x = 1\n", "x = 1\n")

    assert diff == ""
    assert diff_files(diff) == []
    assert diff_line_counts(diff) == (0, 0)
    assert patch_stats(diff) == {"files": [], "lines_added": 0, "lines_removed": 0}


def test_diff_files_strips_git_prefix_and_skips_dev_null() -> None:
    diff = (
        "--- /dev/null\n"
        "+++ b/pkg/mod.py\n"
        "--- a/old.py\n"
        "+++ /dev/null\n"
        "--- plain.py\n"
        "+++ renamed.py\n"
        "--- a/extra.py\n"
        "+++ b/extra.py\n"
    )

    assert diff_files(diff) == ["pkg/mod.py", "renamed.py", "extra.py"]


def test_diff_line_counts_ignores_file_headers() -> None:
    diff = "--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n context\n-old\n+new\n+more\n"

    assert diff_line_counts(diff) == (2, 1)


def test_patch_stats_reports_files_and_line_totals() -> None:
    diff = NEW_FILE_DIFF + "--- a/app.py\n+++ b/app.py\n@@ -1 +1,2 @@\n-x = 1\n+x = 1\n+y = 2\n"

    assert patch_stats(diff) == {
        "files": ["new.py", "app.py"],
        "lines_added": 3,
        "lines_removed": 1,
    }


# --------------------------------------------------------------------------- normalisation


def test_normalize_diff_unwraps_code_fence_and_prose(tmp_path: Path) -> None:
    raw = (
        "Sure, here is the fix:\n"
        "```diff\n"
        "--- app.py\n"
        "+++ app.py\n"
        "@@ -1 +1 @@\n"
        "-x = 1\n"
        "+x = 2\n"
        "```\n"
    )

    normalized = normalize_diff(raw, "app.py")

    assert normalized == "--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
    workdir = _workdir(tmp_path, {"app.py": "x = 1\n"})
    assert apply_patch(workdir, normalized)[0] is True
    assert (workdir / "app.py").read_text(encoding="utf-8") == "x = 2\n"


def test_normalize_diff_accepts_untagged_fence_and_crlf() -> None:
    raw = "```\r\n--- a/app.py\r\n+++ b/app.py\r\n@@ -1 +1 @@\r\n-x = 1\r\n+x = 2\r\n```\r\n"

    normalized = normalize_diff(raw, "app.py")

    assert "\r" not in normalized
    assert normalized == "--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"


def test_normalize_diff_trims_leading_prose_without_fence() -> None:
    raw = "prose before the patch\n--- app.py\n+++ b/app.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"

    normalized = normalize_diff(raw, "app.py")

    assert normalized.startswith("--- a/app.py\n+++ b/app.py\n")
    assert "prose" not in normalized


def test_normalize_diff_keeps_text_without_headers_untouched() -> None:
    assert normalize_diff("this is not a diff at all", "app.py") == "this is not a diff at all"
    assert normalize_diff("", "app.py") == ""


def test_normalize_diff_keeps_git_prefixes_and_drops_timestamps() -> None:
    raw = (
        "diff --git a/app.py b/app.py\n"
        "--- app.py\t2024-01-01 00:00:00 +0000\n"
        "+++ b/app.py\t2024-01-02 00:00:00 +0000\n"
        "@@ -1 +1 @@\n"
        "-x = 1\n"
        "+x = 2\n"
    )

    normalized = normalize_diff(raw, "app.py")

    # Rewritten headers lose their timestamp column; headers that already carry a git
    # prefix are passed through verbatim (timestamp included).
    assert normalized == (
        "diff --git a/app.py b/app.py\n"
        "--- a/app.py\n"
        "+++ b/app.py\t2024-01-02 00:00:00 +0000\n"
        "@@ -1 +1 @@\n"
        "-x = 1\n"
        "+x = 2\n"
    )


def test_normalize_diff_preserves_dev_null_for_new_file(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path, {})
    normalized = normalize_diff(NEW_FILE_DIFF, "new.py")

    assert check_patch(workdir, normalized)[0] is True


def test_normalize_diff_preserves_dev_null_for_deleted_file(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path, {"app.py": "x = 1\ny = 2\n"})
    normalized = normalize_diff(DELETE_FILE_DIFF, "app.py")

    assert check_patch(workdir, normalized)[0] is True


def test_normalize_diff_keeps_dev_null_marker(tmp_path: Path) -> None:
    """Do not double-prefix file markers."""

    assert normalize_diff(NEW_FILE_DIFF, "new.py").splitlines()[2] == "--- /dev/null"
    assert normalize_diff(DELETE_FILE_DIFF, "app.py").splitlines()[3] == "+++ /dev/null"
    # The unmodified diff is perfectly applicable, which isolates the defect to normalisation.
    workdir = _workdir(tmp_path, {"app.py": "x = 1\ny = 2\n"})
    assert check_patch(workdir, DELETE_FILE_DIFF)[0] is True


# --------------------------------------------------------------------------- git apply checks


def test_git_env_is_hermetic() -> None:
    env = _git_env()

    assert set(env) == {"PATH", "HOME", "LANG", "GIT_CONFIG_NOSYSTEM"}
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["LANG"] == "C.UTF-8"


def test_check_patch_reports_empty_patch(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path, {"app.py": "x = 1\n"})

    assert check_patch(workdir, "") == (False, "empty patch")
    assert check_patch(workdir, " \n\t\n") == (False, "empty patch")


def test_check_patch_accepts_applicable_diff(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path, {"app.py": "x = 1\ny = 2\n"})
    diff = make_unified_diff("app.py", "x = 1\ny = 2\n", "x = 1\ny = 3\n")

    ok, message = check_patch(workdir, diff)

    assert ok is True
    assert message == ""
    # A check must not modify the file.
    assert (workdir / "app.py").read_text(encoding="utf-8") == "x = 1\ny = 2\n"


def test_check_patch_rejects_stale_context(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path, {"app.py": "x = 10\ny = 2\n"})
    stale = make_unified_diff("app.py", "x = 1\ny = 2\n", "x = 1\ny = 3\n")

    ok, message = check_patch(workdir, stale)

    assert ok is False
    assert "patch does not apply" in message
    assert (workdir / "app.py").read_text(encoding="utf-8") == "x = 10\ny = 2\n"


def test_check_patch_rejects_missing_target_file(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path, {"app.py": "x = 1\n"})
    diff = make_unified_diff("ghost.py", "x = 1\n", "x = 2\n")

    ok, message = check_patch(workdir, diff)

    assert ok is False
    assert message != ""
    assert not (workdir / "ghost.py").exists()


def test_apply_patch_refuses_stale_patch_and_keeps_file(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path, {"app.py": "x = 10\ny = 2\n"})
    stale = make_unified_diff("app.py", "x = 1\ny = 2\n", "x = 1\ny = 3\n")

    ok, message = apply_patch(workdir, stale)

    assert ok is False
    assert "patch does not apply" in message
    assert (workdir / "app.py").read_text(encoding="utf-8") == "x = 10\ny = 2\n"


def test_apply_patch_reports_failure_when_apply_step_breaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workdir = _workdir(tmp_path, {"app.py": "x = 10\ny = 2\n"})
    stale = make_unified_diff("app.py", "x = 1\ny = 2\n", "x = 1\ny = 3\n")
    # Force the optimistic path: the pre-check reports success but git apply still fails.
    monkeypatch.setattr(patch_module, "check_patch", lambda workdir, diff: (True, ""))

    ok, message = apply_patch(workdir, stale)

    assert ok is False
    assert "patch does not apply" in message
    assert (workdir / "app.py").read_text(encoding="utf-8") == "x = 10\ny = 2\n"


def test_git_apply_timeout_raises_patch_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workdir = _workdir(tmp_path, {"app.py": "x = 1\n"})

    def timing_out(*args: object, **kwargs: object) -> object:
        raise subprocess.TimeoutExpired(cmd="git apply", timeout=60)

    monkeypatch.setattr(patch_module.subprocess, "run", timing_out)
    diff = make_unified_diff("app.py", "x = 1\n", "x = 2\n")

    with pytest.raises(PatchError, match="git apply timed out"):
        check_patch(workdir, diff)
