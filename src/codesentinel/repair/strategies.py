"""Deterministic, rule-specific repair strategies (no model required)."""

from __future__ import annotations

import ast
import re
from collections.abc import Callable

from codesentinel.core.models import FindingDraft


class StrategyResult:
    def __init__(self, new_text: str | None, description: str, ok: bool | None = None) -> None:
        self.new_text = new_text
        self.description = description
        self.ok = ok if ok is not None else (new_text is not None)


def _line_bounds(text: str, line_no: int) -> tuple[int, int] | None:
    lines = text.splitlines(keepends=True)
    if not 1 <= line_no <= len(lines):
        return None
    start = sum(len(x) for x in lines[: line_no - 1])
    return start, start + len(lines[line_no - 1])


def _replace_line(text: str, line_no: int, new_line: str) -> str | None:
    bounds = _line_bounds(text, line_no)
    if bounds is None:
        return None
    start, end = bounds
    old = text[start:end]
    suffix = "\n" if old.endswith("\n") else ""
    return text[:start] + new_line.rstrip("\n") + suffix + text[end:]


def _parses(text: str) -> bool:
    try:
        ast.parse(text)
        return True
    except SyntaxError:
        return False


def _fix_none_comparison(text: str, finding: FindingDraft) -> StrategyResult:
    bounds = _line_bounds(text, finding.location.line)
    if bounds is None:
        return StrategyResult(None, "line out of range")
    start, end = bounds
    line = text[start:end]
    new_line = re.sub(r"(?<![\w.])==\s*None\b", "is None", line)
    new_line = re.sub(r"(?<![\w.])!=\s*None\b", "is not None", new_line)
    new_line = re.sub(r"\bNone\s*==\s*", "None is ", new_line)
    new_line = re.sub(r"\bNone\s*!=\s*", "None is not ", new_line)
    if new_line == line:
        return StrategyResult(None, "no None comparison found on the reported line")
    new_text = text[:start] + new_line + text[end:]
    return StrategyResult(new_text, "replace equality comparison with None with 'is'/'is not'")


def _fix_bare_except(text: str, finding: FindingDraft) -> StrategyResult:
    bounds = _line_bounds(text, finding.location.line)
    if bounds is None:
        return StrategyResult(None, "line out of range")
    start, end = bounds
    line = text[start:end]
    m = re.match(r"^(\s*)except\s*:(.*)$", line.rstrip("\n"))
    if not m:
        return StrategyResult(None, "line is not a bare except")
    new_line = f"{m.group(1)}except Exception:{m.group(2)}" + ("\n" if line.endswith("\n") else "")
    new_text = text[:start] + new_line + text[end:]
    return StrategyResult(new_text, "narrow bare except to 'except Exception:'")


def _fix_open_encoding(text: str, finding: FindingDraft) -> StrategyResult:
    bounds = _line_bounds(text, finding.location.line)
    if bounds is None:
        return StrategyResult(None, "line out of range")
    start, end = bounds
    line = text[start:end]
    m = re.search(r"\bopen\s*\(([^()]*)\)", line)
    if not m:
        return StrategyResult(None, "no single-line open(...) call found on the reported line")
    args = m.group(1)
    try:
        call = ast.parse(m.group(), mode="eval").body
    except SyntaxError:
        return StrategyResult(None, "invalid call")
    if not isinstance(call, ast.Call):
        return StrategyResult(None, "not a call")
    options = {arg.arg: arg.value for arg in call.keywords}
    if "encoding" in options or len(call.args) >= 4:
        return StrategyResult(None, "encoding already specified")
    if None in options or any(isinstance(arg, ast.Starred) for arg in call.args):
        return StrategyResult(None, "ambiguous arguments")
    mode = call.args[1] if len(call.args) > 1 else options.get("mode", ast.Constant(value="r"))
    if not isinstance(mode, ast.Constant) or not isinstance(mode.value, str):
        return StrategyResult(None, "dynamic mode")
    if "b" in mode.value:
        return StrategyResult(None, "binary mode does not need a text encoding")
    if not args.strip():
        replacement = "open(encoding='utf-8')"
    else:
        replacement = f"open({args.rstrip()}, encoding='utf-8')"
    new_line = line[: m.start()] + replacement + line[m.end() :]
    new_text = text[:start] + new_line + text[end:]
    return StrategyResult(new_text, "add encoding='utf-8' to open()")


def _fix_unused_import(text: str, finding: FindingDraft) -> StrategyResult:
    bounds = _line_bounds(text, finding.location.line)
    if bounds is None:
        return StrategyResult(None, "line out of range")
    start, end = bounds
    line = text[start:end]
    name = None
    for ev in finding.evidence:
        if ev.kind == "ast" and isinstance(ev.data, dict) and ev.data.get("name"):
            name = str(ev.data["name"])
            break
    if name is None:
        m = re.search(r"Import '([^']+)' is never used", finding.message)
        name = m.group(1) if m else None
    if name is None:
        return StrategyResult(None, "cannot determine the imported name")
    stripped = line.strip()
    new_line: str | None = None
    if stripped.startswith("import "):
        body = stripped[len("import ") :].strip()
        parts = [p.strip() for p in body.split(",")]
        kept = []
        for part in parts:
            alias = part.split(" as ")[-1].strip() if " as " in part else part.split(".")[0].strip()
            if alias != name:
                kept.append(part)
        if kept:
            new_line = line[: len(line) - len(line.lstrip())] + "import " + ", ".join(kept) + "\n"
        else:
            new_line = ""
    elif stripped.startswith("from ") and " import " in stripped:
        head, _, tail = stripped.partition(" import ")
        # Handle parentheses or trailing comments conservatively: only simple single-line imports.
        if any(ch in tail for ch in "()#"):
            return StrategyResult(None, "complex from-import; manual edit recommended")
        parts = [p.strip() for p in tail.split(",")]
        kept = []
        for part in parts:
            alias = part.split(" as ")[-1].strip() if " as " in part else part.strip()
            if alias != name:
                kept.append(part)
        if kept:
            new_line = line[: len(line) - len(line.lstrip())] + f"{head} import {', '.join(kept)}\n"
        else:
            new_line = ""
    else:
        return StrategyResult(None, "line is not a simple import statement")
    new_text = text[:start] + new_line + text[end:]
    if new_line == "":
        # Collapse the resulting double blank line at the top of the file.
        new_text = re.sub(r"\n{3,}", "\n\n", new_text)
    return StrategyResult(new_text, f"remove unused import '{name}'")


_LITERAL_REPLACEMENTS = {"list()": "[]", "dict()": "{}"}


def _default_literal(node: ast.AST) -> str:
    try:
        text = ast.unparse(node)
    except Exception:  # pragma: no cover - defensive
        return "None"
    return _LITERAL_REPLACEMENTS.get(text, text)


def _fix_mutable_default(text: str, finding: FindingDraft) -> StrategyResult:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return StrategyResult(None, "file does not parse")
    target_line = finding.location.line
    func: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start, end = node.lineno, node.end_lineno or node.lineno
            if start <= target_line <= end or start == target_line:
                func = node
                break
    if func is None:
        return StrategyResult(None, "enclosing function not found")
    lines = text.splitlines(keepends=True)
    args = [*func.args.posonlyargs, *func.args.args]
    defaults = list(func.args.defaults)
    offset = len(args) - len(defaults)
    candidates: list[tuple[str, ast.expr]] = [
        (args[offset + i].arg, default) for i, default in enumerate(defaults)
    ]
    for kwarg, kw_default in zip(func.args.kwonlyargs, func.args.kw_defaults, strict=False):
        if kw_default is not None:
            candidates.append((kwarg.arg, kw_default))
    mutable: list[tuple[str, ast.expr]] = []
    for name, default in candidates:
        if isinstance(
            default, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)
        ) or (
            isinstance(default, ast.Call)
            and ast.unparse(default.func) in ("list", "dict", "set", "bytearray")
        ):
            mutable.append((name, default))
    if not mutable:
        return StrategyResult(None, "no mutable default argument found in function")
    edits: list[tuple[int, int, int, str]] = []  # (line_no, col_start, col_end, replacement)
    inits: list[str] = []
    for name, default in mutable:
        if default.lineno != default.end_lineno:
            return StrategyResult(None, "multi-line default expression is not auto-fixable")
        edits.append((default.lineno, default.col_offset, default.end_col_offset or 0, "None"))
        inits.append(f"if {name} is None:\n    {name} = {_default_literal(default)}")
    # Apply default replacements from the end of the file backwards.
    new_lines = list(lines)
    for line_no, c_start, c_end, repl in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        line = new_lines[line_no - 1]
        new_lines[line_no - 1] = line[:c_start] + repl + line[c_end:]
    # Find insertion point: first body statement after docstring.
    body = func.body
    insert_index = 0
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        insert_index = 1
    if insert_index < len(body):
        first_stmt = body[insert_index]
        indent = " " * first_stmt.col_offset
        insert_at = first_stmt.lineno - 1
    else:
        indent = " " * body[0].col_offset
        insert_at = body[0].end_lineno or body[0].lineno
        if not new_lines[insert_at - 1].endswith("\n"):
            new_lines[insert_at - 1] += "\n"
    block = "".join(f"{indent}{line}\n" for init in inits for line in init.split("\n"))
    new_lines.insert(insert_at, block)
    new_text = "".join(new_lines)
    if not _parses(new_text):
        return StrategyResult(None, "generated patch does not parse")
    return StrategyResult(
        new_text, "replace mutable default with None and initialise inside the function"
    )


StrategyFn = Callable[[str, FindingDraft], StrategyResult]

STRATEGIES: dict[str, StrategyFn] = {
    "CS-B001": _fix_mutable_default,
    "CS-B002": _fix_bare_except,
    "CS-B003": _fix_none_comparison,
    "CS-Q001": _fix_unused_import,
    "CS-Q007": _fix_open_encoding,
}


def get_strategy(rule_id: str) -> StrategyFn | None:
    return STRATEGIES.get(rule_id)


def supports_autofix(rule_id: str) -> bool:
    return rule_id in STRATEGIES


def apply_strategy(rule_id: str, text: str, finding: FindingDraft) -> StrategyResult | None:
    fn = get_strategy(rule_id)
    if fn is None:
        return None
    result = fn(text, finding)
    if result.new_text is not None and result.new_text == text:
        return StrategyResult(None, "strategy produced no change")
    if (
        result.new_text is not None
        and finding.location.path.endswith(".py")
        and not _parses(result.new_text)
    ):
        return StrategyResult(None, "strategy produced invalid Python")
    return result
