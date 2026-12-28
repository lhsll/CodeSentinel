"""Function defaults, exceptions, identity, exits and resources."""

from __future__ import annotations

import ast

from codesentinel.analyzers.rulekit import (
    RuleContext,
    RuleHit,
    call_name,
    enclosing_function,
    line_span,
)
from codesentinel.scanner.walker import SourceFile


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
