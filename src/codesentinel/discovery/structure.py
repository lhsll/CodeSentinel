"""Structure summary: language statistics and source-file breakdown."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from codesentinel.core.enums import Language
from codesentinel.core.models import LanguageStat
from codesentinel.discovery.languages import is_code_language
from codesentinel.scanner.walker import FileInventory


@dataclass
class StructureSummary:
    languages: list[LanguageStat]
    primary_language: Language
    total_files: int
    source_files: int
    total_lines: int
    test_file_count: int


def is_test_path(rel_path: str, patterns: list[str] | None = None) -> bool:
    import fnmatch

    parts = rel_path.split("/")
    name = parts[-1]
    if any(p in rel_path for p in ("tests/", "test/", "__tests__/", "spec/")):
        return True
    if name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py":
        return True
    if ".test." in name or ".spec." in name:
        return True
    return any(fnmatch.fnmatch(rel_path, pat) for pat in patterns or ())


def summarize_structure(
    inventory: FileInventory, test_patterns: list[str] | None = None
) -> StructureSummary:
    stats: dict[Language, list[int]] = defaultdict(lambda: [0, 0, 0])
    source_files = 0
    total_lines = 0
    test_files = 0
    for f in inventory.files:
        s = stats[f.language]
        s[0] += 1
        s[1] += f.lines
        s[2] += f.size
        total_lines += f.lines
        if is_code_language(f.language):
            source_files += 1
        if is_test_path(f.rel_path, test_patterns):
            test_files += 1
    languages = [
        LanguageStat(language=lang, files=v[0], lines=v[1], bytes=v[2]) for lang, v in stats.items()
    ]
    languages.sort(key=lambda s: (-s.lines, -s.files, s.language.value))
    primary = Language.OTHER
    code_langs = [s for s in languages if is_code_language(s.language)]
    if code_langs:
        primary = code_langs[0].language
    elif languages:
        primary = languages[0].language
    return StructureSummary(
        languages=languages,
        primary_language=primary,
        total_files=len(inventory.files),
        source_files=source_files,
        total_lines=total_lines,
        test_file_count=test_files,
    )
