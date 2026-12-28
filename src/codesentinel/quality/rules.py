"""Code quality rule pack."""

from __future__ import annotations

import ast
import builtins

from codesentinel.analyzers.rulekit import (
    FunctionRule,
    PatternRule,
    Rule,
    RuleContext,
    RuleHit,
    RuleMeta,
    call_name,
    line_span,
    walk_scoped,
)
from codesentinel.core.enums import FindingCategory, Language, Severity, ValidationMethod
from codesentinel.scanner.walker import SourceFile

_CAT = FindingCategory.QUALITY
_BUILTINS = {n for n in dir(builtins) if not n.startswith("_")}


def _meta(
    rid: str,
    title: str,
    severity: Severity,
    description: str,
    remediation: str,
    *,
    confidence: float = 0.85,
    autofix: bool = False,
    languages: tuple[Language, ...] = (Language.PYTHON,),
) -> RuleMeta:
    return RuleMeta(
        id=rid,
        title=title,
        category=_CAT,
        severity=severity,
        description=description,
        remediation=remediation,
        confidence=confidence,
        autofix=autofix,
        languages=languages,
        validation_method=ValidationMethod.STATIC_AST
        if languages == (Language.PYTHON,)
        else ValidationMethod.STATIC_PATTERN,
        tags=("quality",),
    )


def _q001_unused_import(
    tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext
) -> list[RuleHit]:
    imported: list[tuple[str, int, str]] = []  # (bound_name, line, raw_import_kind)
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                imported.append((bound, node.lineno, "import"))
        elif isinstance(node, ast.ImportFrom):
            if node.module == "__future__":
                continue
            for alias in node.names:
                if alias.name == "*":
                    return []  # star import makes usage analysis unreliable
                bound = alias.asname or alias.name
                imported.append((bound, node.lineno, "from"))
    if not imported:
        return []
    used: set[str] = set()
    for sub in ast.walk(tree):
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
            used.add(sub.id)
        elif isinstance(sub, ast.Attribute):
            cur: ast.AST = sub
            while isinstance(cur, ast.Attribute):
                cur = cur.value
            if isinstance(cur, ast.Name):
                used.add(cur.id)
    # String annotations (from __future__ import annotations) and __all__ re-exports count as usage.
    for sub in ast.walk(tree):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            for name, _, _ in imported:
                if name in used:
                    continue
                if name in sub.value:
                    used.add(name)
    hits: list[RuleHit] = []
    for bound, line, kind in imported:
        if bound in used:
            continue
        hits.append(
            RuleHit(
                line=line,
                message=f"Import '{bound}' is never used.",
                root_cause="Leftover import after refactoring.",
                impact="Dead dependency, slower import time, confusing module surface.",
                evidence={"name": bound, "kind": kind},
                confidence=0.85,
            )
        )
    return hits


def _q002_shadow_builtin(
    tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext
) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node, _ancestors in walk_scoped(tree):
        names: list[tuple[str, int, int]] = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for a in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
                names.append((a.arg, a.lineno, a.col_offset))
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    names.append((t.id, t.lineno, t.col_offset))
        for name, line, col in names:
            if name in _BUILTINS and name not in ("id", "type", "format", "filter", "map"):
                hits.append(
                    RuleHit(
                        line=line,
                        column=col,
                        message=f"Name '{name}' shadows the Python builtin of the same name.",
                        root_cause="Local variable/parameter uses a builtin name.",
                        impact="Builtin becomes unreachable in that scope; readers are confused.",
                        evidence={"name": name},
                        confidence=0.7,
                    )
                )
    return hits


def _complexity(fn: ast.AST) -> int:
    score = 1
    for node in ast.walk(fn):
        if isinstance(
            node,
            (
                ast.If,
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.ExceptHandler,
                ast.IfExp,
                ast.match_case,
            ),
        ):
            score += 1
        elif isinstance(node, ast.BoolOp):
            score += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            score += len(node.ifs) + 1
        elif isinstance(node, ast.Assert):
            score += 1
    return score


def _q003_complexity(
    tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext
) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            score = _complexity(node)
            if score > 15:
                hits.append(
                    RuleHit(
                        line=node.lineno,
                        column=node.col_offset,
                        message=f"Function '{node.name}' has cyclomatic complexity {score} (> 15); hard to test and maintain.",
                        root_cause="Many branches and boolean operators in one function.",
                        impact="High defect probability and test effort.",
                        evidence={"complexity": score, "function": node.name},
                    )
                )
    return hits


def _q004_long_function(
    tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext
) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start, end = line_span(node)
            length = end - start + 1
            if length > 80:
                hits.append(
                    RuleHit(
                        line=node.lineno,
                        column=node.col_offset,
                        end_line=end,
                        message=f"Function '{node.name}' is {length} lines long (> 80); consider splitting it.",
                        root_cause="Function has too many responsibilities.",
                        impact="Hard to review, test and reuse.",
                        evidence={"length": length},
                        confidence=0.7,
                    )
                )
    return hits


def _q005_missing_docstring(
    tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext
) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name.startswith("_"):
                continue
            start, end = line_span(node)
            if end - start < 12:
                continue
            if ast.get_docstring(node) is None:
                kind = "Class" if isinstance(node, ast.ClassDef) else "Public function"
                hits.append(
                    RuleHit(
                        line=node.lineno,
                        column=node.col_offset,
                        message=f"{kind} '{node.name}' has no docstring.",
                        root_cause="Missing documentation for a non-trivial public API.",
                        impact="Consumers must read the implementation to use it.",
                        evidence={"name": node.name},
                        confidence=0.6,
                    )
                )
    return hits


def _q007_open_encoding(
    tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext
) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or call_name(node) not in ("open", "io.open"):
            continue
        if any(kw.arg == "encoding" for kw in node.keywords):
            continue
        mode = None
        if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            mode = node.args[1].value
        for kw in node.keywords:
            if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                mode = kw.value.value
        if isinstance(mode, str) and "b" in mode:
            continue
        hits.append(
            RuleHit(
                line=node.lineno,
                column=node.col_offset,
                end_line=node.end_lineno,
                message="open() called without an explicit encoding; the default depends on the platform locale.",
                root_cause="Implicit text encoding.",
                impact="UnicodeDecodeError or mojibake on systems with non-UTF-8 locale.",
                evidence={"callee": "open"},
            )
        )
    return hits


PYTHON_RULES: list[Rule] = [
    FunctionRule(
        _meta(
            "CS-Q001",
            "Unused import",
            Severity.P3,
            "An imported module or name is never referenced.",
            "Remove the unused import.",
            autofix=True,
        ),
        _q001_unused_import,
    ),
    FunctionRule(
        _meta(
            "CS-Q002",
            "Shadowed builtin name",
            Severity.P4,
            "A variable or parameter shadows a Python builtin.",
            "Rename the variable.",
            confidence=0.7,
        ),
        _q002_shadow_builtin,
    ),
    FunctionRule(
        _meta(
            "CS-Q003",
            "High cyclomatic complexity",
            Severity.P3,
            "A function has more than 15 independent control-flow paths.",
            "Extract helper functions and simplify branching.",
        ),
        _q003_complexity,
    ),
    FunctionRule(
        _meta(
            "CS-Q004",
            "Function too long",
            Severity.P4,
            "A function body exceeds 80 lines.",
            "Split into smaller focused functions.",
            confidence=0.7,
        ),
        _q004_long_function,
    ),
    FunctionRule(
        _meta(
            "CS-Q005",
            "Missing docstring",
            Severity.P4,
            "A non-trivial public function/class has no docstring.",
            "Add a concise docstring describing purpose, args and return value.",
            confidence=0.6,
        ),
        _q005_missing_docstring,
    ),
    FunctionRule(
        _meta(
            "CS-Q007",
            "open() without explicit encoding",
            Severity.P3,
            "Text-mode open() without encoding relies on the platform locale.",
            "Pass encoding='utf-8' explicitly.",
            autofix=True,
        ),
        _q007_open_encoding,
    ),
]

_JS_LIKE = (Language.JAVASCRIPT, Language.TYPESCRIPT)

PATTERN_RULES: list[Rule] = [
    PatternRule(
        _meta(
            "CS-Q006",
            "Unresolved TODO/FIXME marker",
            Severity.P4,
            "Code contains a TODO/FIXME/HACK/XXX comment.",
            "Resolve the issue or link it to a tracked ticket.",
            confidence=0.95,
            languages=(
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
            ),
        ),
        r"#\s*(?:TODO|FIXME|HACK|XXX)\b[^\n]{0,100}|//\s*(?:TODO|FIXME|HACK|XXX)\b[^\n]{0,100}",
        "Unresolved marker comment: {match}",
    ),
    PatternRule(
        _meta(
            "CS-Q101",
            "var declaration in JavaScript/TypeScript",
            Severity.P4,
            "'var' is function-scoped and hoisted; prefer let/const.",
            "Replace var with let or const.",
            confidence=0.7,
            languages=_JS_LIKE,
        ),
        r"^\s*var\s+[A-Za-z_$][\w$]*\s*(?:=|;|,)",
        "Use let/const instead of var: {match}",
    ),
    PatternRule(
        _meta(
            "CS-Q102",
            "Loose equality comparison",
            Severity.P4,
            "'==' performs type coercion and hides bugs.",
            "Use '===' / '!==' (or Object.is).",
            confidence=0.6,
            languages=_JS_LIKE,
        ),
        r"[^=!<>]==[^=]|[^!]!=[^=]",
        "Loose equality comparison: {match}",
        skip_comments=True,
    ),
]


def pack() -> list[Rule]:
    return [*PYTHON_RULES, *PATTERN_RULES]


__all__ = ["pack"]
