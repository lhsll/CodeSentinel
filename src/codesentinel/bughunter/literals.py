"""Literal-focused Python bug hunter rules.

Rules only report constructs whose failure follows from literal syntax and
standard Python semantics: no data-flow inference, no code execution, and no
eval. Builtin calls are ignored when the builtin name is bound anywhere in the
file, which suppresses shadowing false positives.
"""

from __future__ import annotations

import ast

from codesentinel.analyzers.rulekit import FunctionRule, Rule, RuleContext, RuleHit, RuleMeta
from codesentinel.core.enums import FindingCategory, Language, Severity, ValidationMethod
from codesentinel.scanner.walker import SourceFile

_CAT = FindingCategory.BUG


def _meta(
    rid: str,
    title: str,
    severity: Severity,
    description: str,
    remediation: str,
    *,
    confidence: float = 0.95,
    tags: tuple[str, ...] = ("literal",),
) -> RuleMeta:
    return RuleMeta(
        id=rid,
        title=title,
        category=_CAT,
        severity=severity,
        description=description,
        remediation=remediation,
        languages=(Language.PYTHON,),
        confidence=confidence,
        validation_method=ValidationMethod.STATIC_AST,
        tags=tags,
    )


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
        for target_element, value_element in zip(
            current_target.elts, value_elements, strict=False
        ):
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


# ---- CS-L012 invalid literal date/time construction ------------------------
_DATETIME_FIELDS: dict[str, tuple[str, ...]] = {
    "date": ("year", "month", "day"),
    "datetime": ("year", "month", "day", "hour", "minute", "second", "microsecond"),
    "time": ("hour", "minute", "second", "microsecond"),
}
_TIME_LIMITS = {"hour": 23, "minute": 59, "second": 59, "microsecond": 999999}


def _datetime_bindings(tree: ast.Module) -> tuple[dict[str, str], set[str]]:
    mapping: dict[str, str] = {}
    ambiguous: set[str] = set()
    for statement in tree.body:
        entries: list[tuple[str, str]] = []
        if isinstance(statement, ast.Import):
            for alias in statement.names:
                if alias.name == "datetime":
                    entries.append((alias.asname or "datetime", "module:datetime"))
        elif (
            isinstance(statement, ast.ImportFrom)
            and statement.level == 0
            and statement.module == "datetime"
        ):
            for alias in statement.names:
                if alias.name in ("date", "datetime", "time"):
                    entries.append((alias.asname or alias.name, f"class:{alias.name}"))
        for local, target in entries:
            existing = mapping.get(local)
            if existing is not None and existing != target:
                ambiguous.add(local)
            else:
                mapping[local] = target
    for local in ambiguous:
        mapping.pop(local, None)
    return mapping, _collect_bound_names(tree, include_imports=False)


def _datetime_constructor(
    call: ast.Call, mapping: dict[str, str], rebound: set[str]
) -> str | None:
    func = call.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        base = func.value.id
        if (
            mapping.get(base) == "module:datetime"
            and base not in rebound
            and func.attr in _DATETIME_FIELDS
        ):
            return func.attr
        return None
    if isinstance(func, ast.Name) and func.id not in rebound:
        target = mapping.get(func.id, "")
        if target.startswith("class:"):
            return target.split(":", 1)[1]
    return None


def _bind_datetime_args(call: ast.Call, fields: tuple[str, ...]) -> dict[str, ast.expr] | None:
    if len(call.args) > len(fields):
        return None
    bound: dict[str, ast.expr] = {}
    for name, arg in zip(fields, call.args, strict=False):
        if isinstance(arg, ast.Starred):
            return None
        bound[name] = arg
    for keyword in call.keywords:
        if keyword.arg is None or keyword.arg in bound:
            return None
        if keyword.arg in fields:
            bound[keyword.arg] = keyword.value
    return bound


def _days_in_month(year: int, month: int) -> int:
    if month == 2:
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        return 29 if leap else 28
    if month in (4, 6, 9, 11):
        return 30
    return 31


def _l012(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    mapping, rebound = _datetime_bindings(tree)
    if not mapping:
        return hits
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        kind = _datetime_constructor(node, mapping, rebound)
        if kind is None:
            continue
        fields = _DATETIME_FIELDS[kind]
        bound = _bind_datetime_args(node, fields)
        if bound is None:
            continue
        if kind in ("date", "datetime") and not all(
            name in bound for name in ("year", "month", "day")
        ):
            continue
        values: dict[str, int | None] = {}
        for name in fields:
            if name in bound:
                values[name] = _literal_int(bound[name])
        invalid: list[str] = []
        year = values.get("year")
        month = values.get("month")
        day = values.get("day")
        if year is not None and not 1 <= year <= 9999:
            invalid.append(f"year {_num_text(year)} outside 1..9999")
        if month is not None and not 1 <= month <= 12:
            invalid.append(f"month {_num_text(month)} outside 1..12")
        if day is not None:
            if not 1 <= day <= 31:
                invalid.append(f"day {_num_text(day)} outside 1..31")
            elif month is not None and 1 <= month <= 12:
                if month == 2:
                    max_possible = 29
                elif month in (4, 6, 9, 11):
                    max_possible = 30
                else:
                    max_possible = 31
                if day > max_possible:
                    invalid.append(f"day {_num_text(day)} does not exist in month {month}")
                elif year is not None and 1 <= year <= 9999:
                    max_day = _days_in_month(year, month)
                    if day > max_day:
                        invalid.append(
                            f"day {_num_text(day)} does not exist in {year:04d}-{month:02d}"
                        )
        for time_field, maximum in _TIME_LIMITS.items():
            value = values.get(time_field)
            if value is not None and not 0 <= value <= maximum:
                invalid.append(f"{time_field} {_num_text(value)} outside 0..{maximum}")
        if not invalid:
            continue
        arguments: dict[str, str] = {}
        for name in fields:
            if name in bound:
                value = values.get(name)
                arguments[name] = _num_text(value) if value is not None else "non-literal"
        hits.append(
            _hit(
                node,
                f"datetime.{kind} literal arguments are invalid: " + "; ".join(invalid),
                root_cause="One or more constant date/time components are outside Python's valid ranges.",
                trigger_condition=f"Constructing datetime.{kind} with out-of-range literal arguments.",
                impact="Guaranteed ValueError at runtime.",
                evidence={
                    "constructor": f"datetime.{kind}",
                    "arguments": arguments,
                    "invalid": invalid,
                },
            )
        )
    return hits


# ---- CS-L013 unhashable literal dict key / set element ---------------------
def _unhashable_literal(node: ast.AST) -> bool:
    stack: list[ast.AST] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, (ast.List, ast.Dict, ast.Set)):
            return True
        if isinstance(current, ast.Tuple):
            stack.extend(current.elts)
    return False


def _literal_kind(node: ast.AST) -> str:
    if isinstance(node, ast.List):
        return "list"
    if isinstance(node, ast.Dict):
        return "dict"
    if isinstance(node, ast.Set):
        return "set"
    if isinstance(node, ast.Tuple):
        return "tuple"
    return type(node).__name__


def _l013(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key in node.keys:
                if key is None or not _unhashable_literal(key):
                    continue
                kind = _literal_kind(key)
                hits.append(
                    _hit(
                        node,
                        f"Dict literal uses an unhashable {kind} key and raises TypeError.",
                        root_cause="Mutable container literals cannot be hashed as dict keys.",
                        trigger_condition=f"Evaluating a dict literal whose key is a {kind} literal.",
                        impact="Guaranteed TypeError at runtime.",
                        evidence={"container": "dict", "role": "key", "literal": kind},
                    )
                )
                break
        elif isinstance(node, ast.Set):
            for element in node.elts:
                if not _unhashable_literal(element):
                    continue
                kind = _literal_kind(element)
                hits.append(
                    _hit(
                        node,
                        f"Set literal contains an unhashable {kind} element and raises TypeError.",
                        root_cause="Set elements must be hashable; mutable container literals are not.",
                        trigger_condition=f"Evaluating a set literal containing a {kind} literal.",
                        impact="Guaranteed TypeError at runtime.",
                        evidence={"container": "set", "role": "element", "literal": kind},
                    )
                )
                break
    return hits


# ---- CS-L014 max/min 'default' with invalid positional arguments -----------
def _l014(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    blocked = _bound_names(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Name) or func.id not in ("max", "min") or func.id in blocked:
            continue
        if any(isinstance(arg, ast.Starred) for arg in node.args):
            continue
        if any(keyword.arg is None for keyword in node.keywords):
            continue
        if not any(keyword.arg == "default" for keyword in node.keywords):
            continue
        arg_count = len(node.args)
        if arg_count == 0:
            reason = "default requires an iterable positional argument"
        elif arg_count >= 2:
            reason = "default cannot be combined with multiple positional arguments"
        else:
            continue
        hits.append(
            _hit(
                node,
                f"{func.id}() with 'default' and {arg_count} positional arguments raises TypeError: {reason}.",
                root_cause="The default keyword is only valid with exactly one iterable positional argument.",
                trigger_condition=f"Calling {func.id}() with default= and {arg_count} positional arguments.",
                impact="Guaranteed TypeError at runtime.",
                evidence={"function": func.id, "positional_args": arg_count, "reason": reason},
            )
        )
    return hits


def pack() -> list[Rule]:
    return [
        FunctionRule(
            _meta(
                "CS-L001",
                "max/min on empty literal without default",
                Severity.P2,
                "Calling max() or min() on an empty literal iterable without the default keyword always raises ValueError.",
                "Pass default=... or check that the iterable is non-empty before aggregating.",
            ),
            _l001,
        ),
        FunctionRule(
            _meta(
                "CS-L002",
                "Subscripting an empty literal sequence",
                Severity.P2,
                "An index or key applied to an empty list/tuple/str/bytes literal always raises IndexError.",
                "Guard the length or use a non-empty literal/default before subscripting.",
            ),
            _l002,
        ),
        FunctionRule(
            _meta(
                "CS-L003",
                "Constant zero divisor",
                Severity.P2,
                "Division, floor division, modulo, augmented division or divmod with a literal zero divisor raises ZeroDivisionError.",
                "Validate or reject a zero divisor before dividing, or use a non-zero constant.",
                confidence=0.92,
            ),
            _l003,
        ),
        FunctionRule(
            _meta(
                "CS-L004",
                "range() with zero literal step",
                Severity.P2,
                "range(start, stop, 0) always raises ValueError because the step cannot be zero.",
                "Pass a non-zero step or omit the step argument.",
            ),
            _l004,
        ),
        FunctionRule(
            _meta(
                "CS-L005",
                "Slice with zero literal step",
                Severity.P2,
                "A slice whose step is the literal zero always raises ValueError.",
                "Use a non-zero slice step.",
            ),
            _l005,
        ),
        FunctionRule(
            _meta(
                "CS-L006",
                "Literal unpacking length mismatch",
                Severity.P2,
                "Unpacking a literal sequence into a different number of targets raises ValueError.",
                "Match the target count to the literal sequence length or use a starred target.",
            ),
            _l006,
        ),
        FunctionRule(
            _meta(
                "CS-L007",
                "Incompatible literal '+' operand types",
                Severity.P2,
                "Adding two literals of incompatible builtin types always raises TypeError.",
                "Convert operands to a compatible type or fix the literal type.",
            ),
            _l007,
        ),
        FunctionRule(
            _meta(
                "CS-L008",
                "Literal sequence index out of bounds",
                Severity.P2,
                "A constant index outside a non-empty literal sequence's bounds raises IndexError.",
                "Use an index within [-len, len-1] or check the length first.",
            ),
            _l008,
        ),
        FunctionRule(
            _meta(
                "CS-L009",
                "Missing constant key in literal dict lookup",
                Severity.P2,
                "Subscripting a literal dict with a constant key that is not present raises KeyError.",
                "Use dict.get(key, default) or a key present in the literal dict.",
            ),
            _l009,
        ),
        FunctionRule(
            _meta(
                "CS-L010",
                "Zero literal raised to a negative power",
                Severity.P2,
                "0 ** negative or pow(0, negative) always raises ZeroDivisionError.",
                "Guard the exponent or avoid raising a zero base to a negative power.",
            ),
            _l010,
        ),
        FunctionRule(
            _meta(
                "CS-L011",
                "Negative literal shift count",
                Severity.P2,
                "Left or right shift by a negative literal count raises ValueError.",
                "Use a non-negative shift count.",
            ),
            _l011,
        ),
        FunctionRule(
            _meta(
                "CS-L012",
                "Invalid literal date/time construction",
                Severity.P2,
                "datetime.date/datetime/time constructor calls with out-of-range literal components raise ValueError.",
                "Use valid calendar date and time component ranges.",
            ),
            _l012,
        ),
        FunctionRule(
            _meta(
                "CS-L013",
                "Unhashable literal used as dict key or set element",
                Severity.P2,
                "A mutable list/dict/set literal (or a tuple containing one) used as a dict key or set element raises TypeError.",
                "Use a hashable immutable literal or move the mutable container outside the key/element.",
            ),
            _l013,
        ),
        FunctionRule(
            _meta(
                "CS-L014",
                "max/min default with invalid positional arguments",
                Severity.P2,
                "Passing default= to max()/min() with zero or multiple positional arguments raises TypeError.",
                "Use default= only with a single iterable positional argument.",
            ),
            _l014,
        ),
    ]


__all__ = ["pack"]
