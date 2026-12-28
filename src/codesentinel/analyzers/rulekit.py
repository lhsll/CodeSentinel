"""Rule framework shared by the built-in rule packs (bug hunter, security, perf, quality)."""

from __future__ import annotations

import ast
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from codesentinel.core.enums import FindingCategory, Language, Severity, ValidationMethod
from codesentinel.core.models import CodeLocation, Evidence, FindingDraft
from codesentinel.scanner.walker import SourceFile

MAX_SNIPPET = 300


def snippet_line(text: str, line: int) -> str | None:
    lines = text.splitlines()
    if 1 <= line <= len(lines):
        s = lines[line - 1].strip()
        return s[:MAX_SNIPPET]
    return None


@dataclass(frozen=True)
class RuleMeta:
    id: str
    title: str
    category: FindingCategory
    severity: Severity
    description: str
    remediation: str = ""
    cwe: str | None = None
    languages: tuple[Language, ...] = (Language.PYTHON,)
    confidence: float = 0.9
    validation_method: ValidationMethod = ValidationMethod.STATIC_AST
    autofix: bool = False
    tags: tuple[str, ...] = ()


@dataclass
class RuleHit:
    line: int
    message: str
    column: int | None = None
    end_line: int | None = None
    snippet: str | None = None
    root_cause: str | None = None
    trigger_condition: str | None = None
    impact: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    confidence: float | None = None
    severity: Severity | None = None
    remediation: str | None = None

    def to_draft(self, meta: RuleMeta, sf: SourceFile, text: str, source: str) -> FindingDraft:
        snippet = self.snippet if self.snippet is not None else snippet_line(text, self.line)
        evidence = [
            Evidence(
                kind="code",
                description="matched source line",
                snippet=snippet,
                location=CodeLocation(path=sf.rel_path, line=self.line, column=self.column),
            )
        ]
        if self.evidence:
            evidence.append(
                Evidence(
                    kind="code"
                    if meta.validation_method == ValidationMethod.STATIC_PATTERN
                    else "ast",
                    description="rule evidence",
                    data=self.evidence,
                )
            )
        return FindingDraft(
            rule_id=meta.id,
            title=meta.title,
            category=meta.category,
            severity=self.severity or meta.severity,
            confidence=self.confidence if self.confidence is not None else meta.confidence,
            location=CodeLocation(
                path=sf.rel_path,
                line=max(1, self.line),
                column=self.column,
                end_line=self.end_line,
            ),
            message=self.message,
            snippet=snippet,
            root_cause=self.root_cause or meta.description,
            trigger_condition=self.trigger_condition,
            impact=self.impact,
            remediation=self.remediation or meta.remediation or None,
            cwe=meta.cwe,
            tags=list(meta.tags),
            source=source,
            validation_method=meta.validation_method,
            evidence=evidence,
        )


class RuleContext:
    """A file's rules are contiguous; keep one AST, never an entire project's trees."""

    def __init__(self) -> None:
        self._active: SourceFile | None = None
        self._tree: ast.Module | None = None

    def tree(self, sf: SourceFile) -> ast.Module | None:
        if sf is not self._active:
            try:
                self._tree = ast.parse(sf.read_text(), filename=sf.rel_path)
            except (SyntaxError, ValueError, RecursionError):
                self._tree = None
            self._active = sf
        return self._tree


class Rule(ABC):
    meta: RuleMeta

    @abstractmethod
    def check(self, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
        """Inspect a single file and return hits."""


class PythonAstRule(Rule):
    """Convenience base: subclasses implement ``visit`` with a parsed AST."""

    def check(self, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
        if sf.language is not Language.PYTHON:
            return []
        tree = ctx.tree(sf)
        if tree is None:
            return []
        return self.visit(tree, sf, text, ctx)

    @abstractmethod
    def visit(self, tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
        """Return hits for one parsed Python module."""


class FunctionRule(PythonAstRule):
    def __init__(
        self,
        meta: RuleMeta,
        fn: Callable[[ast.Module, SourceFile, str, RuleContext], list[RuleHit]],
    ) -> None:
        self.meta = meta
        self._fn = fn

    def visit(self, tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
        return self._fn(tree, sf, text, ctx)


class PatternRule(Rule):
    """Regex-based rule for any text file. Patterns must be linear-time (no nested quantifiers)."""

    def __init__(
        self,
        meta: RuleMeta,
        pattern: str,
        message: str,
        *,
        flags: int = 0,
        file_filter: Callable[[SourceFile], bool] | None = None,
        hit_filter: Callable[[re.Match[str], str, SourceFile], bool] | None = None,
        skip_comments: bool = False,
        impact: str | None = None,
        root_cause: str | None = None,
    ) -> None:
        self.meta = meta
        self._regex = re.compile(pattern, flags)
        self._message = message
        self._file_filter = file_filter
        self._hit_filter = hit_filter
        self._skip_comments = skip_comments
        self._impact = impact
        self._root_cause = root_cause

    def check(self, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
        if self.meta.languages and sf.language not in self.meta.languages:
            return []
        if self._file_filter and not self._file_filter(sf):
            return []
        hits: list[RuleHit] = []
        cursor, line, start = 0, 1, 0
        comment_line = 0
        lines: list[str] | None = None
        # Move forward once rather than recounting all prior lines for every hit.
        for m in self._regex.finditer(text):
            line += text.count("\n", cursor, m.start())
            start = max(start, text.rfind("\n", cursor, m.start()) + 1)
            cursor = m.start()
            if self._skip_comments and (line == comment_line or _COMMENT.match(text, start)):
                comment_line = line
                continue
            if self._hit_filter and not self._hit_filter(m, text, sf):
                continue
            if lines is None:
                lines = text.split("\n")
            hits.append(
                RuleHit(
                    line=line,
                    column=m.start() - start,
                    snippet=lines[line - 1].strip()[:MAX_SNIPPET],
                    message=self._message.format(match=m.group(0)[:80]),
                    impact=self._impact,
                    root_cause=self._root_cause,
                    evidence={"pattern": self._regex.pattern[:120]},
                )
            )
        return hits


_COMMENT = re.compile(r"[ \t]*(?:#|//|/\*|\*|--)")


# ---- AST helpers ---------------------------------------------------------


def walk_scoped(tree: ast.AST) -> Iterator[tuple[ast.AST, list[ast.AST]]]:
    """Yield (node, ancestors) for every node (ancestors ordered outermost-first)."""

    def _walk(node: ast.AST, stack: list[ast.AST]) -> Iterator[tuple[ast.AST, list[ast.AST]]]:
        yield node, stack
        for child in ast.iter_child_nodes(node):
            stack.append(node)
            yield from _walk(child, stack)
            stack.pop()

    yield from _walk(tree, [])


def enclosing_function(ancestors: list[ast.AST]) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    for node in reversed(ancestors):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node
    return None


def call_name(node: ast.Call) -> str:
    func = node.func
    parts: list[str] = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.append(func.id)
    return ".".join(reversed(parts))


def is_const_str(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def name_is(node: ast.AST, *names: str) -> bool:
    return isinstance(node, ast.Name) and node.id in names


def parents_map(tree: ast.AST) -> dict[int, ast.AST]:
    parents: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent
    return parents


def line_span(node: ast.AST) -> tuple[int, int]:
    start = getattr(node, "lineno", 1)
    end = getattr(node, "end_lineno", start) or start
    return start, end
