"""Literal arithmetic, mapping and subscript operations."""

from __future__ import annotations

import ast

from codesentinel.analyzers.rulekit import RuleContext, RuleHit
from codesentinel.bughunter.literal_values import (
    _bound_names,
    _hit,
    _is_negative_number,
    _is_zero_number,
    _literal_int,
    _literal_number,
    _literal_scalar,
    _literal_type,
    _num_text,
    _sequence_kind_len,
)
from codesentinel.scanner.walker import SourceFile

# ---- CS-L007 incompatible literal '+' operand types ------------------------
_NUMERIC_TYPES = frozenset({"int", "float", "complex", "bool"})
_SAME_TYPE_PLUS = frozenset({"str", "bytes", "list", "tuple"})


def _plus_compatible(left: str, right: str) -> bool:
    if left in _NUMERIC_TYPES and right in _NUMERIC_TYPES:
        return True
    return left == right and left in _SAME_TYPE_PLUS


def _l007(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.Add):
            continue
        left_type = _literal_type(node.left)
        right_type = _literal_type(node.right)
        if left_type is None or right_type is None:
            continue
        if _plus_compatible(left_type, right_type):
            continue
        hits.append(
            _hit(
                node,
                f"Literal '+' combines incompatible types {left_type} and {right_type} and raises TypeError.",
                root_cause="Both operands are literals whose builtin types do not support addition together.",
                trigger_condition=f"Evaluating {left_type} + {right_type}.",
                impact="Guaranteed TypeError at runtime.",
                evidence={"operator": "+", "left_type": left_type, "right_type": right_type},
            )
        )
    return hits


# ---- CS-L008 literal sequence index out of bounds --------------------------
def _l008(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Subscript):
            continue
        sequence = _sequence_kind_len(node.value)
        if sequence is None:
            continue
        kind, length = sequence
        if length == 0:
            continue
        index = _literal_int(node.slice)
        if index is None or -length <= index < length:
            continue
        index_text = _num_text(index)
        hits.append(
            _hit(
                node,
                f"Index {index_text} is out of range for literal {kind} of length {length} and raises IndexError.",
                root_cause="The constant index is outside the literal sequence bounds.",
                trigger_condition=f"Subscripting a {kind} literal of length {length} with index {index_text}.",
                impact="Guaranteed IndexError at runtime.",
                evidence={"sequence": kind, "length": length, "index": index_text},
            )
        )
    return hits


# ---- CS-L009 missing constant key in literal dict lookup -------------------
def _l009(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Subscript) or not isinstance(node.value, ast.Dict):
            continue
        keys = node.value.keys
        if len(keys) > 256 or any(key is None for key in keys):
            continue
        lookup_ok, lookup = _literal_scalar(node.slice)
        if not lookup_ok:
            continue
        key_values: list[object] = []
        valid = True
        for key in keys:
            if key is None:
                valid = False
                break
            key_ok, key_value = _literal_scalar(key)
            if not key_ok:
                valid = False
                break
            key_values.append(key_value)
        if not valid or any(key_value == lookup for key_value in key_values):
            continue
        lookup_type = type(lookup).__name__
        hits.append(
            _hit(
                node,
                f"Literal dict lookup with key of type {lookup_type} is absent and raises KeyError.",
                root_cause="The constant lookup key does not match any constant key in the dict literal.",
                trigger_condition=f"Subscripting a literal dict of {len(key_values)} keys with a missing {lookup_type} key.",
                impact="Guaranteed KeyError at runtime.",
                evidence={"dict_size": len(key_values), "lookup_type": lookup_type},
            )
        )
    return hits


# ---- CS-L010 zero literal raised to a negative power -----------------------
def _l010(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    blocked = _bound_names(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            if not (_is_zero_number(node.left) and _is_negative_number(node.right)):
                continue
            exponent = _literal_number(node.right)
            exponent_text = _num_text(exponent) if exponent is not None else "negative"
            hits.append(
                _hit(
                    node,
                    f"Zero literal raised to negative exponent {exponent_text} raises ZeroDivisionError.",
                    root_cause="0 ** negative is undefined and Python raises ZeroDivisionError.",
                    trigger_condition=f"Evaluating 0 ** {exponent_text}.",
                    impact="Guaranteed ZeroDivisionError at runtime.",
                    evidence={"base": "0", "exponent": exponent_text},
                )
            )
        elif isinstance(node, ast.Call):
            func = node.func
            if not isinstance(func, ast.Name) or func.id != "pow" or func.id in blocked:
                continue
            if len(node.args) != 2 or node.keywords:
                continue
            if any(isinstance(arg, ast.Starred) for arg in node.args):
                continue
            if not (_is_zero_number(node.args[0]) and _is_negative_number(node.args[1])):
                continue
            exponent = _literal_number(node.args[1])
            exponent_text = _num_text(exponent) if exponent is not None else "negative"
            hits.append(
                _hit(
                    node,
                    f"pow(0, {exponent_text}) with a negative exponent raises ZeroDivisionError.",
                    root_cause="Raising zero to a negative exponent is undefined.",
                    trigger_condition=f"Calling pow(0, {exponent_text}).",
                    impact="Guaranteed ZeroDivisionError at runtime.",
                    evidence={"function": "pow", "base": "0", "exponent": exponent_text},
                )
            )
    return hits


# ---- CS-L011 negative literal shift count ----------------------------------
def _l011(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.LShift, ast.RShift)):
            shift = _literal_int(node.right)
            if shift is None or shift >= 0:
                continue
            op = "<<" if isinstance(node.op, ast.LShift) else ">>"
            shift_text = _num_text(shift)
            hits.append(
                _hit(
                    node,
                    f"Negative literal shift count {shift_text} in '{op}' raises ValueError.",
                    root_cause="Python shift counts cannot be negative.",
                    trigger_condition=f"Evaluating a '{op}' shift by {shift_text}.",
                    impact="Guaranteed ValueError at runtime.",
                    evidence={"operator": op, "shift": shift_text},
                )
            )
        elif isinstance(node, ast.AugAssign) and isinstance(node.op, (ast.LShift, ast.RShift)):
            shift = _literal_int(node.value)
            if shift is None or shift >= 0:
                continue
            op = "<<" if isinstance(node.op, ast.LShift) else ">>"
            shift_text = _num_text(shift)
            hits.append(
                _hit(
                    node,
                    f"Negative literal shift count {shift_text} in '{op}=' raises ValueError.",
                    root_cause="Python shift counts cannot be negative.",
                    trigger_condition=f"Executing a '{op}=' assignment by {shift_text}.",
                    impact="Guaranteed ValueError at runtime.",
                    evidence={"operator": f"{op}=", "shift": shift_text},
                )
            )
    return hits
