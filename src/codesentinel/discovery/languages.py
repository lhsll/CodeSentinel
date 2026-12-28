"""Language detection by file name, extension and shebang."""

from __future__ import annotations

from pathlib import PurePosixPath

from codesentinel.core.enums import Language

EXTENSION_MAP: dict[str, Language] = {
    ".py": Language.PYTHON,
    ".pyi": Language.PYTHON,
    ".pyx": Language.PYTHON,
    ".js": Language.JAVASCRIPT,
    ".mjs": Language.JAVASCRIPT,
    ".cjs": Language.JAVASCRIPT,
    ".jsx": Language.JAVASCRIPT,
    ".ts": Language.TYPESCRIPT,
    ".tsx": Language.TYPESCRIPT,
    ".mts": Language.TYPESCRIPT,
    ".cts": Language.TYPESCRIPT,
    ".go": Language.GO,
    ".java": Language.JAVA,
    ".rs": Language.RUST,
    ".c": Language.C,
    ".h": Language.C,
    ".cc": Language.CPP,
    ".cpp": Language.CPP,
    ".cxx": Language.CPP,
    ".hpp": Language.CPP,
    ".cs": Language.CSHARP,
    ".rb": Language.RUBY,
    ".php": Language.PHP,
    ".sh": Language.SHELL,
    ".bash": Language.SHELL,
    ".zsh": Language.SHELL,
    ".html": Language.HTML,
    ".htm": Language.HTML,
    ".css": Language.CSS,
    ".scss": Language.CSS,
    ".sql": Language.SQL,
    ".yaml": Language.YAML,
    ".yml": Language.YAML,
    ".json": Language.JSON,
    ".md": Language.MARKDOWN,
    ".mdx": Language.MARKDOWN,
    ".rst": Language.MARKDOWN,
}

FILENAME_MAP: dict[str, Language] = {
    "Dockerfile": Language.DOCKERFILE,
    "Containerfile": Language.DOCKERFILE,
    "Makefile": Language.OTHER,
}

# Languages we can analyze structurally (parsed or pattern-scanned as code).
CODE_LANGUAGES: frozenset[Language] = frozenset(
    {
        Language.PYTHON,
        Language.JAVASCRIPT,
        Language.TYPESCRIPT,
        Language.GO,
        Language.JAVA,
        Language.RUST,
        Language.C,
        Language.CPP,
        Language.CSHARP,
        Language.RUBY,
        Language.PHP,
        Language.SHELL,
    }
)

_SHEBANG_MAP = (
    ("python", Language.PYTHON),
    ("node", Language.JAVASCRIPT),
    ("bash", Language.SHELL),
    ("sh", Language.SHELL),
    ("ruby", Language.RUBY),
    ("php", Language.PHP),
)


def detect_language(path: str | PurePosixPath, head: str | None = None) -> Language:
    """Detect language from file name, extension, then shebang line."""
    p = PurePosixPath(path)
    name = p.name
    if name in FILENAME_MAP:
        return FILENAME_MAP[name]
    lower = name.lower()
    if lower.startswith("dockerfile"):
        return Language.DOCKERFILE
    ext = p.suffix.lower()
    if ext in EXTENSION_MAP:
        return EXTENSION_MAP[ext]
    if head and head.startswith("#!"):
        first = head.splitlines()[0].lower()
        for token, lang in _SHEBANG_MAP:
            if token in first:
                return lang
    return Language.OTHER


def is_code_language(language: Language) -> bool:
    return language in CODE_LANGUAGES


def count_lines(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)
