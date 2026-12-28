"""Optional Tree-sitter call-site index. Names are syntax, not inferred runtime dispatch."""

from __future__ import annotations

import re
from importlib import import_module
from typing import Any

from pydantic import BaseModel, Field

from codesentinel.scanner.walker import FileInventory


class CallSite(BaseModel):
    path: str
    line: int
    caller: str
    callee: str


class CallIndex(BaseModel):
    sites: list[CallSite] = Field(default_factory=list)
    indexed: int = 0
    truncated: bool = False
    missing: list[str] = Field(default_factory=list)
    malformed: int = 0


_FUNCTIONS = frozenset(
    {
        "function_definition",
        "function_declaration",
        "method_declaration",
        "function_item",
        "method_definition",
        "function_expression",
        "arrow_function",
    }
)
_LOADERS = frozenset({"python", "javascript", "typescript", "go", "rust", "java"})
_NAME = re.compile(r"[\w$]+(?:(?:\.|::)[\w$]+)*")


def _parser(language: str, tsx: bool) -> Any:
    ts = import_module("tree_sitter")
    library = import_module("tree_sitter_" + language)
    grammar = "language"
    if language == "typescript":
        grammar = "language_tsx" if tsx else "language_typescript"
    return ts.Parser(ts.Language(getattr(library, grammar)()))


def _symbol(node: Any) -> str:
    if node is None or node.end_byte - node.start_byte > 120:
        return ""
    name = node.text.decode("utf-8", "replace")
    return name if _NAME.fullmatch(name) else ""


def index_calls(
    inventory: FileInventory, *, limit: int = 1500, byte_limit: int = 12_000_000
) -> CallIndex:
    index = CallIndex()
    cache: dict[tuple[str, bool], Any] = {}
    budget = byte_limit
    for sf in inventory.files:
        language = sf.language.value
        if language not in _LOADERS:
            continue
        key = (language, sf.rel_path.endswith(".tsx"))
        if key not in cache:
            try:
                cache[key] = _parser(*key)
            except (ImportError, AttributeError, ValueError, TypeError, OSError):
                cache[key] = None
                index.missing.append("tsx" if key[1] else language)
        if cache[key] is None:
            continue
        if sf.size > budget:
            index.truncated = True
            break
        budget -= sf.size
        try:
            root = cache[key].parse(sf.read_text().encode()).root_node
        except (OSError, ValueError):
            index.malformed += 1
            continue
        if root.has_error:
            index.malformed += 1
            continue
        index.indexed += 1
        todo = [(root, "<module>")]
        while todo:
            node, owner = todo.pop()
            if node.type in _FUNCTIONS:
                name = _symbol(node.child_by_field_name("name"))
                if not name and node.parent and node.parent.type == "variable_declarator":
                    name = _symbol(node.parent.child_by_field_name("name"))
                owner = name or "<anonymous>"
            if node.type in {"call", "call_expression", "method_invocation"}:
                target = _symbol(node.child_by_field_name("function"))
                if node.type == "method_invocation":
                    target = _symbol(node.child_by_field_name("name"))
                    obj = _symbol(node.child_by_field_name("object"))
                    if obj and target:
                        target = f"{obj}.{target}"
                if target:
                    if len(index.sites) >= limit:
                        index.truncated = True
                        return index
                    index.sites.append(
                        CallSite(
                            path=sf.rel_path,
                            line=node.start_point[0] + 1,
                            caller=owner,
                            callee=target,
                        )
                    )
            todo.extend((child, owner) for child in reversed(node.named_children))
    return index
