"""Project discovery: detection, manifests, structure and dependency graph.

Exports are resolved lazily so that ``codesentinel.discovery.languages`` can be
imported by the scanner without triggering a circular import.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "ProjectDetector",
    "build_architecture_map",
    "detect_language",
    "is_code_language",
    "quick_scan",
    "read_git_info",
    "summarize_structure",
]


def __getattr__(name: str) -> Any:
    if name in ("ProjectDetector", "quick_scan", "read_git_info"):
        from codesentinel.discovery import detect

        return getattr(detect, name)
    if name == "build_architecture_map":
        from codesentinel.discovery.graph import build_architecture_map

        return build_architecture_map
    if name in ("detect_language", "is_code_language"):
        from codesentinel.discovery import languages

        return getattr(languages, name)
    if name == "summarize_structure":
        from codesentinel.discovery.structure import summarize_structure

        return summarize_structure
    raise AttributeError(f"module 'codesentinel.discovery' has no attribute {name!r}")
