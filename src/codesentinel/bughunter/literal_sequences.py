"""Sequence and argument counts, zero steps and divisors."""

from __future__ import annotations

import ast

from codesentinel.analyzers.rulekit import RuleContext, RuleHit
from codesentinel.bughunter.literal_values import (
    _bound_names,
    _division_symbol,
    _empty_iterable_kind,
    _empty_sequence_kind,
    _hit,
    _is_text_or_fstring,
    _is_zero_number,
    _unpack_elements,
    _unpacking_mismatch,
)
from codesentinel.scanner.walker import SourceFile


# ---- CS-L001 max/min on empty literal without default ----------------------
def _l001(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    blocked = _bound_names(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Name) or func.id not in ("max", "min") or func.id in blocked:
            continue
        if len(node.args) != 1 or any(isinstance(arg, ast.Starred) for arg in node.args):
            continue
        if any(keyword.arg != "key" for keyword in node.keywords):
            continue
        kind = _empty_iterable_kind(node.args[0])
        if kind is None:
            continue
        hits.append(
            _hit(
                node,
                f"{func.id}() receives an empty {kind} literal with no default and always raises ValueError.",
                root_cause="Aggregating an empty literal iterable without a default value.",
                trigger_condition=f"Evaluating {func.id}() on the empty literal iterable.",
                impact="Guaranteed ValueError at runtime whenever this expression is reached.",
                evidence={"function": func.id, "iterable": kind, "length": 0},
            )
        )
    return hits


# ---- CS-L002 subscripting an empty literal sequence ------------------------
def _l002(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Subscript) or isinstance(node.slice, ast.Slice):
            continue
        kind = _empty_sequence_kind(node.value)
        if kind is None:
            continue
        hits.append(
            _hit(
                node,
                f"Subscripting an empty {kind} literal always raises IndexError.",
                root_cause="The literal sequence has zero elements, so no index can be valid.",
                trigger_condition="Evaluating the subscript expression on the empty literal.",
                impact="Guaranteed IndexError when the expression executes.",
                evidence={"sequence": kind, "length": 0, "context": type(node.ctx).__name__},
            )
        )
    return hits


# ---- CS-L003 constant zero divisor -----------------------------------------
def _l003(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    blocked = _bound_names(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            if not _is_zero_number(node.right):
                continue
            if isinstance(node.op, ast.Mod) and _is_text_or_fstring(node.left):
                continue
            op = _division_symbol(node.op)
            hits.append(
                _hit(
                    node,
                    f"Literal zero divisor in '{op}' expression always raises ZeroDivisionError.",
                    root_cause="The right operand of a division/modulo is the constant zero.",
                    trigger_condition=f"Evaluating the '{op}' expression with divisor 0.",
                    impact="Guaranteed ZeroDivisionError at runtime.",
                    evidence={"operator": op, "divisor": "0"},
                    confidence=0.8 if isinstance(node.op, ast.Mod) else 0.95,
                )
            )
        elif isinstance(node, ast.AugAssign) and isinstance(
            node.op, (ast.Div, ast.FloorDiv, ast.Mod)
        ):
            if not _is_zero_number(node.value):
                continue
            op = f"{_division_symbol(node.op)}="
            hits.append(
                _hit(
                    node,
                    f"Augmented '{op}' by a literal zero divisor always raises ZeroDivisionError.",
                    root_cause="The right operand of an augmented division/modulo is the constant zero.",
                    trigger_condition=f"Executing the '{op}' assignment with divisor 0.",
                    impact="Guaranteed ZeroDivisionError at runtime.",
                    evidence={"operator": op, "divisor": "0"},
                    confidence=0.8 if isinstance(node.op, ast.Mod) else 0.95,
                )
            )
        elif isinstance(node, ast.Call):
            func = node.func
            if not isinstance(func, ast.Name) or func.id != "divmod" or func.id in blocked:
                continue
            if len(node.args) != 2 or node.keywords:
                continue
            if any(isinstance(arg, ast.Starred) for arg in node.args):
                continue
            if not _is_zero_number(node.args[1]):
                continue
            hits.append(
                _hit(
                    node,
                    "divmod() with a literal zero divisor always raises ZeroDivisionError.",
                    root_cause="The second argument passed to divmod is the constant zero.",
                    trigger_condition="Calling divmod(x, 0).",
                    impact="Guaranteed ZeroDivisionError at runtime.",
                    evidence={"function": "divmod", "divisor": "0"},
                )
            )
    return hits


# ---- CS-L004 range with literal zero step ----------------------------------
def _l004(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    blocked = _bound_names(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Name) or func.id != "range" or func.id in blocked:
            continue
        if node.keywords or any(isinstance(arg, ast.Starred) for arg in node.args):
            continue
        if len(node.args) != 3 or not _is_zero_number(node.args[2]):
            continue
        hits.append(
            _hit(
                node,
                "range() with a literal zero step always raises ValueError.",
                root_cause="The third argument (step) of range() is the constant zero.",
                trigger_condition="Calling range(start, stop, 0).",
                impact="Guaranteed ValueError at runtime.",
                evidence={"function": "range", "positional_args": 3, "step": "0"},
            )
        )
    return hits


# ---- CS-L005 slice with literal zero step ----------------------------------
def _has_zero_step_slice(slice_node: ast.AST) -> bool:
    stack: list[ast.AST] = [slice_node]
    while stack:
        current = stack.pop()
        if isinstance(current, ast.Slice):
            if current.step is not None and _is_zero_number(current.step):
                return True
        elif isinstance(current, ast.Tuple):
            stack.extend(current.elts)
    return False


def _l005(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Subscript) or not _has_zero_step_slice(node.slice):
            continue
        hits.append(
            _hit(
                node,
                "Slice with a literal zero step always raises ValueError.",
                root_cause="The slice step evaluates to the constant zero.",
                trigger_condition="Evaluating a slice whose third component is 0.",
                impact="Guaranteed ValueError at runtime.",
                evidence={"slice_step": "0"},
            )
        )
    return hits


# ---- CS-L006 literal unpacking length mismatch -----------------------------
def _unpacking_hit(node: ast.AST, target: ast.AST, value: ast.AST) -> RuleHit | None:
    mismatch = _unpacking_mismatch(target, value)
    if mismatch is None:
        return None
    targets, values = mismatch
    return _hit(
        node,
        f"Unpacking {values} literal values into {targets} targets always raises ValueError.",
        root_cause="The literal sequence length does not match the number of unpacking targets.",
        trigger_condition=f"Executing an unpack assignment expecting {targets} values on {values} literals.",
        impact="Guaranteed ValueError at runtime.",
        evidence={"targets": targets, "values": values},
    )


def _l006(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                hit = _unpacking_hit(node, target, node.value)
                if hit is not None:
                    hits.append(hit)
                    break
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            hit = _unpacking_hit(node, node.target, node.value)
            if hit is not None:
                hits.append(hit)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            elements = _unpack_elements(node.iter)
            if elements is None:
                continue
            for element in elements:
                hit = _unpacking_hit(node, node.target, element)
                if hit is not None:
                    hits.append(hit)
                    break
    return hits
