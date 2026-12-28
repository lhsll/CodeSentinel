"""Functional contract tests for isolated repair worktrees.

These tests build throw-away repositories under ``tmp_path`` only. They pin the two
isolation guarantees of the worktree manager:

* the source checkout (including its ``.git`` directory, hooks, config and object store)
  is never executed, written to or registered as the host of a worktree, and
* the worktree content is a faithful snapshot of the user's working directory
  (uncommitted edits, deletions and untracked files preserved; symbolic links, special
  files and secret-looking files skipped) living in a private repository.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

import pytest

from codesentinel.core import gitinfo
from codesentinel.core.errors import GitError, SandboxError
from codesentinel.repair import worktree as worktree_module
from codesentinel.repair.worktree import (
    MAX_DIRTY_FILES,
    Worktree,
    WorktreeManager,
    _dirty_paths,
    _git,
    _is_git_repo,
    worktree_changed_files,
)

GIT_ENV = {
    "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
    "HOME": os.environ.get("HOME", tempfile.gettempdir()),
    "LANG": "C.UTF-8",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "CodeSentinel Tests",
    "GIT_AUTHOR_EMAIL": "tests@local",
    "GIT_COMMITTER_NAME": "CodeSentinel Tests",
    "GIT_COMMITTER_EMAIL": "tests@local",
}

APP_V1 = (
    "def greet(name):\n    if name == None:\n        return 'hello'\n    return 'hello ' + name\n"
)
APP_V2 = "def greet(name):\n    if name == None:\n        return 'hi'\n    return 'hi ' + name\n"
SNAPSHOT_NOTE = (
    "working tree snapshot committed in a private repository; source repository was not touched"
)
SHADOW_NOTE = "project is not a git repository; using a shadow copy worktree"


def _git_ok(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        env=GIT_ENV,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc


def _make_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "app.py").write_text(APP_V1, encoding="utf-8")
    _git_ok(root, "init", "-q")
    _git_ok(root, "add", "-A")
    _git_ok(root, "commit", "-qm", "initial")
    return root


def _dirty_repo(root: Path) -> Path:
    """Repository with an uncommitted edit, an untracked file and a deleted file."""

    _make_repo(root)
    (root / "notes.txt").write_text("committed notes\n", encoding="utf-8")
    (root / "obsolete.txt").write_text("to be deleted\n", encoding="utf-8")
    _git_ok(root, "add", "-A")
    _git_ok(root, "commit", "-qm", "add notes")
    # Uncommitted user work that must survive every manager operation untouched.
    (root / "app.py").write_text(APP_V2, encoding="utf-8")
    (root / "scratch.txt").write_text("untracked draft\n", encoding="utf-8")
    (root / "obsolete.txt").unlink()
    return root


def _status(root: Path) -> str:
    return _git_ok(root, "status", "--porcelain").stdout


def _plain_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    (root / "pkg").mkdir()
    (root / "pkg" / "mod.py").write_text("y = 2\n", encoding="utf-8")
    return root


def _fingerprint(path: Path) -> dict[str, str]:
    """Map every file below ``path`` to a digest of its content."""

    digests: dict[str, str] = {}
    if not path.exists():
        return digests
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames.sort()
        for name in sorted(filenames):
            entry = Path(dirpath) / name
            rel = entry.relative_to(path).as_posix()
            try:
                data = entry.read_bytes()
            except OSError:
                data = b"<unreadable>"
            digests[rel] = hashlib.sha256(data).hexdigest()
    return digests


def _record_git_calls(
    monkeypatch: pytest.MonkeyPatch, *, fail: Callable[[list[str]], bool] | None = None
) -> list[tuple[list[str], Path]]:
    """Wrap ``worktree._git`` to record (args, cwd) and optionally fail selected calls."""

    calls: list[tuple[list[str], Path]] = []
    real = worktree_module._git

    def wrapper(
        args: list[str], cwd: Path, *, check: bool = True, timeout: float = 60.0
    ) -> subprocess.CompletedProcess[str]:
        calls.append((list(args), Path(cwd)))
        if fail is not None and fail(list(args)):
            return subprocess.CompletedProcess(args, 1, "", "simulated git failure")
        return real(args, cwd, check=check, timeout=timeout)

    monkeypatch.setattr(worktree_module, "_git", wrapper)
    return calls


def _hostile_config(root: Path, marker: Path) -> None:
    """Plant config/hooks/filters that would run commands if git trusted ``root``."""

    with (root / ".git" / "config").open("a", encoding="utf-8") as handle:
        handle.write(
            "[core]\n"
            f"\tfsmonitor = touch {marker}-fsmonitor\n"
            '[filter "evil"]\n'
            f"\tclean = touch {marker}-filter\n"
            f"\tsmudge = touch {marker}-filter\n"
            "[alias]\n"
            f"\tstatus = !touch {marker}-alias\n"
        )
    hooks = root / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    for name in ("post-checkout", "post-commit", "pre-commit", "post-index-change"):
        hook = hooks / name
        hook.write_text(f"#!/bin/sh\ntouch {marker}-hook-{name}\n", encoding="utf-8")
        hook.chmod(0o755)
    (root / ".gitattributes").write_text("* filter=evil\n", encoding="utf-8")


def _assert_no_git_touched_source(calls: list[tuple[list[str], Path]], root: Path) -> None:
    """Every recorded git invocation must target a directory other than the source."""

    for args, cwd in calls:
        assert cwd.resolve() != root.resolve(), f"git ran inside the source repo: {args}"
        assert not any(str(root) in arg for arg in args), f"git args reference source: {args}"


# --------------------------------------------------------------------------- snapshot


def test_git_worktree_preserves_user_uncommitted_work(tmp_path: Path) -> None:
    root = _dirty_repo(tmp_path / "proj")
    source_git = _fingerprint(root / ".git")
    before = {
        "app": (root / "app.py").read_bytes(),
        "scratch": (root / "scratch.txt").read_bytes(),
        "status": _status(root),
        "head": _git_ok(root, "rev-parse", "HEAD").stdout.strip(),
    }

    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(root, "task-1", "repair-1")

    assert wt.is_git_worktree is True
    assert wt.path == tmp_path / "wt" / "task-1-repair-1"
    assert wt.project_root == root.resolve()
    # The snapshot mirrors the working tree: edits and untracked files are present,
    # files the user deleted stay deleted.
    assert (wt.path / "app.py").read_text(encoding="utf-8") == APP_V2
    assert (wt.path / "scratch.txt").read_text(encoding="utf-8") == "untracked draft\n"
    assert not (wt.path / "obsolete.txt").exists()
    assert (wt.path / "notes.txt").read_text(encoding="utf-8") == "committed notes\n"
    assert sorted(wt.dirty_files_copied) == ["app.py", "scratch.txt"]
    assert wt.notes == [
        SNAPSHOT_NOTE,
        "copied 2 uncommitted file(s) into the isolated worktree",
    ]
    assert wt.baseline_commit is not None
    assert len(wt.baseline_commit) == 40
    assert wt.baseline_commit == _git_ok(wt.path, "rev-parse", "HEAD").stdout.strip()

    # The worktree belongs to a private repository owned by the manager.
    assert wt.repo_dir is not None
    assert wt.repo_dir.parent == tmp_path / "wt"
    pointer = (wt.path / ".git").read_text(encoding="utf-8")
    assert pointer.startswith("gitdir: ")
    assert str(wt.repo_dir) in pointer
    assert str(root) not in pointer

    # The user's own checkout is byte-for-byte unchanged, including its git metadata.
    assert (root / "app.py").read_bytes() == before["app"]
    assert (root / "scratch.txt").read_bytes() == before["scratch"]
    assert _status(root) == before["status"]
    assert _git_ok(root, "rev-parse", "HEAD").stdout.strip() == before["head"]
    assert not (root / "obsolete.txt").exists()
    assert _fingerprint(root / ".git") == source_git
    assert not (root / ".git" / "worktrees").exists()


def test_git_worktree_never_registers_anything_in_source_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_repo(tmp_path / "proj")
    source_git = _fingerprint(root / ".git")
    calls = _record_git_calls(monkeypatch)

    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(root, "task-2", "repair-2")

    assert wt.is_git_worktree is True
    assert calls
    _assert_no_git_touched_source(calls, root)
    assert _fingerprint(root / ".git") == source_git
    assert not (root / ".git" / "worktrees").exists()
    assert _git_ok(root, "worktree", "list", "--porcelain").stdout.count("worktree ") == 1


def test_git_worktree_edits_never_reach_user_checkout(tmp_path: Path) -> None:
    root = _make_repo(tmp_path / "proj")
    source_git = _fingerprint(root / ".git")
    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(root, "task-3", "repair-3")

    assert wt.dirty_files_copied == []
    assert worktree_changed_files(wt) == []
    assert wt.notes == [SNAPSHOT_NOTE]

    (wt.path / "app.py").write_text("def greet(name):\n    return 'patched'\n", encoding="utf-8")
    (wt.path / "generated.py").write_text("z = 3\n", encoding="utf-8")
    _git_ok(wt.path, "add", "generated.py")

    assert worktree_changed_files(wt) == ["app.py", "generated.py"]
    assert (root / "app.py").read_text(encoding="utf-8") == APP_V1
    assert not (root / "generated.py").exists()
    assert _status(root) == ""
    assert _fingerprint(root / ".git") == source_git


def test_git_worktree_snapshot_keeps_dirty_lines_after_reset(tmp_path: Path) -> None:
    root = _dirty_repo(tmp_path / "proj")
    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(root, "task-4", "repair-4")

    (wt.path / "app.py").write_text("broken patch\n", encoding="utf-8")
    (wt.path / "stray.txt").write_text("stray\n", encoding="utf-8")
    (wt.path / "scratch.txt").unlink()

    manager.reset(wt)

    # Rollback restores the snapshot of the user's working tree, not the upstream commit.
    assert (wt.path / "app.py").read_text(encoding="utf-8") == APP_V2
    assert not (wt.path / "stray.txt").exists()
    assert (wt.path / "scratch.txt").read_text(encoding="utf-8") == "untracked draft\n"
    assert not (wt.path / "obsolete.txt").exists()
    assert worktree_changed_files(wt) == []
    assert (root / "app.py").read_text(encoding="utf-8") == APP_V2


def test_git_worktree_snapshot_includes_gitignored_untracked_files(tmp_path: Path) -> None:
    root = _make_repo(tmp_path / "proj")
    (root / ".gitignore").write_text("*.log\n", encoding="utf-8")
    _git_ok(root, "add", ".gitignore")
    _git_ok(root, "commit", "-qm", "ignore logs")
    (root / "debug.log").write_text("ignored by git but part of the tree\n", encoding="utf-8")
    (root / "app.py").write_text(APP_V2, encoding="utf-8")

    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(root, "task-5", "repair-5")

    assert (wt.path / "debug.log").read_text(encoding="utf-8") == (
        "ignored by git but part of the tree\n"
    )
    assert (wt.path / "app.py").read_text(encoding="utf-8") == APP_V2
    assert wt.dirty_files_copied == ["app.py"]


def test_create_replaces_stale_target_and_private_repository(tmp_path: Path) -> None:
    root = _make_repo(tmp_path / "proj")
    manager = WorktreeManager(tmp_path / "wt")
    first = manager.create(root, "task-6", "repair-6")
    assert first.repo_dir is not None
    (first.path / "stale.txt").write_text("stale\n", encoding="utf-8")
    (first.repo_dir / "stale-in-repo.txt").write_text("stale\n", encoding="utf-8")

    second = manager.create(root, "task-6", "repair-6")

    assert second.path == first.path
    assert not (second.path / "stale.txt").exists()
    assert not (first.repo_dir / "stale-in-repo.txt").exists()
    assert (second.path / "app.py").read_text(encoding="utf-8") == APP_V1


def test_create_replaces_plain_file_left_at_target_path(tmp_path: Path) -> None:
    root = _make_repo(tmp_path / "proj")
    base = tmp_path / "wt"
    base.mkdir()
    (base / "task-7-repair-7").write_text("left over file\n", encoding="utf-8")

    wt = WorktreeManager(base).create(root, "task-7", "repair-7")

    assert wt.path.is_dir()
    assert (wt.path / "app.py").read_text(encoding="utf-8") == APP_V1


def test_target_name_sanitises_identifiers(tmp_path: Path) -> None:
    manager = WorktreeManager(tmp_path / "wt")
    target = manager._target("task/1", "re pair:2")
    assert target == tmp_path / "wt" / "task-1-re-pair-2"
    assert manager._target("a_b", "c-d") == tmp_path / "wt" / "a_b-c-d"


# ------------------------------------------------------------- hostile repositories


def test_hostile_source_config_and_hooks_are_never_executed(tmp_path: Path) -> None:
    root = _dirty_repo(tmp_path / "proj")
    marker = tmp_path / "pwned"
    _hostile_config(root, marker)
    (root / ".env").write_text("TOKEN=do-not-copy\n", encoding="utf-8")
    source_git = _fingerprint(root / ".git")

    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(root, "task-8", "repair-8")

    assert wt.is_git_worktree is True
    assert (wt.path / "app.py").read_text(encoding="utf-8") == APP_V2
    assert not (wt.path / ".env").exists()
    assert not list(tmp_path.glob("pwned*"))
    assert _fingerprint(root / ".git") == source_git


def test_git_worktree_works_when_source_git_directory_is_read_only(tmp_path: Path) -> None:
    root = _dirty_repo(tmp_path / "proj")
    source_git = _fingerprint(root / ".git")
    git_dir = root / ".git"
    original_mode = stat.S_IMODE(git_dir.stat().st_mode)
    git_dir.chmod(0o500)
    try:
        wt = WorktreeManager(tmp_path / "wt").create(root, "task-9", "repair-9")
    finally:
        git_dir.chmod(original_mode)

    assert wt.is_git_worktree is True
    assert (wt.path / "app.py").read_text(encoding="utf-8") == APP_V2
    assert not (wt.path / "obsolete.txt").exists()
    assert _fingerprint(root / ".git") == source_git


# ------------------------------------------------------------------ copy hygiene rules


def test_symlinked_directory_is_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside the project\n", encoding="utf-8")
    root = _plain_project(tmp_path / "proj")
    (root / "alias").symlink_to(outside, target_is_directory=True)
    (root / "internal").symlink_to(root / "pkg", target_is_directory=True)

    wt = WorktreeManager(tmp_path / "wt").create(root, "task-10", "repair-10")

    assert not (wt.path / "alias").exists()
    assert not (wt.path / "internal").exists()
    assert not (wt.path / "secret.txt").exists()
    assert (wt.path / "pkg" / "mod.py").read_text(encoding="utf-8") == "y = 2\n"
    assert wt.notes[1] == "skipped 2 symbolic link(s) while copying the working tree"


def test_dangling_symlink_is_skipped_not_fatal(tmp_path: Path) -> None:
    root = _plain_project(tmp_path / "proj")
    (root / "dangling.txt").symlink_to(root / "missing-target.txt")

    wt = WorktreeManager(tmp_path / "wt").create(root, "task-11", "repair-11")

    assert wt.is_git_worktree is False
    assert not (wt.path / "dangling.txt").is_symlink()
    assert not (wt.path / "dangling.txt").exists()
    assert wt.notes == [
        SHADOW_NOTE,
        "skipped 1 symbolic link(s) while copying the working tree",
    ]


def test_tracked_symlink_is_skipped_in_git_snapshot(tmp_path: Path) -> None:
    root = _make_repo(tmp_path / "proj")
    (root / "link.py").symlink_to(root / "app.py")
    _git_ok(root, "add", "link.py")
    _git_ok(root, "commit", "-qm", "add symlink")

    wt = WorktreeManager(tmp_path / "wt").create(root, "task-12", "repair-12")

    assert wt.is_git_worktree is True
    assert not (wt.path / "link.py").exists()
    assert wt.notes == [
        SNAPSHOT_NOTE,
        "skipped 1 symbolic link(s) while copying the working tree",
    ]


def test_secret_looking_files_are_skipped(tmp_path: Path) -> None:
    root = _plain_project(tmp_path / "proj")
    for name in (".env", ".env.local", ".ENV", "private.pem", "server.key", "id_rsa"):
        (root / name).write_text("secret\n", encoding="utf-8")

    wt = WorktreeManager(tmp_path / "wt").create(root, "task-13", "repair-13")

    for name in (".env", ".env.local", ".ENV", "private.pem", "server.key", "id_rsa"):
        assert not (wt.path / name).exists()
    assert wt.notes[1] == "skipped 6 sensitive file(s) while copying the working tree"
    assert (wt.path / "app.py").exists()


def test_special_file_is_skipped(tmp_path: Path) -> None:
    root = _plain_project(tmp_path / "proj")
    os.mkfifo(root / "pipe")

    wt = WorktreeManager(tmp_path / "wt").create(root, "task-14", "repair-14")

    assert not (wt.path / "pipe").exists()
    assert wt.notes[1] == "skipped 1 special file(s) while copying the working tree"
    assert (wt.path / "app.py").exists()


def test_unreadable_file_is_skipped(tmp_path: Path) -> None:
    root = _plain_project(tmp_path / "proj")
    hidden = root / "locked.txt"
    hidden.write_text("cannot read me\n", encoding="utf-8")
    hidden.chmod(0o000)
    try:
        wt = WorktreeManager(tmp_path / "wt").create(root, "task-15", "repair-15")
    finally:
        hidden.chmod(0o644)

    assert not (wt.path / "locked.txt").exists()
    assert wt.notes[1] == "skipped 1 unreadable file(s) while copying the working tree"
    assert (wt.path / "app.py").exists()


def test_unstattable_entry_is_counted_and_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _plain_project(tmp_path / "proj")
    (root / "ghost.txt").write_text("vanishes\n", encoding="utf-8")
    real_lstat = os.lstat

    def flaky_lstat(path: object, *args: object, **kwargs: object) -> os.stat_result:
        if Path(str(path)).name == "ghost.txt":
            raise OSError("entry disappeared")
        return real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(worktree_module.os, "lstat", flaky_lstat)
    wt = WorktreeManager(tmp_path / "wt").create(root, "task-16", "repair-16")

    assert not (wt.path / "ghost.txt").exists()
    assert wt.notes[1] == "skipped 1 unreadable file(s) while copying the working tree"


def test_skip_note_lists_every_category(tmp_path: Path) -> None:
    root = _make_repo(tmp_path / "proj")
    (root / "link.py").symlink_to(root / "app.py")
    (root / ".env").write_text("TOKEN=1\n", encoding="utf-8")
    os.mkfifo(root / "pipe")
    locked = root / "locked.txt"
    locked.write_text("no\n", encoding="utf-8")
    locked.chmod(0o000)
    try:
        wt = WorktreeManager(tmp_path / "wt").create(root, "task-17", "repair-17")
    finally:
        locked.chmod(0o644)

    assert wt.notes[1] == (
        "skipped 1 symbolic link(s); 1 special file(s); 1 sensitive file(s); "
        "1 unreadable file(s) while copying the working tree"
    )


def test_excluded_build_directories_are_not_copied(tmp_path: Path) -> None:
    root = _plain_project(tmp_path / "proj")
    for heavy in ("node_modules", "__pycache__", "build", ".venv", ".git"):
        (root / heavy).mkdir()
        (root / heavy / "junk.txt").write_text("junk\n", encoding="utf-8")
    # A nested repository pointer file (submodule style) is metadata, never payload.
    (root / "sub").mkdir()
    (root / "sub" / ".git").write_text("gitdir: ../.git/modules/sub\n", encoding="utf-8")
    (root / "sub" / "mod.py").write_text("z = 1\n", encoding="utf-8")

    wt = WorktreeManager(tmp_path / "wt").create(root, "task-18", "repair-18")

    for heavy in ("node_modules", "__pycache__", "build", ".venv"):
        assert not (wt.path / heavy).exists()
    assert (wt.path / "app.py").exists()
    # ``.git`` is never copied as data, but the shadow copy gets its own private one.
    assert (wt.path / ".git").is_dir()
    assert not (wt.path / ".git" / "junk.txt").exists()
    assert (wt.path / "sub" / "mod.py").read_text(encoding="utf-8") == "z = 1\n"
    assert not (wt.path / "sub" / ".git").exists()


# ------------------------------------------------------------------ capacity limits


def test_shadow_copy_refuses_oversized_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _plain_project(tmp_path / "proj")
    monkeypatch.setattr(worktree_module, "_MAX_SHADOW_BYTES", 4)
    manager = WorktreeManager(tmp_path / "wt")

    with pytest.raises(SandboxError, match="too large to copy"):
        manager.create(root, "task-19", "repair-19")

    assert list((tmp_path / "wt").iterdir()) == []


def test_git_snapshot_refuses_oversized_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _dirty_repo(tmp_path / "proj")
    source_git = _fingerprint(root / ".git")
    monkeypatch.setattr(worktree_module, "_MAX_SHADOW_BYTES", 4)
    manager = WorktreeManager(tmp_path / "wt")

    with pytest.raises(SandboxError, match="too large to copy"):
        manager.create(root, "task-20", "repair-20")

    assert list((tmp_path / "wt").iterdir()) == []
    assert _fingerprint(root / ".git") == source_git


# ---------------------------------------------------------------------- fallbacks


def test_shadow_copy_git_failure_raises_git_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _plain_project(tmp_path / "proj")
    _record_git_calls(monkeypatch, fail=lambda args: args[:1] == ["commit"])
    manager = WorktreeManager(tmp_path / "wt")

    with pytest.raises(GitError, match="failed to initialise shadow worktree"):
        manager.create(root, "task-21", "repair-21")

    assert list((tmp_path / "wt").iterdir()) == []


def test_git_snapshot_commit_failure_falls_back_to_shadow_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _dirty_repo(tmp_path / "proj")
    source_git = _fingerprint(root / ".git")
    calls = _record_git_calls(
        monkeypatch, fail=lambda args: args[:1] == ["--work-tree"] and "commit" in args
    )
    manager = WorktreeManager(tmp_path / "wt")

    wt = manager.create(root, "task-22", "repair-22")

    assert wt.is_git_worktree is False
    assert wt.notes[0] == SHADOW_NOTE
    assert (wt.path / "app.py").read_text(encoding="utf-8") == APP_V2
    assert (wt.path / "scratch.txt").read_text(encoding="utf-8") == "untracked draft\n"
    assert not (wt.path / "obsolete.txt").exists()
    assert wt.repo_dir is None
    assert _fingerprint(root / ".git") == source_git
    assert not list((tmp_path / "wt").glob(".snap-*"))
    # The fallback only ever drove git inside the manager's own workspace.
    _assert_no_git_touched_source(calls, root)
    for _args, cwd in calls:
        assert cwd.resolve() == manager.base_dir.resolve() or cwd.resolve().is_relative_to(
            manager.base_dir.resolve()
        )


def test_git_worktree_falls_back_to_shadow_copy_when_worktree_add_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_repo(tmp_path / "proj")
    source_git = _fingerprint(root / ".git")
    _record_git_calls(monkeypatch, fail=lambda args: args[:1] == ["worktree"])

    wt = WorktreeManager(tmp_path / "wt").create(root, "task-23", "repair-23")

    assert wt.is_git_worktree is False
    assert wt.notes == [SHADOW_NOTE]
    assert (wt.path / "app.py").read_text(encoding="utf-8") == APP_V1
    assert wt.repo_dir is None
    assert not list((tmp_path / "wt").glob(".snap-*"))
    assert _fingerprint(root / ".git") == source_git


def test_git_repo_without_commits_falls_back_to_shadow_copy(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git_ok(root, "init", "-q")

    wt = WorktreeManager(tmp_path / "wt").create(root, "task-24", "repair-24")

    assert wt.is_git_worktree is False
    assert wt.notes == [SHADOW_NOTE]
    assert (wt.path / "app.py").read_text(encoding="utf-8") == "x = 1\n"


def test_repo_without_index_falls_back_to_shadow_copy(tmp_path: Path) -> None:
    root = _dirty_repo(tmp_path / "proj")
    (root / ".git" / "index").unlink()

    wt = WorktreeManager(tmp_path / "wt").create(root, "task-25", "repair-25")

    assert wt.is_git_worktree is False
    assert wt.notes == [SHADOW_NOTE]
    assert (wt.path / "app.py").read_text(encoding="utf-8") == APP_V2


# --------------------------------------------------------------------- non-git shadow


def test_non_git_project_gets_shadow_copy(tmp_path: Path) -> None:
    root = _plain_project(tmp_path / "proj")
    before = _fingerprint(root)
    manager = WorktreeManager(tmp_path / "wt")

    wt = manager.create(root, "task-26", "repair-26")

    assert wt.is_git_worktree is False
    assert wt.dirty_files_copied == []
    assert wt.baseline_commit is not None
    assert len(wt.baseline_commit) == 40
    assert wt.notes == [SHADOW_NOTE]
    assert (wt.path / "pkg" / "mod.py").read_text(encoding="utf-8") == "y = 2\n"
    assert (wt.path / ".git").is_dir()
    assert not (root / ".git").exists()
    assert _fingerprint(root) == before
    assert _git_ok(wt.path, "status", "--porcelain").stdout == ""

    (wt.path / "app.py").write_text("x = 99\n", encoding="utf-8")
    assert worktree_changed_files(wt) == ["app.py"]
    assert (root / "app.py").read_text(encoding="utf-8") == "x = 1\n"


# --------------------------------------------------------------------- reset / remove


def test_remove_git_worktree_cleans_up_private_metadata(tmp_path: Path) -> None:
    root = _dirty_repo(tmp_path / "proj")
    source_git = _fingerprint(root / ".git")
    status_before = _status(root)
    worktree_list_before = _git_ok(root, "worktree", "list", "--porcelain").stdout
    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(root, "task-27", "repair-27")
    repo_dir = wt.repo_dir
    assert repo_dir is not None

    manager.remove(wt)

    assert not wt.path.exists()
    assert not repo_dir.exists()
    assert list((tmp_path / "wt").iterdir()) == []
    assert _git_ok(root, "worktree", "list", "--porcelain").stdout == worktree_list_before
    assert _status(root) == status_before
    assert _fingerprint(root / ".git") == source_git
    assert (root / "app.py").read_text(encoding="utf-8") == APP_V2


def test_remove_git_worktree_falls_back_to_rmtree_when_metadata_is_broken(tmp_path: Path) -> None:
    root = _make_repo(tmp_path / "proj")
    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(root, "task-28", "repair-28")
    repo_dir = wt.repo_dir
    assert repo_dir is not None
    # Simulate a user deleting the worktree's .git pointer file.
    (wt.path / ".git").unlink()

    manager.remove(wt)

    assert not wt.path.exists()
    assert not repo_dir.exists()
    assert _status(root) == ""


def test_remove_git_worktree_when_directory_is_already_gone(tmp_path: Path) -> None:
    root = _make_repo(tmp_path / "proj")
    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(root, "task-29", "repair-29")
    repo_dir = wt.repo_dir
    assert repo_dir is not None
    shutil.rmtree(wt.path)

    manager.remove(wt)

    assert not wt.path.exists()
    assert not repo_dir.exists()
    assert (root / "app.py").exists()


def test_remove_git_worktree_without_usable_git_still_removes_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_repo(tmp_path / "proj")
    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(root, "task-30", "repair-30")
    repo_dir = wt.repo_dir
    assert repo_dir is not None

    def missing_git(*args: object, **kwargs: object) -> object:
        raise FileNotFoundError("git")

    monkeypatch.setattr(worktree_module.subprocess, "run", missing_git)
    manager.remove(wt)

    assert not wt.path.exists()
    assert not repo_dir.exists()


def test_remove_shadow_copy_is_idempotent(tmp_path: Path) -> None:
    root = _plain_project(tmp_path / "proj")
    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(root, "task-31", "repair-31")

    manager.remove(wt)
    assert not wt.path.exists()

    manager.remove(wt)
    assert not wt.path.exists()
    assert (root / "app.py").read_text(encoding="utf-8") == "x = 1\n"


def test_keep_worktrees_leaves_directory_in_place(tmp_path: Path) -> None:
    root = _make_repo(tmp_path / "proj")
    manager = WorktreeManager(tmp_path / "wt", keep_worktrees=True)
    wt = manager.create(root, "task-32", "repair-32")

    manager.remove(wt)

    assert wt.path.exists()
    assert wt.repo_dir is not None
    assert wt.repo_dir.exists()
    assert (wt.path / "app.py").read_text(encoding="utf-8") == APP_V1


def test_remove_worktree_without_private_repo_metadata(tmp_path: Path) -> None:
    root = _make_repo(tmp_path / "proj")
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "app.py").write_text("x = 1\n", encoding="utf-8")
    wt = Worktree(path=foreign, project_root=root, is_git_worktree=True)

    WorktreeManager(tmp_path / "wt").remove(wt)

    # git refuses to remove a directory it does not know; the manager still cleans up.
    assert not foreign.exists()
    assert (root / "app.py").exists()


def test_create_git_worktree_on_non_repo_defensively_falls_back(tmp_path: Path) -> None:
    root = _plain_project(tmp_path / "proj")
    manager = WorktreeManager(tmp_path / "wt")
    dest = manager._target("task-33", "repair-33")

    wt = manager._create_git_worktree(root, dest)

    assert wt.is_git_worktree is False
    assert wt.notes == [SHADOW_NOTE]
    assert (wt.path / "app.py").read_text(encoding="utf-8") == "x = 1\n"


def test_worktree_manager_creates_base_directory(tmp_path: Path) -> None:
    manager = WorktreeManager(tmp_path / "nested" / "base")
    assert manager.base_dir.is_dir()
    assert manager.keep_worktrees is False


# ------------------------------------------------------------------- dirty path scanning


def test_dirty_paths_separates_modified_and_untracked(tmp_path: Path) -> None:
    root = _dirty_repo(tmp_path / "proj")
    modified, untracked = _dirty_paths(root)
    assert sorted(modified) == ["app.py", "obsolete.txt"]
    assert untracked == ["scratch.txt"]
    assert _dirty_paths(root) == _dirty_paths(root)


def test_dirty_paths_skips_rename_origin_entries(tmp_path: Path) -> None:
    root = _make_repo(tmp_path / "proj")
    (root / "old.py").write_text("v = 1\n", encoding="utf-8")
    _git_ok(root, "add", "-A")
    _git_ok(root, "commit", "-qm", "add old")
    _git_ok(root, "mv", "old.py", "new.py")

    modified, untracked = _dirty_paths(root)

    assert modified == ["new.py"]
    assert untracked == []


def test_dirty_paths_ignores_missing_dot_git_and_failures(tmp_path: Path) -> None:
    plain = _plain_project(tmp_path / "plain")
    assert _dirty_paths(plain) == ([], [])


def test_dirty_paths_caps_number_of_reported_files(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    for index in range(MAX_DIRTY_FILES + 5):
        (root / f"bulk_{index:03d}.txt").write_text(f"file {index}\n", encoding="utf-8")
    _git_ok(root, "init", "-q")
    _git_ok(root, "add", "-A")
    _git_ok(root, "commit", "-qm", "bulk")
    for index in range(MAX_DIRTY_FILES + 5):
        (root / f"bulk_{index:03d}.txt").write_text("modified\n", encoding="utf-8")
        (root / f"fresh_{index:03d}.txt").write_text("new\n", encoding="utf-8")

    modified, untracked = _dirty_paths(root)

    assert len(modified) == MAX_DIRTY_FILES
    assert len(untracked) == MAX_DIRTY_FILES


# ------------------------------------------------------------------- low-level helpers


def test_is_git_repo_requires_git_directory_and_head(tmp_path: Path) -> None:
    assert _is_git_repo(_plain_project(tmp_path / "plain")) is False
    assert _is_git_repo(_make_repo(tmp_path / "repo")) is True


def test_is_git_repo_returns_false_when_git_is_unusable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_repo(tmp_path / "repo")

    def missing_git(*args: object, **kwargs: object) -> object:
        raise FileNotFoundError("git")

    monkeypatch.setattr(gitinfo.subprocess, "run", missing_git)
    assert _is_git_repo(root) is False


def test_git_check_true_raises_giterror_with_context(tmp_path: Path) -> None:
    plain = _plain_project(tmp_path / "plain")
    with pytest.raises(GitError, match="git rev-parse --verify failed"):
        _git(["rev-parse", "--verify", "HEAD"], plain)


def test_git_check_false_returns_failed_process(tmp_path: Path) -> None:
    plain = _plain_project(tmp_path / "plain")
    proc = _git(["rev-parse", "--verify", "HEAD"], plain, check=False)
    assert proc.returncode != 0


def test_git_timeout_raises_giterror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plain = _plain_project(tmp_path / "plain")

    def timing_out(*args: object, **kwargs: object) -> object:
        raise subprocess.TimeoutExpired(cmd="git status", timeout=1)

    monkeypatch.setattr(worktree_module.subprocess, "run", timing_out)
    with pytest.raises(GitError, match="git status --porcelain failed"):
        _git(["status", "--porcelain"], plain)


def test_git_missing_binary_raises_giterror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plain = _plain_project(tmp_path / "plain")

    def missing(*args: object, **kwargs: object) -> object:
        raise FileNotFoundError("git")

    monkeypatch.setattr(worktree_module.subprocess, "run", missing)
    with pytest.raises(GitError, match="git diff failed"):
        _git(["diff"], plain)


def test_worktree_changed_files_returns_empty_outside_repository(tmp_path: Path) -> None:
    plain = _plain_project(tmp_path / "plain")
    wt = Worktree(path=plain, project_root=plain, is_git_worktree=False)
    assert worktree_changed_files(wt) == []
