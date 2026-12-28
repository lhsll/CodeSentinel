"""Regression tests for isolated Git metadata detection (``core.gitinfo`` + discovery).

The detector must learn branch/HEAD/dirty state without running git inside the inspected
repository: repository-supplied config (fsmonitor, filters, aliases, hooks) must never
execute and the metadata must stay untouched. Missing or unusable metadata degrades
conservatively to ``is_repo=False``.
"""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
from pathlib import Path

import pytest

from codesentinel.core import gitinfo
from codesentinel.core.models import GitInfo
from codesentinel.discovery import detect as detect_module
from codesentinel.discovery.detect import ProjectDetector, read_git_info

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


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        env=GIT_ENV,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def _repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "initial")
    return root


def _empty_dir(tmp_path: Path, name: str = "plain") -> Path:
    root = tmp_path / name
    root.mkdir()
    return root


# --------------------------------------------------------------- trusted environment


def test_trusted_git_env_ignores_ambient_configuration() -> None:
    env = gitinfo.trusted_git_env(home="/home-example")

    assert env["HOME"] == "/home-example"
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert env["GIT_CONFIG_SYSTEM"] == os.devnull
    assert env["GIT_ATTR_NOSYSTEM"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_OPTIONAL_LOCKS"] == "0"
    assert "GIT_AUTHOR_NAME" not in env

    with_identity = gitinfo.trusted_git_env(identity=True)
    assert with_identity["GIT_AUTHOR_NAME"] == "CodeSentinel"
    assert with_identity["GIT_COMMITTER_EMAIL"] == "codesentinel@local"
    assert with_identity["HOME"] == tempfile.gettempdir()


# --------------------------------------------------------------- happy path


def test_dirty_repository_state_is_reported(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    sha = _git(root, "rev-parse", "HEAD").strip()
    (root / "app.py").write_text("x = 2\n", encoding="utf-8")
    (root / "new.txt").write_text("untracked\n", encoding="utf-8")

    state = gitinfo.inspect_working_tree(root)

    assert state is not None
    assert state.branch == "main"
    assert state.head_sha == sha
    assert state.modified == ["app.py"]
    assert state.untracked == ["new.txt"]

    info = read_git_info(root)
    assert info.is_repo is True
    assert info.branch == "main"
    assert info.head_sha == sha
    assert info.dirty is True
    assert info.modified_files == ["app.py"]
    assert info.untracked_files == ["new.txt"]


def test_clean_repository_is_not_dirty(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")

    info = ProjectDetector().detect(root).git

    assert info.is_repo is True
    assert info.dirty is False
    assert info.modified_files == []
    assert info.untracked_files == []


def test_renamed_deleted_and_staged_entries(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    (root / "old.py").write_text("v = 1\n", encoding="utf-8")
    (root / "gone.py").write_text("v = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "add files")
    _git(root, "mv", "old.py", "new.py")
    (root / "gone.py").unlink()

    info = read_git_info(root)

    assert info.is_repo is True
    assert info.modified_files == ["gone.py", "new.py"]
    assert "old.py" not in info.modified_files
    assert info.dirty is True


def test_detached_head_reports_commit_without_branch(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    sha = _git(root, "rev-parse", "HEAD").strip()
    _git(root, "checkout", "-q", "--detach", sha)

    info = read_git_info(root)

    assert info.is_repo is True
    assert info.branch is None
    assert info.head_sha == sha


def test_other_branch_on_packed_refs(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    _git(root, "branch", "feature/packed")
    _git(root, "pack-refs", "--all")
    _git(root, "checkout", "-q", "feature/packed")
    sha = _git(root, "rev-parse", "HEAD").strip()

    info = read_git_info(root)

    assert info.is_repo is True
    assert info.branch == "feature/packed"
    assert info.head_sha == sha


def test_unborn_repository_without_index_degrades(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")

    # Without an index the probe cannot tell staged from untracked: degrade honestly.
    assert not (root / ".git" / "index").exists()
    assert read_git_info(root) == GitInfo(is_repo=False)


def test_staged_file_without_commit_is_modified(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "app.py")

    info = read_git_info(root)

    assert info.is_repo is True
    assert info.branch == "main"
    assert info.head_sha is None
    assert info.dirty is True
    assert info.modified_files == ["app.py"]
    assert info.untracked_files == []


def test_linked_worktree_metadata_is_followed(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    linked = tmp_path / "linked"
    _git(root, "worktree", "add", "-q", "--detach", str(linked), "HEAD")
    (linked / "app.py").write_text("x = 9\n", encoding="utf-8")

    info = read_git_info(linked)

    assert info.is_repo is True
    assert info.branch is None
    assert info.head_sha == _git(root, "rev-parse", "HEAD").strip()
    assert info.modified_files == ["app.py"]


# ------------------------------------------------------ nothing from the repo executes


def _poison(root: Path, marker: Path) -> None:
    config = root / ".git" / "config"
    with config.open("a", encoding="utf-8") as handle:
        handle.write(
            "[core]\n"
            f"\tfsmonitor = touch {marker}-fsmonitor\n"
            f"\tsshCommand = touch {marker}-ssh\n"
            '[filter "evil"]\n'
            f"\tclean = touch {marker}-filter\n"
            f"\tsmudge = touch {marker}-filter\n"
            "[alias]\n"
            f"\tstatus = !touch {marker}-alias\n"
        )
    hooks = root / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    for name in ("post-index-change", "post-checkout", "pre-commit"):
        hook = hooks / name
        hook.write_text(f"#!/bin/sh\ntouch {marker}-{name}\n", encoding="utf-8")
        hook.chmod(0o755)
    (root / ".gitattributes").write_text("* filter=evil\n", encoding="utf-8")


def test_repository_config_filters_hooks_and_aliases_never_run(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    marker = tmp_path / "marker"
    _poison(root, marker)
    (root / "app.py").write_text("x = 2\n", encoding="utf-8")

    info = read_git_info(root)

    assert info.is_repo is True
    assert info.modified_files == ["app.py"]
    assert not list(tmp_path.glob("marker*"))


def test_same_stat_edit_requires_content_check(tmp_path: Path, monkeypatch) -> None:
    """Reproduce a coarse clock: identical mtime/size, no usable ctime signal."""
    repo = _repo(tmp_path / "proj")
    target = repo / "app.py"
    target.write_text("x = 3\n")
    fixed = 1_600_000_000
    os.utime(target, (fixed, fixed))
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-qm", "fixed time")
    monkeypatch.setattr(gitinfo, "_PROBE_CONFIG", gitinfo._PROBE_CONFIG + "\ttrustctime = false\n")
    assert not read_git_info(repo).dirty
    index = repo / ".git/index"
    before = (index.stat().st_mtime_ns, index.read_bytes())
    target.write_text("x = 4\n")
    os.utime(target, (fixed, fixed))
    assert read_git_info(repo).modified_files == ["app.py"]
    assert (index.stat().st_mtime_ns, index.read_bytes()) == before


def test_read_only_git_metadata_is_enough(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    (root / "app.py").write_text("x = 2\n", encoding="utf-8")
    git_dir = root / ".git"
    modes = {
        path: stat.S_IMODE(path.stat().st_mode)
        for path in [git_dir, *git_dir.rglob("*")]
        if path.is_dir()
    }
    for path in modes:
        path.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        info = read_git_info(root)
    finally:
        for path, mode in modes.items():
            path.chmod(mode)

    assert info.is_repo is True
    assert info.modified_files == ["app.py"]


# ------------------------------------------------------ conservative degradation


def test_plain_directory_is_not_a_repository(tmp_path: Path) -> None:
    info = read_git_info(_empty_dir(tmp_path))

    assert info == GitInfo(is_repo=False)


def test_timeout_degrades_to_not_a_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path / "proj")

    def timing_out(*args: object, **kwargs: object) -> object:
        raise subprocess.TimeoutExpired(cmd="git status", timeout=1)

    monkeypatch.setattr(gitinfo.subprocess, "run", timing_out)

    assert read_git_info(root, timeout=0.01) == GitInfo(is_repo=False)


def test_missing_git_binary_degrades_to_not_a_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path / "proj")

    def missing(*args: object, **kwargs: object) -> object:
        raise FileNotFoundError("git")

    monkeypatch.setattr(gitinfo.subprocess, "run", missing)

    assert read_git_info(root) == GitInfo(is_repo=False)


def test_probe_failure_degrades_to_not_a_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path / "proj")

    def failing(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(["git"], 128, "", "fatal: probe failed")

    monkeypatch.setattr(gitinfo.subprocess, "run", failing)

    assert read_git_info(root) == GitInfo(is_repo=False)


def test_detector_survives_unusable_git_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path / "proj")
    monkeypatch.setattr(detect_module, "inspect_working_tree", lambda *a, **k: None)

    profile = ProjectDetector().detect(root)

    assert profile.git.is_repo is False


def test_detector_reports_probe_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _empty_dir(tmp_path)
    monkeypatch.setattr(
        detect_module,
        "inspect_working_tree",
        lambda *a, **k: gitinfo.GitState(
            branch="dev", head_sha="b" * 40, modified=["m.py"], untracked=["u.py"]
        ),
    )

    profile = ProjectDetector().detect(root)

    assert profile.git.is_repo is True
    assert profile.git.branch == "dev"
    assert profile.git.dirty is True
    assert profile.git.modified_files == ["m.py"]
    assert profile.git.untracked_files == ["u.py"]


# ------------------------------------------------------ malformed metadata handling


def test_git_file_pointer_must_resolve(tmp_path: Path) -> None:
    root = _empty_dir(tmp_path)
    (root / ".git").write_text("gitdir: /nonexistent/location\n", encoding="utf-8")

    assert gitinfo.resolve_git_dir(root) is None
    assert read_git_info(root) == GitInfo(is_repo=False)


def test_git_file_pointer_resolves_relative_directory(tmp_path: Path) -> None:
    actual = tmp_path / "real.git"
    actual.mkdir()
    root = _empty_dir(tmp_path)
    (root / ".git").write_text(f"gitdir: {os.path.relpath(actual, root)}\n", encoding="utf-8")

    assert gitinfo.resolve_git_dir(root) == actual.resolve()


@pytest.mark.parametrize(
    "body",
    [
        "no gitdir line here\n",
        "gitdir:\n",
        "@@@ not utf-8 @@@\n",
    ],
)
def test_malformed_git_file_pointer_degrades(tmp_path: Path, body: str) -> None:
    root = _empty_dir(tmp_path)
    (root / ".git").write_text(body, encoding="utf-8", errors="surrogateescape")

    assert gitinfo.resolve_git_dir(root) is None
    assert read_git_info(root) == GitInfo(is_repo=False)


def test_unreadable_git_pointer_file_degrades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _empty_dir(tmp_path)
    pointer = root / ".git"
    pointer.write_text("gitdir: somewhere\n", encoding="utf-8")
    real_read_text = Path.read_text

    def failing_read_text(self: Path, *args: object, **kwargs: object) -> str:
        if self == pointer:
            raise PermissionError("denied")
        return real_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", failing_read_text)

    assert gitinfo.resolve_git_dir(root) is None
    assert read_git_info(root) == GitInfo(is_repo=False)


def test_empty_commondir_degrades(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    (root / ".git" / "commondir").write_text("\n", encoding="utf-8")

    assert gitinfo.resolve_common_dir(root / ".git") is None
    assert read_git_info(root) == GitInfo(is_repo=False)


def test_missing_objects_directory_degrades(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    (root / ".git" / "objects").rename(root / ".git" / "objects-hidden")

    assert read_git_info(root) == GitInfo(is_repo=False)


def test_reftable_repository_degrades(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    (root / ".git" / "reftable").mkdir()

    assert read_git_info(root) == GitInfo(is_repo=False)


def test_symlinked_index_is_rejected(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    index = root / ".git" / "index"
    real = root / ".git" / "index.real"
    index.rename(real)
    index.symlink_to(real)

    assert read_git_info(root) == GitInfo(is_repo=False)


def test_directory_in_index_position_is_rejected(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    index = root / ".git" / "index"
    index.unlink()
    index.mkdir()

    assert read_git_info(root) == GitInfo(is_repo=False)


@pytest.mark.parametrize(
    "head",
    [
        "\n",
        "ref: ../../escape\n",
        "ref: refs/heads/../../escape\n",
        "not-a-ref-or-oid\n",
        "z" * 40 + "\n",
        "a" * 39 + "\n",
    ],
)
def test_malformed_head_degrades(tmp_path: Path, head: str) -> None:
    root = _repo(tmp_path / "proj")
    (root / ".git" / "HEAD").write_text(head, encoding="utf-8")

    assert read_git_info(root) == GitInfo(is_repo=False)


def test_branch_ref_outside_heads_has_no_branch_name(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    sha = _git(root, "rev-parse", "HEAD").strip()
    (root / ".git" / "refs" / "remotes").mkdir(parents=True, exist_ok=True)
    (root / ".git" / "refs" / "remotes" / "origin.py").mkdir(exist_ok=True)
    (root / ".git" / "refs" / "tags").mkdir(exist_ok=True)
    (root / ".git" / "refs" / "tags" / "v1").write_text(f"{sha}\n", encoding="utf-8")
    (root / ".git" / "HEAD").write_text("ref: refs/tags/v1\n", encoding="utf-8")

    info = read_git_info(root)

    assert info.is_repo is True
    assert info.branch is None
    assert info.head_sha == sha


def test_invalid_loose_ref_is_treated_as_unborn_history(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    branch_ref = root / ".git" / "refs" / "heads" / "main"
    branch_ref.write_text("not-a-hash\n", encoding="utf-8")

    info = read_git_info(root)

    # HEAD cannot be resolved, so nothing is claimed about the commit: the index is
    # reported as staged changes instead of pretending the tree is clean.
    assert info.is_repo is True
    assert info.branch == "main"
    assert info.head_sha is None
    assert info.dirty is True
    assert info.modified_files == ["app.py"]


def test_packed_refs_without_match_leaves_head_unknown(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    _git(root, "pack-refs", "--all")
    _git(root, "branch", "-m", "main", "trunk")
    # Recreate a HEAD pointing at a branch that no longer exists anywhere.
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    info = read_git_info(root)

    assert info.is_repo is True
    assert info.branch == "main"
    assert info.head_sha is None
    assert info.dirty is True
    assert info.modified_files == ["app.py"]


def test_packed_refs_ignore_comments_and_peeled_lines(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    sha = _git(root, "rev-parse", "HEAD").strip()
    _git(root, "pack-refs", "--all")
    packed = root / ".git" / "packed-refs"
    packed.write_text(
        f"# pack-refs with: peeled fully-peeled sorted\n\n^{'c' * 40}\n{sha} refs/heads/main\n",
        encoding="utf-8",
    )

    info = read_git_info(root)

    assert info.is_repo is True
    assert info.branch == "main"
    assert info.head_sha == sha


def test_broken_packed_refs_leave_head_unknown(tmp_path: Path) -> None:
    root = _repo(tmp_path / "proj")
    _git(root, "pack-refs", "--all")
    (root / ".git" / "packed-refs").write_text(
        "### only comments\nnot-a-hash refs/heads/main\n", encoding="utf-8"
    )

    info = read_git_info(root)

    assert info.is_repo is True
    assert info.head_sha is None


def test_unreadable_index_degrades(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path / "proj")
    real_lstat = Path.lstat

    def failing_lstat(self: Path, *args: object, **kwargs: object) -> os.stat_result:
        if self.name == "index":
            raise PermissionError("denied")
        return real_lstat(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "lstat", failing_lstat)

    assert read_git_info(root) == GitInfo(is_repo=False)


def test_probe_setup_failure_degrades(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path / "proj")

    def failing_copyfile(*args: object, **kwargs: object) -> str:
        raise OSError("disk full")

    monkeypatch.setattr(gitinfo.shutil, "copyfile", failing_copyfile)

    assert read_git_info(root) == GitInfo(is_repo=False)


def test_unreadable_head_file_degrades(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path / "proj")
    real_read_text = Path.read_text

    def failing_read_text(self: Path, *args: object, **kwargs: object) -> str:
        if self.name == "HEAD":
            raise PermissionError("denied")
        return real_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", failing_read_text)

    assert read_git_info(root) == GitInfo(is_repo=False)


# ------------------------------------------------------ porcelain parsing


def test_porcelain_parser_handles_renames_and_limits() -> None:
    raw = "R  new.py\0old.py\0 M a.py\0?? u.txt\0?? v.txt\0garbage\0?? w.txt\0"

    modified, untracked = gitinfo._parse_porcelain_z(raw, limit=2)

    assert modified == ["a.py", "new.py"]
    assert untracked == ["u.txt", "v.txt"]


def test_porcelain_parser_returns_sorted_clean_lists_for_empty_output() -> None:
    assert gitinfo._parse_porcelain_z("") == ([], [])
