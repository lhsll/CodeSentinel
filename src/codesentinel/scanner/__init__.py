"""File discovery: ignore rules, language detection and bounded inventory."""

from codesentinel.scanner.walker import FileInventory, SourceFile, walk_project

__all__ = ["FileInventory", "SourceFile", "walk_project"]
