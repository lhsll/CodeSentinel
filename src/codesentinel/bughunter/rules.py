"""Bug Hunter rule pack: deterministic detection of common defect classes."""

from __future__ import annotations

import ast
import re

from codesentinel.analyzers.rulekit import (
    FunctionRule,
    PatternRule,
    Rule,
    RuleContext,
    RuleHit,
    RuleMeta,
    call_name,
    enclosing_function,
    is_const_str,
    line_span,
    walk_scoped,
)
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
    confidence: float = 0.9,
    autofix: bool = False,
    languages: tuple[Language, ...] = (Language.PYTHON,),
    tags: tuple[str, ...] = (),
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
        tags=tags,
    )


# ---- CS-B001 mutable default argument --------------------------------------
def _b001(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        defaults: list[ast.expr] = list(node.args.defaults)
        defaults.extend(d for d in node.args.kw_defaults if d is not None)
        for default in defaults:
            is_mutable = isinstance(
                default, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)
            )
            if not is_mutable and isinstance(default, ast.Call):
                is_mutable = call_name(default) in ("list", "dict", "set", "bytearray")
            if is_mutable:
                start, end = line_span(node)
                hits.append(
                    RuleHit(
                        line=default.lineno,
                        column=default.col_offset,
                        end_line=default.end_lineno,
                        message=(
                            f"Function '{node.name}' uses a mutable default argument; it is shared "
                            "across all calls, so mutations leak between invocations."
                        ),
                        root_cause="Mutable object is created once at function definition time and reused.",
                        trigger_condition=f"Calling '{node.name}' twice, mutating the default in between.",
                        impact="State leaks between calls; subtle data corruption across requests/tests.",
                        evidence={
                            "function": node.name,
                            "function_line": start,
                            "function_end": end,
                        },
                    )
                )
    return hits


# ---- CS-B002 bare except ---------------------------------------------------
def _b002(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            hits.append(
                RuleHit(
                    line=node.lineno,
                    column=node.col_offset,
                    end_line=node.end_lineno,
                    message="Bare 'except:' catches BaseException (including KeyboardInterrupt/SystemExit) and hides real errors.",
                    root_cause="Handler has no exception type filter.",
                    trigger_condition="Any exception raised inside the try block.",
                    impact="Unexpected failures are silently swallowed; process shutdown can be blocked.",
                    evidence={"handler": "bare", "body_len": len(node.body)},
                )
            )
    return hits


# ---- CS-B023 swallowed exception (except ...: pass) ------------------------
def _b023(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler) or node.type is None:
            continue
        body = node.body
        if len(body) == 1 and (
            isinstance(body[0], ast.Pass)
            or (
                isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and body[0].value.value is Ellipsis
            )
        ):
            hits.append(
                RuleHit(
                    line=node.lineno,
                    column=node.col_offset,
                    end_line=node.end_lineno,
                    message="Exception is caught and silently ignored ('pass'); failures become invisible.",
                    root_cause="except handler swallows the error without logging, re-raising or recovery.",
                    trigger_condition="The guarded operation raises any matching exception.",
                    impact="Bugs are hidden and surface later as corrupted state; debugging becomes hard.",
                    evidence={"handler_body": "pass"},
                )
            )
    return hits


# ---- CS-B003 comparison to None with == / != -------------------------------
def _b003(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare) or len(node.ops) != 1:
            continue
        op = node.ops[0]
        if not isinstance(op, (ast.Eq, ast.NotEq)):
            continue
        left, right = node.left, node.comparators[0]
        if (isinstance(right, ast.Constant) and right.value is None) or (
            isinstance(left, ast.Constant) and left.value is None
        ):
            replacement = "is None" if isinstance(op, ast.Eq) else "is not None"
            hits.append(
                RuleHit(
                    line=node.lineno,
                    column=node.col_offset,
                    end_line=node.end_lineno,
                    message=f"Use '{replacement}' instead of '=='/'!=' when comparing with None.",
                    root_cause="Equality comparison with None relies on __eq__ and can be overridden by custom classes.",
                    impact="Objects overriding __eq__ (e.g. numpy arrays, ORM models) may return wrong results or raise.",
                    evidence={"replacement": replacement},
                )
            )
    return hits


# ---- CS-B004 unreachable code after return/raise/break/continue ------------
def _b004(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            body = getattr(node, field, None)
            if not isinstance(body, list):
                continue
            for i, stmt in enumerate(body[:-1]):
                if isinstance(stmt, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                    nxt = body[i + 1]
                    hits.append(
                        RuleHit(
                            line=nxt.lineno,
                            column=nxt.col_offset,
                            end_line=getattr(nxt, "end_lineno", nxt.lineno),
                            message=(
                                f"Unreachable code after '{type(stmt).__name__.lower()}' at line {stmt.lineno}."
                            ),
                            root_cause="Statement follows an unconditional control-flow exit in the same block.",
                            impact="Dead code hides logic errors or indicates a misplaced statement.",
                            evidence={
                                "terminator": type(stmt).__name__,
                                "terminator_line": stmt.lineno,
                            },
                        )
                    )
                    break
    return hits


# ---- CS-B005 unclosed resource ---------------------------------------------
_RESOURCE_CALLS = {"open", "io.open", "subprocess.Popen", "socket.socket", "os.fdopen"}


def _b005(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    parents: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent

    def in_with(call: ast.Call) -> bool:
        cur: ast.AST | None = call
        while cur is not None:
            p = parents.get(id(cur))
            if isinstance(p, ast.withitem) and p.context_expr is cur:
                return True
            if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
                break
            cur = p
        return False

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = call_name(node)
        if name not in _RESOURCE_CALLS:
            continue
        if in_with(node):
            continue
        parent_node = parents.get(id(node))
        # Returning the handle transfers ownership to the caller.
        if isinstance(parent_node, (ast.Return, ast.Yield, ast.YieldFrom)):
            continue
        assigned_to: str | None = None
        if (
            isinstance(parent_node, ast.Assign)
            and len(parent_node.targets) == 1
            and isinstance(parent_node.targets[0], ast.Name)
        ):
            assigned_to = parent_node.targets[0].id
        func = enclosing_function([])  # placeholder; real check below
        closed = False
        if assigned_to:
            fn_node = None
            cur: ast.AST | None = node
            while cur is not None:
                if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    fn_node = cur
                    break
                cur = parents.get(id(cur))
            scope = fn_node or tree
            for sub in ast.walk(scope):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "close"
                    and isinstance(sub.func.value, ast.Name)
                    and sub.func.value.id == assigned_to
                ):
                    closed = True
                    break
                if isinstance(sub, ast.With):
                    for item in sub.items:
                        if (
                            isinstance(item.context_expr, ast.Name)
                            and item.context_expr.id == assigned_to
                        ):
                            closed = True
                            break
                if (
                    isinstance(sub, (ast.Return, ast.Yield))
                    and isinstance(sub.value, ast.Name)
                    and sub.value.id == assigned_to
                ):
                    closed = True
                    break
        if closed:
            continue
        del func
        hits.append(
            RuleHit(
                line=node.lineno,
                column=node.col_offset,
                end_line=node.end_lineno,
                message=f"Resource from '{name}(...)' is not managed by a 'with' block or explicitly closed.",
                root_cause="Handle opened without deterministic cleanup.",
                trigger_condition="An exception or early return occurs before the handle is released.",
                impact="File descriptor / memory leak; on Windows files stay locked.",
                evidence={"call": name, "assigned_to": assigned_to},
                confidence=0.78,
            )
        )
    return hits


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


# ---- CS-B013 missing await -------------------------------------------------
def _b013(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    async_names = {n.name for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)}
    if not async_names:
        return []
    parents: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent

    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = call_name(node)
        fname = name.rsplit(".", 1)[-1]
        if fname not in async_names:
            continue
        parent_node = parents.get(id(node))
        if isinstance(parent_node, (ast.Await, ast.Return, ast.Yield)):
            continue
        if isinstance(parent_node, ast.Expr):
            gp = parents.get(id(parent_node))
            if isinstance(gp, ast.Call) and call_name(gp) in (
                "asyncio.create_task",
                "asyncio.gather",
                "asyncio.run",
                "asyncio.ensure_future",
                "asyncio.wait_for",
                "asyncio.shield",
            ):
                continue
        if isinstance(parent_node, ast.Call):
            outer = call_name(parent_node)
            if outer in (
                "asyncio.create_task",
                "asyncio.gather",
                "asyncio.run",
                "asyncio.ensure_future",
                "asyncio.wait_for",
                "asyncio.shield",
            ):
                continue
        if isinstance(parent_node, (ast.List, ast.Tuple)) and isinstance(
            parents.get(id(parent_node)), ast.Call
        ):
            gp = parents.get(id(parent_node))
            if isinstance(gp, ast.Call) and call_name(gp) in ("asyncio.gather", "asyncio.wait"):
                continue
        hits.append(
            RuleHit(
                line=node.lineno,
                column=node.col_offset,
                message=f"Coroutine '{fname}(...)' is called without 'await'; it never runs and returns a coroutine object.",
                root_cause="Missing await on an async function defined in this module.",
                trigger_condition="The code path is executed.",
                impact="Operation silently skipped; RuntimeWarning 'coroutine was never awaited'.",
                evidence={"callee": fname},
                confidence=0.8,
            )
        )
    return hits


# ---- CS-B014 loop without progress -----------------------------------------
def _b014(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.While):
            continue
        exits = any(
            isinstance(sub, (ast.Break, ast.Return, ast.Raise, ast.Yield, ast.YieldFrom))
            for stmt in node.body
            for sub in ast.walk(stmt)
        )
        if isinstance(node.test, ast.Constant) and node.test.value is True and not exits:
            hits.append(
                RuleHit(
                    line=node.lineno,
                    column=node.col_offset,
                    message="'while True' loop has no break/return/raise; it can never terminate.",
                    root_cause="Infinite loop without an exit path.",
                    impact="Hangs the thread/process.",
                    evidence={"kind": "while_true"},
                )
            )
            continue
        test_names = {n.id for n in ast.walk(node.test) if isinstance(n, ast.Name)}
        if not test_names:
            continue
        mutates = False
        for stmt in node.body:
            for sub in ast.walk(stmt):
                if isinstance(sub, ast.Call):
                    mutates = True
                if isinstance(sub, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                    targets = sub.targets if isinstance(sub, ast.Assign) else [sub.target]
                    for t in targets:
                        if any(isinstance(n, ast.Name) and n.id in test_names for n in ast.walk(t)):
                            mutates = True
                if isinstance(sub, (ast.For, ast.AsyncFor, ast.comprehension)) and any(
                    isinstance(n, ast.Name) and n.id in test_names for n in ast.walk(sub.target)
                ):
                    mutates = True
        if not mutates and not exits:
            hits.append(
                RuleHit(
                    line=node.lineno,
                    column=node.col_offset,
                    message="Loop condition variables are never modified inside the loop body; potential infinite loop.",
                    root_cause="No assignment or call in the body can change the loop condition.",
                    impact="Hangs the thread/process.",
                    evidence={"variables": sorted(test_names)},
                    confidence=0.6,
                )
            )
    return hits


# ---- CS-B015 raise non-exception -------------------------------------------
def _b015(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Constant):
            hits.append(
                RuleHit(
                    line=node.lineno,
                    column=node.col_offset,
                    message=f"Raising a non-exception value ({node.exc.value!r}) fails with TypeError at runtime.",
                    root_cause="raise expects a BaseException instance or class.",
                    impact="TypeError instead of the intended error.",
                    evidence={"value": repr(node.exc.value)},
                )
            )
    return hits


# ---- CS-B016 duplicate function definition ---------------------------------
def _b016(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef)):
            continue
        seen: dict[str, int] = {}
        for stmt in node.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if stmt.name in seen:
                    hits.append(
                        RuleHit(
                            line=stmt.lineno,
                            column=stmt.col_offset,
                            message=f"Function '{stmt.name}' is redefined (first definition at line {seen[stmt.name]}); the earlier one is silently overwritten.",
                            root_cause="Duplicate definition in the same scope.",
                            impact="Earlier implementation is dead; intent unclear.",
                            evidence={"name": stmt.name, "first_line": seen[stmt.name]},
                        )
                    )
                else:
                    seen[stmt.name] = stmt.lineno
    return hits


# ---- CS-B019 float equality ------------------------------------------------
def _b019(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        for op, comp in zip(node.ops, node.comparators, strict=False):
            if (
                isinstance(op, (ast.Eq, ast.NotEq))
                and isinstance(comp, ast.Constant)
                and isinstance(comp.value, float)
                and comp.value != 0.0
            ):
                hits.append(
                    RuleHit(
                        line=node.lineno,
                        column=node.col_offset,
                        message=f"Exact float comparison with {comp.value!r} is unreliable due to binary floating point.",
                        root_cause="IEEE-754 cannot represent most decimal fractions exactly.",
                        impact="Condition may never be true (e.g. 0.1 + 0.2 != 0.3).",
                        evidence={"literal": repr(comp.value)},
                        confidence=0.8,
                    )
                )
    return hits


# ---- CS-B022 assert for runtime validation --------------------------------
def _b022(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    from codesentinel.discovery.structure import is_test_path

    if is_test_path(sf.rel_path):
        return []
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assert):
            continue
        hits.append(
            RuleHit(
                line=node.lineno,
                column=node.col_offset,
                message="assert used in application code: assertions are stripped with 'python -O', so validation disappears.",
                root_cause="Using assert for runtime input validation.",
                trigger_condition="Code is executed with optimizations enabled (-O).",
                impact="Security/validation checks silently skipped in optimized builds.",
                evidence={"test": ast.unparse(node.test)[:120]},
                confidence=0.6,
            )
        )
    return hits


def _b101_assignment_in_condition(
    tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext
) -> list[RuleHit]:
    return []


PYTHON_RULES: list[Rule] = [
    FunctionRule(
        _meta(
            "CS-B001",
            "Mutable default argument",
            Severity.P2,
            "A function parameter defaults to a mutable object that is shared between calls.",
            "Use None as the default and create a fresh container inside the function body.",
            autofix=True,
        ),
        _b001,
    ),
    FunctionRule(
        _meta(
            "CS-B002",
            "Bare except clause",
            Severity.P2,
            "A bare 'except:' catches every BaseException including KeyboardInterrupt and SystemExit.",
            "Catch a specific exception type, or at least 'except Exception:'.",
            autofix=True,
        ),
        _b002,
    ),
    FunctionRule(
        _meta(
            "CS-B023",
            "Exception silently swallowed",
            Severity.P2,
            "An except block contains only 'pass', hiding failures.",
            "Log the error, handle it explicitly, or re-raise.",
        ),
        _b023,
    ),
    FunctionRule(
        _meta(
            "CS-B003",
            "Comparison to None with equality operator",
            Severity.P3,
            "Use 'is None' / 'is not None' instead of '== None' / '!= None'.",
            "Replace '== None' with 'is None' and '!= None' with 'is not None'.",
            autofix=True,
        ),
        _b003,
    ),
    FunctionRule(
        _meta(
            "CS-B004",
            "Unreachable code",
            Severity.P3,
            "Statements appear after an unconditional return/raise/break/continue.",
            "Remove the dead code or fix the misplaced control-flow statement.",
        ),
        _b004,
    ),
    FunctionRule(
        _meta(
            "CS-B005",
            "Unclosed resource",
            Severity.P2,
            "A file/socket/process handle is opened without a context manager or close().",
            "Use a 'with' statement or try/finally with close().",
            confidence=0.78,
        ),
        _b005,
    ),
    FunctionRule(
        _meta(
            "CS-B006",
            "Late-binding closure in loop",
            Severity.P2,
            "A function or lambda inside a loop captures the loop variable by reference.",
            "Bind the value with a default argument or functools.partial.",
        ),
        _b006,
    ),
    FunctionRule(
        _meta(
            "CS-B007",
            "Unreachable except handler",
            Severity.P2,
            "A broad exception handler precedes a more specific handler.",
            "Order handlers from most specific to most general.",
        ),
        _b007,
    ),
    FunctionRule(
        _meta(
            "CS-B008",
            "Return/break inside finally",
            Severity.P2,
            "Control-flow statements in finally swallow exceptions raised in try/except.",
            "Move the return out of the finally block.",
        ),
        _b008,
    ),
    FunctionRule(
        _meta(
            "CS-B009",
            "Duplicate dictionary key",
            Severity.P3,
            "The same literal key appears twice in a dictionary literal.",
            "Remove or rename the duplicate key.",
        ),
        _b009,
    ),
    FunctionRule(
        _meta(
            "CS-B010",
            "Constant or always-true condition",
            Severity.P3,
            "A condition is constant or contains a truthy literal under 'or'.",
            "Rewrite the condition, e.g. 'x in ('a', 'b')'.",
        ),
        _b010,
    ),
    FunctionRule(
        _meta(
            "CS-B011",
            "Identity comparison with literal",
            Severity.P3,
            "'is'/'is not' used with a string or number literal.",
            "Use '==' / '!=' for value comparison.",
        ),
        _b011,
    ),
    FunctionRule(
        _meta(
            "CS-B012",
            "Mutable class attribute",
            Severity.P2,
            "A mutable list/dict/set is defined as a class attribute shared by instances.",
            "Initialize mutable attributes in __init__.",
        ),
        _b012,
    ),
    FunctionRule(
        _meta(
            "CS-B013",
            "Missing await on coroutine",
            Severity.P2,
            "An async function is called without await.",
            "Await the coroutine or schedule it with asyncio.create_task.",
            confidence=0.8,
        ),
        _b013,
    ),
    FunctionRule(
        _meta(
            "CS-B014",
            "Loop without progress",
            Severity.P3,
            "A while loop can never terminate or never changes its condition variables.",
            "Update the loop condition inside the body or add a break.",
            confidence=0.65,
        ),
        _b014,
    ),
    FunctionRule(
        _meta(
            "CS-B015",
            "Raising a non-exception",
            Severity.P2,
            "raise is used with a string or literal instead of an exception instance.",
            "Raise an Exception subclass.",
        ),
        _b015,
    ),
    FunctionRule(
        _meta(
            "CS-B016",
            "Duplicate function definition",
            Severity.P2,
            "The same function name is defined twice in one scope.",
            "Remove or rename the duplicate definition.",
        ),
        _b016,
    ),
    FunctionRule(
        _meta(
            "CS-B019",
            "Exact float comparison",
            Severity.P3,
            "Floating point values are compared with == or !=.",
            "Use math.isclose() / pytest.approx for tolerance-based comparison.",
            confidence=0.8,
        ),
        _b019,
    ),
    FunctionRule(
        _meta(
            "CS-B022",
            "Assert used for runtime validation",
            Severity.P3,
            "assert statements are removed when Python runs with -O.",
            "Use an explicit if/raise for validation that must always run.",
            confidence=0.6,
        ),
        _b022,
    ),
]

_JS_LIKE = (
    Language.JAVASCRIPT,
    Language.TYPESCRIPT,
    Language.JAVA,
    Language.C,
    Language.CPP,
    Language.CSHARP,
)

PATTERN_RULES: list[Rule] = [
    PatternRule(
        _meta(
            "CS-B101",
            "Assignment inside condition",
            Severity.P2,
            "An assignment '=' appears where a comparison was likely intended.",
            "Use '===' for comparison, or move the assignment out of the condition.",
            languages=_JS_LIKE,
            confidence=0.7,
            tags=("control-flow",),
        ),
        r"\b(?:if|while)\s*\(\s*[A-Za-z_$][\w$.]*\s*=(?!=)",
        "Assignment inside a condition; likely meant '=='/'==='.",
    ),
    PatternRule(
        _meta(
            "CS-B102",
            "Comparison with NaN",
            Severity.P3,
            "NaN is never equal to anything, including itself; comparisons always return false.",
            "Use Number.isNaN(x) / !Number.isNaN(x).",
            languages=(Language.JAVASCRIPT, Language.TYPESCRIPT),
            confidence=0.85,
        ),
        r"[!=]==?\s*NaN\b|\bNaN\s*[!=]==?",
        "Comparison with NaN is always false; use Number.isNaN().",
    ),
    PatternRule(
        _meta(
            "CS-B105",
            "Async callback passed to forEach",
            Severity.P2,
            "Array.prototype.forEach ignores the promise returned by an async callback.",
            "Use for...of with await, or Promise.all(items.map(async ...)).",
            languages=(Language.JAVASCRIPT, Language.TYPESCRIPT),
            confidence=0.85,
        ),
        r"\.forEach\(\s*async\b",
        "async callback passed to forEach: the returned promises are not awaited.",
    ),
    PatternRule(
        _meta(
            "CS-B106",
            "String comparison with == in Java",
            Severity.P3,
            "Java '==' compares object references, not string contents.",
            "Use .equals() for string comparison.",
            languages=(Language.JAVA,),
            confidence=0.75,
        ),
        r"\bif\s*\([^)]*==\s*\"",
        "String compared with '==' in Java; use .equals().",
    ),
]


def pack() -> list[Rule]:
    return [*PYTHON_RULES, *PATTERN_RULES]


__all__ = ["PATTERN_RULES", "PYTHON_RULES", "is_const_str", "pack", "re"]
