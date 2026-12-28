"""Backward-compatible public facade for language detection."""

from codesentinel.core.languages import (
    CODE_LANGUAGES,
    EXTENSION_MAP,
    FILENAME_MAP,
    count_lines,
    detect_language,
    is_code_language,
)

__all__ = [
    "CODE_LANGUAGES",
    "EXTENSION_MAP",
    "FILENAME_MAP",
    "count_lines",
    "detect_language",
    "is_code_language",
]
