"""Non-executing literal interpretation, name binding and evidence construction."""

from __future__ import annotations

import ast

from codesentinel.analyzers.rulekit import RuleHit


def _collect_bound_names(tree: ast.Module, *, include_imports: bool) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.ExceptHandler):
            handler_name = node.name
            if handler_name:
                names.add(handler_name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            names.update(node.names)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names.add(node.rest)
        elif include_imports and isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
        elif include_imports and isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    names.add(alias.asname or alias.name)
    return names


def _bound_names(tree: ast.Module) -> set[str]:
    return _collect_bound_names(tree, include_imports=True)


def _literal_number(node: ast.AST) -> int | float | complex | None:
    sign = 1
    current = node
    while isinstance(current, ast.UnaryOp) and isinstance(current.op, (ast.UAdd, ast.USub)):
        if isinstance(current.op, ast.USub):
            sign = -sign
        current = current.operand
    if (
        isinstance(current, ast.Constant)
        and isinstance(current.value, (int, float, complex))
        and not isinstance(current.value, bool)
    ):
        return -current.value if sign < 0 else current.value
    return None


def _literal_int(node: ast.AST | None) -> int | None:
    if node is None:
        return None
    value = _literal_number(node)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _is_zero_number(node: ast.AST | None) -> bool:
    if node is None:
        return False
    value = _literal_number(node)
    return value is not None and value == 0


def _is_negative_number(node: ast.AST | None) -> bool:
    if node is None:
        return False
    value = _literal_number(node)
    if value is None or isinstance(value, complex):
        return False
    return value < 0


def _num_text(value: int | float | complex) -> str:
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) > 10**18:
        return "large_int"
    text = str(value)
    return text if len(text) <= 32 else text[:29] + "..."


def _hit(
    node: ast.AST,
    message: str,
    *,
    root_cause: str,
    trigger_condition: str,
    impact: str,
    evidence: dict[str, object],
    confidence: float | None = None,
) -> RuleHit:
    raw_line = getattr(node, "lineno", 1)
    line = raw_line if isinstance(raw_line, int) and raw_line >= 1 else 1
    raw_column = getattr(node, "col_offset", None)
    column = raw_column if isinstance(raw_column, int) else None
    raw_end = getattr(node, "end_lineno", None)
    end_line = raw_end if isinstance(raw_end, int) else None
    return RuleHit(
        line=line,
        column=column,
        end_line=end_line,
        message=message,
        root_cause=root_cause,
        trigger_condition=trigger_condition,
        impact=impact,
        evidence=evidence,
        confidence=confidence,
    )


def _empty_iterable_kind(node: ast.AST) -> str | None:
    if isinstance(node, ast.List) and not node.elts:
        return "list"
    if isinstance(node, ast.Tuple) and not node.elts:
        return "tuple"
    if isinstance(node, ast.Set) and not node.elts:
        return "set"
    if isinstance(node, ast.Dict) and not node.keys:
        return "dict"
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str) and not node.value:
            return "str"
        if isinstance(node.value, bytes) and not node.value:
            return "bytes"
    return None


def _empty_sequence_kind(node: ast.AST) -> str | None:
    kind = _empty_iterable_kind(node)
    if kind in ("list", "tuple", "str", "bytes"):
        return kind
    return None


def _sequence_kind_len(node: ast.AST) -> tuple[str, int] | None:
    if isinstance(node, ast.List):
        return "list", len(node.elts)
    if isinstance(node, ast.Tuple):
        return "tuple", len(node.elts)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            return "str", len(node.value)
        if isinstance(node.value, bytes):
            return "bytes", len(node.value)
    return None


def _unpack_elements(node: ast.AST) -> list[ast.expr] | None:
    if not isinstance(node, (ast.List, ast.Tuple)):
        return None
    if any(isinstance(element, ast.Starred) for element in node.elts):
        return None
    return node.elts


def _unpacking_mismatch(target: ast.AST, value: ast.AST) -> tuple[int, int] | None:
    stack: list[tuple[ast.AST, ast.AST]] = [(target, value)]
    while stack:
        current_target, current_value = stack.pop()
        if not isinstance(current_target, (ast.Tuple, ast.List)):
            continue
        if any(isinstance(element, ast.Starred) for element in current_target.elts):
            continue
        value_elements = _unpack_elements(current_value)
        if value_elements is None:
            continue
        if len(current_target.elts) != len(value_elements):
            return len(current_target.elts), len(value_elements)
        for target_element, value_element in zip(current_target.elts, value_elements, strict=False):
            if isinstance(target_element, (ast.Tuple, ast.List)):
                stack.append((target_element, value_element))
    return None


def _literal_scalar(node: ast.AST) -> tuple[bool, object]:
    number = _literal_number(node)
    if number is not None:
        return True, number
    if isinstance(node, ast.Constant):
        value = node.value
        if isinstance(value, (str, bytes, bool)) or value is None:
            return True, value
    return False, None


def _literal_type(node: ast.AST) -> str | None:
    number = _literal_number(node)
    if number is not None:
        if isinstance(number, complex):
            return "complex"
        if isinstance(number, float):
            return "float"
        return "int"
    if isinstance(node, ast.Constant):
        value = node.value
        if isinstance(value, bool):
            return "bool"
        if value is None:
            return "None"
        if isinstance(value, str):
            return "str"
        if isinstance(value, bytes):
            return "bytes"
        return None
    if isinstance(node, ast.List):
        return "list"
    if isinstance(node, ast.Tuple):
        return "tuple"
    if isinstance(node, ast.Dict):
        return "dict"
    if isinstance(node, ast.Set):
        return "set"
    return None


def _is_text_or_fstring(node: ast.AST) -> bool:
    if isinstance(node, ast.JoinedStr):
        return True
    return isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))


def _division_symbol(op: ast.operator) -> str:
    if isinstance(op, ast.Div):
        return "/"
    if isinstance(op, ast.FloorDiv):
        return "//"
    return "%"
