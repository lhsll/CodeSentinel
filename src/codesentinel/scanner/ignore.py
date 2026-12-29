"""Ignore handling based on .gitignore semantics plus safe defaults."""

from __future__ import annotations

from pathlib import Path

import pathspec

DEFAULT_IGNORES = (
    ".git/",
    ".hg/",
    ".svn/",
    "node_modules/",
    ".venv/",
    "venv/",
    "env/",
    "__pycache__/",
    "*.pyc",
    "*.pyo",
    ".mypy_cache/",
    ".ruff_cache/",
    ".pytest_cache/",
    ".tox/",
    "dist/",
    "build/",
    "*.egg-info/",
    ".next/",
    ".nuxt/",
    "coverage/",
    ".coverage",
    "htmlcov/",
    "vendor/",
    "target/",
    ".idea/",
    ".vscode/",
    "*.min.js",
    "*.min.css",
    "*.map",
    "*.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "poetry.lock",
    "uv.lock",
    "Cargo.lock",
    "go.sum",
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.gif",
    "*.ico",
    "*.pdf",
    "*.zip",
    "*.tar",
    "*.gz",
    "*.whl",
    "*.so",
    "*.dll",
    "*.dylib",
    "*.bin",
    "*.db",
    "*.sqlite",
    "*.sqlite3",
)

ScopedSpec = list[tuple[str, pathspec.PathSpec]]


class IgnoreRules:
    """Stack of pathspec matchers; supports nested .gitignore files while walking."""

    def __init__(self, root: Path, extra_patterns: list[str] | None = None) -> None:
        self.root = root
        patterns = list(DEFAULT_IGNORES) + list(extra_patterns or [])
        self._base = pathspec.PathSpec.from_lines("gitwildmatch", patterns)
        self._scoped: ScopedSpec = []

    def add_gitignore(self, directory: Path) -> None:
        gi = directory / ".gitignore"
        try:
            if gi.is_symlink() or not gi.is_file() or gi.stat().st_size > 256 * 1024:
                return
            # git accepts a leading UTF-8 BOM in .gitignore; keep the first rule effective.
            lines = gi.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except OSError:
            return
        rel = directory.relative_to(self.root).as_posix()
        prefix = "" if rel in ("", ".") else rel + "/"
        spec = pathspec.PathSpec.from_lines("gitwildmatch", lines)
        self._scoped.append((prefix, spec))

    def snapshot(self) -> ScopedSpec:
        return list(self._scoped)

    def is_ignored(self, rel_path: str, is_dir: bool, scoped: ScopedSpec | None = None) -> bool:
        probe = rel_path + "/" if is_dir else rel_path
        if self._base.match_file(probe):
            return True
        for prefix, spec in scoped if scoped is not None else self._scoped:
            if prefix and not rel_path.startswith(prefix):
                continue
            local = rel_path[len(prefix) :] if prefix else rel_path
            if not local:
                continue
            if spec.match_file(local + "/" if is_dir else local):
                return True
            if is_dir and spec.match_file(local):
                return True
        return False
