"""Scope, control flow and class state."""

from __future__ import annotations

import ast

from codesentinel.analyzers.rulekit import (
    RuleContext,
    RuleHit,
    call_name,
    walk_scoped,
)
from codesentinel.scanner.walker import SourceFile


# ---- CS-B006 late binding closure in loop ----------------------------------
def _b006(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []

    def loop_targets(loop: ast.AST) -> set[str]:
        target = getattr(loop, "target", None)
        names: set[str] = set()
        for n in ast.walk(target) if target is not None else []:
            if isinstance(n, ast.Name):
                names.add(n.id)
        return names

    for node, ancestors in walk_scoped(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(node, ast.FunctionDef) and node.name == "__init__":
            continue
        loop_vars: set[str] = set()
        for anc in ancestors:
            if isinstance(anc, (ast.For, ast.AsyncFor)):
                loop_vars |= loop_targets(anc)
        if not loop_vars:
            continue
        referenced = {
            n.id
            for n in ast.walk(node)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in loop_vars
        }
        if referenced:
            hits.append(
                RuleHit(
                    line=node.lineno,
                    column=getattr(node, "col_offset", 0),
                    message=(
                        "Closure/lambda defined in a loop captures loop variable(s) "
                        f"{sorted(referenced)} by reference (late binding)."
                    ),
                    root_cause="Python closures bind variables, not values.",
                    trigger_condition="Callbacks are invoked after the loop advanced the variable.",
                    impact="Every callback sees the last loop value; classic async/off-by-one bug.",
                    evidence={"captured": sorted(referenced)},
                )
            )
    return hits


# ---- CS-B007 unreachable except handler ------------------------------------
def _b007(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []

    def broad_names(handler_type: ast.AST | None) -> set[str]:
        if handler_type is None:
            return {"BaseException"}
        names: set[str] = set()
        if isinstance(handler_type, ast.Name):
            names.add(handler_type.id)
        elif isinstance(handler_type, ast.Tuple):
            for elt in handler_type.elts:
                if isinstance(elt, ast.Name):
                    names.add(elt.id)
        return names

    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        handlers = node.handlers
        for i, handler in enumerate(handlers):
            names = broad_names(handler.type)
            if not names & {"Exception", "BaseException"}:
                continue
            for later in handlers[i + 1 :]:
                hits.append(
                    RuleHit(
                        line=later.lineno,
                        column=later.col_offset,
                        message=(
                            f"Except handler at line {later.lineno} is unreachable: a broader handler "
                            f"at line {handler.lineno} already catches it."
                        ),
                        root_cause="Exception handlers are evaluated top-down; the general handler shadows specific ones.",
                        impact="Specific error handling never runs; errors are misclassified.",
                        evidence={"broad_line": handler.lineno, "shadowed_line": later.lineno},
                    )
                )
    return hits


# ---- CS-B008 return/break in finally ---------------------------------------
def _b008(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try) or not node.finalbody:
            continue
        for stmt in node.finalbody:
            for sub in ast.walk(stmt):
                if isinstance(sub, (ast.Return, ast.Break, ast.Continue)):
                    hits.append(
                        RuleHit(
                            line=sub.lineno,
                            column=sub.col_offset,
                            message=f"'{type(sub).__name__.lower()}' inside 'finally' discards exceptions raised in try/except.",
                            root_cause="Control-flow exit in a finally block overrides any in-flight exception.",
                            impact="Errors are silently swallowed; cleanup failures are hidden.",
                            evidence={"exit": type(sub).__name__},
                        )
                    )
                    break
    return hits


# ---- CS-B009 duplicate dict keys -------------------------------------------
def _b009(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        seen: dict[object, int] = {}
        for key in node.keys:
            if isinstance(key, ast.Constant) and isinstance(key.value, (str, int, float, bool)):
                if key.value in seen:
                    hits.append(
                        RuleHit(
                            line=key.lineno,
                            column=key.col_offset,
                            message=f"Duplicate dictionary key {key.value!r}; the later value silently overwrites the earlier one.",
                            root_cause="Same literal key appears more than once in a dict display.",
                            impact="Configuration or payload silently loses an entry.",
                            evidence={"key": repr(key.value), "first_line": seen[key.value]},
                        )
                    )
                else:
                    seen[key.value] = key.lineno
    return hits


# ---- CS-B010 constant / always-true condition ------------------------------
def _b010(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            test = node.test
            if isinstance(test, ast.Constant):
                hits.append(
                    RuleHit(
                        line=node.lineno,
                        column=node.col_offset,
                        message=f"Condition is the constant {test.value!r}; one branch is dead code.",
                        root_cause="Literal used as condition.",
                        impact="Unintended branch always executes.",
                        evidence={"value": repr(test.value)},
                    )
                )
            elif isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
                for value in test.values:
                    if isinstance(value, ast.Constant) and bool(value.value):
                        hits.append(
                            RuleHit(
                                line=node.lineno,
                                column=node.col_offset,
                                message=(
                                    f"'or {value.value!r}' makes the condition always true; "
                                    "this is a common 'if x == 'a' or 'b'' mistake."
                                ),
                                root_cause="Non-empty literal on the right of 'or' is always truthy.",
                                trigger_condition="The first operand is false.",
                                impact="Validation is bypassed; branch always taken.",
                                evidence={"constant": repr(value.value)},
                            )
                        )
                        break
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            op = node.ops[0]
            left = node.left
            right = node.comparators[0]
            if (
                isinstance(op, ast.Lt)
                and isinstance(left, ast.Call)
                and call_name(left) == "len"
                and isinstance(right, ast.Constant)
                and isinstance(right.value, (int, float))
                and right.value <= 0
            ):
                hits.append(
                    RuleHit(
                        line=node.lineno,
                        column=node.col_offset,
                        message="len(...) < 0 (or <= 0) comparison: lengths are never negative; condition is always false.",
                        root_cause="Off-by-one boundary condition.",
                        impact="Guard never triggers.",
                        evidence={"comparator": right.value},
                    )
                )
    return hits


# ---- CS-B011 'is' with literal ---------------------------------------------
def _b011(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        for op, comp in zip(node.ops, node.comparators, strict=False):
            if (
                isinstance(op, (ast.Is, ast.IsNot))
                and isinstance(comp, ast.Constant)
                and not isinstance(comp.value, (type(None), bool))
            ):
                hits.append(
                    RuleHit(
                        line=node.lineno,
                        column=node.col_offset,
                        message=f"Identity comparison 'is' with literal {comp.value!r}; use '==' for value equality.",
                        root_cause="'is' compares object identity, not value.",
                        impact="Result depends on interning; may behave inconsistently.",
                        evidence={"literal": repr(comp.value)},
                    )
                )
    return hits


# ---- CS-B012 mutable class attribute ---------------------------------------
def _b012(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        for stmt in node.body:
            targets: list[ast.expr] = []
            value: ast.AST | None = None
            if isinstance(stmt, ast.Assign):
                targets, value = stmt.targets, stmt.value
            elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                targets, value = [stmt.target], stmt.value
            if value is None or not isinstance(
                value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)
            ):
                continue
            for t in targets:
                if isinstance(t, ast.Name):
                    hits.append(
                        RuleHit(
                            line=stmt.lineno,
                            column=stmt.col_offset,
                            message=(
                                f"Class '{node.name}' defines mutable class attribute '{t.id}'; "
                                "it is shared by all instances."
                            ),
                            root_cause="Mutable default lives on the class object.",
                            trigger_condition="Any instance mutates the attribute in place.",
                            impact="Cross-instance/cross-request state leakage.",
                            evidence={"class": node.name, "attribute": t.id},
                        )
                    )
    return hits
