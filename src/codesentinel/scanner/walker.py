"""Bounded, symlink-safe project walker producing a file inventory."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from stat import S_ISREG

from codesentinel.core.enums import Language
from codesentinel.core.input_policy import exclude_local_file
from codesentinel.core.languages import count_lines, detect_language
from codesentinel.scanner.ignore import IgnoreRules, ScopedSpec

_BINARY_PROBE_BYTES = 8192


@dataclass(frozen=True)
class SourceFile:
    path: Path
    rel_path: str
    language: Language
    size: int
    sha256: str
    lines: int
    is_binary: bool = False

    def read_text(self) -> str:
        data = _read_regular(self.path, self.size)
        if self.sha256 and hashlib.sha256(data).hexdigest() != self.sha256:
            raise OSError("source changed after inventory; rescan required")
        return data.decode("utf-8", errors="replace").lstrip("\ufeff")


def _read_regular(path: Path, expected: int) -> bytes:
    """File size and evidence are a snapshot, not permission to read arbitrary bytes."""
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not S_ISREG(info.st_mode) or info.st_size != expected:
            raise OSError("file type or length changed during scan")
        data = stream.read(expected + 1)
    if len(data) != expected:
        raise OSError("file length changed during scan")
    return data


@dataclass
class FileInventory:
    root: Path
    files: list[SourceFile] = field(default_factory=list)
    skipped_large: list[str] = field(default_factory=list)
    skipped_binary: list[str] = field(default_factory=list)
    truncated: bool = False
    warnings: list[str] = field(default_factory=list)
    total_bytes: int = 0

    def by_language(self, language: Language) -> list[SourceFile]:
        return [f for f in self.files if f.language is language]

    def get(self, rel_path: str) -> SourceFile | None:
        for f in self.files:
            if f.rel_path == rel_path:
                return f
        return None


def _is_binary(head: bytes) -> bool:
    return b"\x00" in head


def walk_project(
    root: Path,
    *,
    max_files: int = 5000,
    max_file_bytes: int = 1_000_000,
    extra_ignores: list[str] | None = None,
) -> FileInventory:
    """Walk ``root`` and return a deterministic, bounded inventory of files."""
    root = Path(root).resolve()
    inventory = FileInventory(root=root)
    if not root.is_dir():
        inventory.warnings.append(f"project root is not a directory: {root}")
        return inventory

    rules = IgnoreRules(root, extra_ignores)
    rules.add_gitignore(root)

    def _walk(directory: Path, scoped: ScopedSpec) -> None:
        if inventory.truncated:
            return
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError as exc:
            inventory.warnings.append(f"cannot list {directory}: {exc}")
            return
        for entry in entries:
            if inventory.truncated:
                return
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError:
                continue
            if not (is_dir or is_file):
                continue  # symlinks, sockets, fifos
            rel = Path(entry.path).relative_to(root).as_posix()
            if exclude_local_file(entry.name) or rules.is_ignored(rel, is_dir, scoped):
                continue
            if is_dir:
                if entry.name == ".git":
                    continue
                before = len(rules._scoped)
                rules.add_gitignore(Path(entry.path))
                _walk(Path(entry.path), rules.snapshot())
                del rules._scoped[before:]
                continue
            try:
                size = entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
            if size > max_file_bytes:
                inventory.skipped_large.append(rel)
                continue
            try:
                data = _read_regular(Path(entry.path), size)
                if _is_binary(data[:_BINARY_PROBE_BYTES]):
                    inventory.skipped_binary.append(rel)
                    continue
            except OSError as exc:
                inventory.warnings.append(f"cannot read {rel}: {exc}")
                continue
            # Match SourceFile.read_text(): a leading BOM must not hide a shebang line.
            text = data.decode("utf-8", errors="replace").lstrip("\ufeff")
            language = detect_language(rel, text[:200])
            if len(inventory.files) >= max_files:
                inventory.truncated = True
                inventory.warnings.append(f"file limit reached ({max_files}); inventory truncated")
                return
            inventory.files.append(
                SourceFile(
                    path=Path(entry.path),
                    rel_path=rel,
                    language=language,
                    size=len(data),
                    sha256=hashlib.sha256(data).hexdigest(),
                    lines=count_lines(text),
                )
            )
            inventory.total_bytes += len(data)

    _walk(root, rules.snapshot())
    inventory.files.sort(key=lambda f: f.rel_path)
    return inventory
