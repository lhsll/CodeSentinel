"""Calendar, collection constructors and argument contracts."""

from __future__ import annotations

import ast

from codesentinel.analyzers.rulekit import RuleContext, RuleHit
from codesentinel.bughunter.literal_values import (
    _bound_names,
    _collect_bound_names,
    _hit,
    _literal_int,
    _num_text,
)
from codesentinel.scanner.walker import SourceFile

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


def _datetime_constructor(call: ast.Call, mapping: dict[str, str], rebound: set[str]) -> str | None:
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
