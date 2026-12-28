"""Read-only Git metadata inspection that never runs ``git`` inside the source repository.

A repository under inspection is untrusted input: running ``git -C <root> status`` honours
the repository config (``core.fsmonitor``, ``core.hooksPath``, clean/smudge filters, aliases,
``include.path`` entries) and may execute commands shipped with that repository.

``inspect_working_tree`` therefore builds a throw-away *probe* repository inside a temporary
directory that only borrows read-only data from the source checkout:

* ``objects/info/alternates`` points at the source object store (git only reads from it),
* ``HEAD`` holds the resolved commit id (or the unborn branch name),
* ``index`` is a private copy of the source index.

The probe carries an empty, trusted configuration and runs with
``GIT_CONFIG_NOSYSTEM=1`` / ``GIT_CONFIG_GLOBAL=/dev/null`` / ``--no-optional-locks``, so
no repository-supplied code can execute and nothing is written back to the source.  When
the metadata is missing, unreadable or inconsistent the probe gives up and returns
``None`` so callers can degrade to non-Git behaviour.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

MAX_STATUS_ENTRIES = 5000

_PROBE_CONFIG = "[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tfilemode = true\n"
_IDENTITY = {
    "GIT_AUTHOR_NAME": "CodeSentinel",
    "GIT_AUTHOR_EMAIL": "codesentinel@local",
    "GIT_COMMITTER_NAME": "CodeSentinel",
    "GIT_COMMITTER_EMAIL": "codesentinel@local",
}
_HEX = frozenset("0123456789abcdef")


@dataclass(frozen=True)
class GitState:
    """What the isolated probe could establish about a working tree."""

    branch: str | None = None
    head_sha: str | None = None
    modified: list[str] = field(default_factory=list)
    untracked: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _HeadInfo:
    branch: str | None
    head_sha: str | None
    head_file: str


def trusted_git_env(*, home: str | None = None, identity: bool = False) -> dict[str, str]:
    """Environment for git invocations that must not read user/system/source configuration."""

    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": home or tempfile.gettempdir(),
        "LANG": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
    }
    if identity:
        env.update(_IDENTITY)
    return env


def _read_text(path: Path) -> str | None:
    try:
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _is_oid(value: str) -> bool:
    return len(value) == 40 and all(ch in _HEX for ch in value)


def resolve_git_dir(root: Path) -> Path | None:
    """Return the git directory of ``root`` (following a ``gitdir:`` pointer file)."""

    dot = root / ".git"
    try:
        if dot.is_dir():
            return dot.resolve()
        if not dot.is_file():
            return None
        text = dot.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    target = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("gitdir:"):
            target = stripped[len("gitdir:") :].strip()
            break
    if not target:
        return None
    candidate = (root / target).resolve()
    return candidate if candidate.is_dir() else None


def resolve_common_dir(gitdir: Path) -> Path | None:
    """Return the shared directory of a linked worktree (``commondir`` aware)."""

    text = _read_text(gitdir / "commondir")
    if text is None:
        return gitdir
    target = text.strip()
    if not target:
        return None
    candidate = (gitdir / target).resolve()
    return candidate if candidate.is_dir() else None


def _resolve_ref(common: Path, ref: str) -> str | None:
    loose = _read_text(common / ref)
    if loose is not None:
        value = loose.strip()
        return value if _is_oid(value) else None
    packed = _read_text(common / "packed-refs")
    if packed is None:
        return None
    for line in packed.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "^")):
            continue
        oid, _, name = stripped.partition(" ")
        if name.strip() == ref and _is_oid(oid):
            return oid
    return None


def _read_head(gitdir: Path, common: Path) -> _HeadInfo | None:
    raw = _read_text(gitdir / "HEAD")
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    if value.startswith("ref:"):
        ref = value[4:].strip()
        if not ref.startswith("refs/") or ".." in ref.split("/"):
            return None
        branch = ref[len("refs/heads/") :] if ref.startswith("refs/heads/") else ""
        head_sha = _resolve_ref(common, ref)
        # Resolved commits are pinned by id; an unborn branch stays symbolic so that the
        # probe can still report staged/untracked files against an empty history.
        head_file = f"{head_sha}\n" if head_sha is not None else f"ref: {ref}\n"
        return _HeadInfo(branch=branch or None, head_sha=head_sha, head_file=head_file)
    if _is_oid(value):
        return _HeadInfo(branch=None, head_sha=value, head_file=f"{value}\n")
    return None


def _parse_porcelain_z(raw: str, *, limit: int = MAX_STATUS_ENTRIES) -> tuple[list[str], list[str]]:
    modified: list[str] = []
    untracked: list[str] = []
    entries = raw.split("\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if code[0] in ("R", "C"):
            index += 1  # skip the original path of a rename/copy entry
        bucket = untracked if code == "??" else modified
        if len(bucket) < limit:
            bucket.append(path)
    return sorted(modified), sorted(untracked)


def _run_probe(
    probe: Path,
    root: Path,
    head: _HeadInfo,
    index: Path,
    objects: Path,
    *,
    timeout: float,
) -> tuple[list[str], list[str]] | None:
    info_dir = probe / "objects" / "info"
    try:
        info_dir.mkdir(parents=True)
        (probe / "refs").mkdir()
        (probe / "config").write_text(_PROBE_CONFIG, encoding="utf-8")
        (info_dir / "alternates").write_text(f"{objects.resolve()}\n", encoding="utf-8")
        (probe / "HEAD").write_text(head.head_file, encoding="utf-8")
        snapshot = probe / "index"
        shutil.copyfile(index, snapshot)
        # A freshly copied index is *newer* than a same-tick edit. That can defeat
        # Git's racy-clean check on coarse filesystems. Backdate only the private
        # copy (nonzero epoch seconds) so Git compares the tracked bytes even
        # when stat data still matches. The source index is never refreshed.
        os.utime(snapshot, (1, 1))
    except OSError:
        return None
    args = [
        "git",
        "--git-dir",
        str(probe),
        "--work-tree",
        str(root),
        "--no-optional-locks",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.untrackedCache=false",
        "status",
        "--porcelain",
        "-z",
    ]
    try:
        # Only trusted, fixed arguments: --git-dir/--work-tree point at the probe and the
        # inspected checkout; the git binary is resolved from PATH like everywhere else.
        proc = subprocess.run(  # noqa: S603
            args,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=trusted_git_env(home=str(probe.parent)),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return _parse_porcelain_z(proc.stdout or "")


def inspect_working_tree(root: Path, *, timeout: float = 10.0) -> GitState | None:
    """Read branch/HEAD/dirty state without executing anything from the source repository.

    Returns ``None`` when the directory is not a usable Git checkout (no ``.git``, missing
    or unreadable metadata, reftable ref storage, probe failure); callers must degrade
    conservatively instead of guessing.
    """

    root = Path(root)
    gitdir = resolve_git_dir(root)
    if gitdir is None:
        return None
    common = resolve_common_dir(gitdir)
    if common is None or (common / "reftable").exists():
        return None
    objects = common / "objects"
    if not objects.is_dir():
        return None
    index = gitdir / "index"
    try:
        index_info = index.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(index_info.st_mode):
        return None
    head = _read_head(gitdir, common)
    if head is None:
        return None
    with tempfile.TemporaryDirectory(prefix="codesentinel-gitinfo-") as tmp:
        parsed = _run_probe(Path(tmp) / "probe", root, head, index, objects, timeout=timeout)
    if parsed is None:
        return None
    modified, untracked = parsed
    return GitState(
        branch=head.branch,
        head_sha=head.head_sha,
        modified=modified,
        untracked=untracked,
    )
