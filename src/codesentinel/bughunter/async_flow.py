"""Await, iteration, declarations and validation contracts."""

from __future__ import annotations

import ast

from codesentinel.analyzers.rulekit import (
    RuleContext,
    RuleHit,
    call_name,
)
from codesentinel.scanner.walker import SourceFile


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
