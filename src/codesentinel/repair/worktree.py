"""Isolated Git worktrees (or shadow copies) for safe repair execution.

Two isolation guarantees are implemented here:

* **Never execute or write inside the source checkout.**  Git state of the source
  repository is read through :mod:`codesentinel.core.gitinfo` (probe repository with an
  empty trusted configuration), never by running ``git`` with the source ``.git``.
* **Snapshot first, then branch.**  The user's working directory is copied into a private
  snapshot repository (uncommitted edits, deletions and untracked files included;
  symbolic links, special files, ``.git`` metadata and secret-looking files are skipped,
  with a hard size limit).  ``git worktree add --detach`` is then run *inside that private
  repository*, so the returned worktree is a real linked worktree that shares nothing with
  the source repository.  Projects that are not usable Git checkouts get a shadow copy
  (a private repository initialised from the copied snapshot).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from codesentinel.core.errors import GitError, SandboxError
from codesentinel.core.gitinfo import inspect_working_tree, trusted_git_env
from codesentinel.core.logging import get_logger
from codesentinel.core.redaction import redact

log = get_logger(__name__)

_EXCLUDED_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        "dist",
        "build",
        ".next",
        "target",
        ".tox",
        "coverage",
        "htmlcov",
    }
)
_SENSITIVE_NAMES = frozenset(
    {
        ".env",
        ".npmrc",
        ".netrc",
        ".git-credentials",
        ".htpasswd",
        ".pypirc",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
    }
)
_SENSITIVE_PREFIXES = (".env.",)
_SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore")

_MAX_SHADOW_BYTES = 300 * 1024 * 1024
MAX_DIRTY_FILES = 200

_SNAPSHOT_COMMIT_MESSAGE = "codesentinel: snapshot of working tree"
_SHADOW_COMMIT_MESSAGE = "codesentinel: shadow snapshot"
_SNAPSHOT_NOTE = (
    "working tree snapshot committed in a private repository; source repository was not touched"
)
_SHADOW_NOTE = "project is not a git repository; using a shadow copy worktree"


def _git(
    args: list[str], cwd: Path, *, check: bool = True, timeout: float = 60.0
) -> subprocess.CompletedProcess[str]:
    env = trusted_git_env(identity=True)
    try:
        proc = subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.untrackedCache=false",
                "-C",
                str(cwd),
                *args,
            ],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError(f"git {' '.join(args[:2])} failed: {exc}") from exc
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args[:2])} failed: {redact(proc.stderr.strip())[:400]}")
    return proc


def _try_git(
    args: list[str], cwd: Path, *, timeout: float = 60.0
) -> subprocess.CompletedProcess[str] | None:
    """Run git without raising: cleanup paths must not fail when git is unavailable."""

    try:
        return _git(args, cwd, check=False, timeout=timeout)
    except GitError:
        return None


@dataclass
class Worktree:
    path: Path
    project_root: Path
    is_git_worktree: bool
    baseline_commit: str | None = None
    dirty_files_copied: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    repo_dir: Path | None = None


@dataclass
class _CopyReport:
    copied: list[str] = field(default_factory=list)
    bytes_copied: int = 0
    skipped_symlinks: int = 0
    skipped_special: int = 0
    skipped_sensitive: int = 0
    skipped_unreadable: int = 0


def _is_sensitive(name: str) -> bool:
    lowered = name.lower()
    return (
        lowered in _SENSITIVE_NAMES
        or lowered.startswith(_SENSITIVE_PREFIXES)
        or lowered.endswith(_SENSITIVE_SUFFIXES)
    )


def _skip_note(report: _CopyReport) -> str | None:
    parts: list[str] = []
    if report.skipped_symlinks:
        parts.append(f"{report.skipped_symlinks} symbolic link(s)")
    if report.skipped_special:
        parts.append(f"{report.skipped_special} special file(s)")
    if report.skipped_sensitive:
        parts.append(f"{report.skipped_sensitive} sensitive file(s)")
    if report.skipped_unreadable:
        parts.append(f"{report.skipped_unreadable} unreadable file(s)")
    if not parts:
        return None
    return f"skipped {'; '.join(parts)} while copying the working tree"


def _copy_working_tree(root: Path, dest: Path) -> _CopyReport:
    """Copy the user's working directory into ``dest`` without following links or special files."""

    report = _CopyReport()
    dest.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        relative = current.relative_to(root)
        kept_dirs: list[str] = []
        for name in sorted(dirnames):
            if name in _EXCLUDED_NAMES:
                continue
            if (current / name).is_symlink():
                report.skipped_symlinks += 1
                continue
            kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for name in sorted(filenames):
            if name in _EXCLUDED_NAMES:
                continue
            entry = current / name
            if _is_sensitive(name):
                report.skipped_sensitive += 1
                continue
            try:
                info = os.lstat(entry)
            except OSError:
                report.skipped_unreadable += 1
                continue
            if stat.S_ISLNK(info.st_mode):
                report.skipped_symlinks += 1
                continue
            if not stat.S_ISREG(info.st_mode):
                report.skipped_special += 1
                continue
            report.bytes_copied += info.st_size
            if report.bytes_copied > _MAX_SHADOW_BYTES:
                raise SandboxError(
                    "project is too large to copy into an isolated worktree (limit 300 MiB)"
                )
            target = dest / relative / name
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(entry, target)
                shutil.copymode(entry, target)
            except OSError:
                report.skipped_unreadable += 1
                with contextlib.suppress(OSError):
                    target.unlink()
                continue
            report.copied.append((relative / name).as_posix())
    return report


def _is_git_repo(root: Path) -> bool:
    """True only when the probe can resolve a real ``HEAD`` commit for ``root``."""

    state = inspect_working_tree(root)
    return state is not None and state.head_sha is not None


def _dirty_paths(root: Path) -> tuple[list[str], list[str]]:
    state = inspect_working_tree(root)
    if state is None:
        return [], []
    return state.modified[:MAX_DIRTY_FILES], state.untracked[:MAX_DIRTY_FILES]


def worktree_changed_files(wt: Worktree) -> list[str]:
    """Return files changed (staged or not) inside the worktree relative to its baseline commit."""

    proc = _git(["diff", "--name-only", "HEAD"], wt.path, check=False, timeout=30)
    if proc.returncode != 0:
        return []
    return sorted(line.strip() for line in proc.stdout.splitlines() if line.strip())


class WorktreeManager:
    def __init__(self, base_dir: Path, *, keep_worktrees: bool = False) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.keep_worktrees = keep_worktrees

    def _target(self, task_id: str, repair_id: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in f"{task_id}-{repair_id}")
        return self.base_dir / safe

    def _private_repo(self, dest: Path) -> Path:
        return self.base_dir / f".snap-{dest.name}.git"

    def _staging_dir(self, dest: Path) -> Path:
        return self.base_dir / f".snap-{dest.name}.src"

    def _cleanup(self, *paths: Path) -> None:
        for path in paths:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
            elif path.exists() or path.is_symlink():
                with contextlib.suppress(OSError):
                    path.unlink()

    def create(self, project_root: Path, task_id: str, repair_id: str) -> Worktree:
        root = Path(project_root).resolve()
        base = self.base_dir.resolve()
        if base.is_relative_to(root) or root.is_relative_to(base):
            raise SandboxError("workspace and project must be disjoint")
        dest = self._target(task_id, repair_id)
        self._cleanup(dest, self._private_repo(dest), self._staging_dir(dest))
        if _is_git_repo(root):
            return self._create_git_worktree(root, dest)
        return self._create_shadow_copy(root, dest)

    def _create_git_worktree(self, root: Path, dest: Path) -> Worktree:
        state = inspect_working_tree(root)
        if state is None or state.head_sha is None:
            return self._create_shadow_copy(root, dest)
        private = self._private_repo(dest)
        staging = self._staging_dir(dest)
        try:
            report = _copy_working_tree(root, staging)
            _git(["init", "-q", "--bare", str(private)], self.base_dir, timeout=60)
            _git(["--work-tree", str(staging), "add", "-A", "-f"], private, timeout=180)
            commit = _git(
                [
                    "--work-tree",
                    str(staging),
                    "commit",
                    "-q",
                    "--no-verify",
                    "--allow-empty",
                    "-m",
                    _SNAPSHOT_COMMIT_MESSAGE,
                ],
                private,
                check=False,
                timeout=180,
            )
            if commit.returncode != 0:
                raise GitError("failed to snapshot the working tree")
            head = _git(["rev-parse", "HEAD"], private, check=False)
            added = _git(
                ["worktree", "add", "--detach", str(dest), "HEAD"],
                private,
                check=False,
                timeout=120,
            )
            if added.returncode != 0:
                raise GitError(f"git worktree add failed: {redact(added.stderr.strip())[:200]}")
        except SandboxError:
            self._cleanup(dest, private, staging)
            raise
        except GitError as exc:
            log.warning("isolated git worktree unavailable, falling back to shadow copy: %s", exc)
            self._cleanup(dest, private, staging)
            return self._create_shadow_copy(root, dest)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

        wt = Worktree(
            path=dest,
            project_root=root,
            is_git_worktree=True,
            baseline_commit=head.stdout.strip() or None,
            repo_dir=private,
        )
        copied = set(report.copied)
        dirty = sorted({*state.modified, *state.untracked})
        wt.dirty_files_copied = [path for path in dirty if path in copied]
        wt.notes.append(_SNAPSHOT_NOTE)
        if wt.dirty_files_copied:
            wt.notes.append(
                f"copied {len(wt.dirty_files_copied)} uncommitted file(s) into the isolated worktree"
            )
        skip = _skip_note(report)
        if skip:
            wt.notes.append(skip)
        return wt

    def _create_shadow_copy(self, root: Path, dest: Path) -> Worktree:
        try:
            report = _copy_working_tree(root, dest)
        except SandboxError:
            self._cleanup(dest)
            raise
        _git(["init", "-q"], dest, check=False)
        _git(["add", "-A", "-f"], dest, check=False)
        commit = _git(
            ["commit", "-q", "--no-verify", "--allow-empty", "-m", _SHADOW_COMMIT_MESSAGE],
            dest,
            check=False,
        )
        head = _git(["rev-parse", "HEAD"], dest, check=False)
        if commit.returncode != 0:
            self._cleanup(dest)
            raise GitError("failed to initialise shadow worktree")
        wt = Worktree(path=dest, project_root=root, is_git_worktree=False)
        wt.baseline_commit = head.stdout.strip() or None
        wt.notes.append(_SHADOW_NOTE)
        skip = _skip_note(report)
        if skip:
            wt.notes.append(skip)
        return wt

    def reset(self, wt: Worktree) -> None:
        """Discard all changes made inside the worktree (rollback)."""

        _git(["checkout", "--", "."], wt.path, check=False)
        _git(["clean", "-fdq"], wt.path, check=False)

    def remove(self, wt: Worktree) -> None:
        if self.keep_worktrees:
            return
        if wt.is_git_worktree:
            repo = wt.repo_dir if wt.repo_dir is not None else wt.project_root
            proc = _try_git(["worktree", "remove", "--force", str(wt.path)], repo, timeout=60)
            if (proc is None or proc.returncode != 0) and wt.path.exists():
                shutil.rmtree(wt.path, ignore_errors=True)
            _try_git(["worktree", "prune"], repo)
            if wt.repo_dir is not None:
                self._cleanup(wt.repo_dir)
        elif wt.path.exists():
            shutil.rmtree(wt.path, ignore_errors=True)
