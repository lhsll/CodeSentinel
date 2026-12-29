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


_TEST_DIR_NAMES = frozenset({"tests", "test", "spec", "__tests__"})
_TEST_NAME_SUFFIXES = (
    "_test.py",
    "_test.go",
    "_test.rs",
    "_test.js",
    "_test.ts",
    "_test.mjs",
    "_test.rb",
    "_spec.rb",
    "_spec.js",
    "_spec.ts",
    "Test.java",
    "Tests.java",
    "Test.php",
)


def is_test_path(rel_path: str, patterns: list[str] | None = None) -> bool:
    import fnmatch

    parts = [part for part in rel_path.split("/") if part]
    if not parts:
        return False
    name = parts[-1]
    # Only whole directory segments count: "src/latest/app.py" is source, "tests/app.py" is a test.
    if any(part in _TEST_DIR_NAMES for part in parts[:-1]):
        return True
    if name.startswith("test_") or name == "conftest.py" or name.endswith(_TEST_NAME_SUFFIXES):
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
