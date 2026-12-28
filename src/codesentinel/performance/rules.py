"""Performance rule pack."""

from __future__ import annotations

import ast

from codesentinel.analyzers.rulekit import (
    FunctionRule,
    PatternRule,
    Rule,
    RuleContext,
    RuleHit,
    RuleMeta,
    call_name,
    enclosing_function,
    walk_scoped,
)
from codesentinel.core.enums import FindingCategory, Language, Severity, ValidationMethod
from codesentinel.scanner.walker import SourceFile

_CAT = FindingCategory.PERFORMANCE


def _meta(
    rid: str,
    title: str,
    severity: Severity,
    description: str,
    remediation: str,
    *,
    confidence: float = 0.8,
    languages: tuple[Language, ...] = (Language.PYTHON,),
) -> RuleMeta:
    return RuleMeta(
        id=rid,
        title=title,
        category=_CAT,
        severity=severity,
        description=description,
        remediation=remediation,
        confidence=confidence,
        languages=languages,
        validation_method=ValidationMethod.STATIC_AST
        if languages == (Language.PYTHON,)
        else ValidationMethod.STATIC_PATTERN,
        tags=("performance",),
    )


def _in_loop(ancestors: list[ast.AST]) -> bool:
    return any(isinstance(a, (ast.For, ast.AsyncFor, ast.While)) for a in ancestors)


def _p001_string_concat_loop(
    tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext
) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node, ancestors in walk_scoped(tree):
        if not isinstance(node, ast.AugAssign) or not isinstance(node.op, ast.Add):
            continue
        if not _in_loop(ancestors) or not isinstance(node.target, ast.Name):
            continue
        value = node.value
        is_text = isinstance(value, (ast.Constant, ast.JoinedStr)) and (
            not isinstance(value, ast.Constant) or isinstance(value.value, str)
        )
        if isinstance(value, ast.Call) and call_name(value) in ("str", "repr"):
            is_text = True
        if not is_text:
            # The accumulator was initialised with a string literal in the same function.
            target = node.target.id
            for anc in reversed(ancestors):
                if isinstance(anc, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
                    for sub in ast.walk(anc):
                        if (
                            isinstance(sub, ast.Assign)
                            and any(isinstance(t, ast.Name) and t.id == target for t in sub.targets)
                            and isinstance(sub.value, (ast.Constant, ast.JoinedStr))
                            and (
                                not isinstance(sub.value, ast.Constant)
                                or isinstance(sub.value.value, str)
                            )
                        ):
                            is_text = True
                    break
        if is_text:
            hits.append(
                RuleHit(
                    line=node.lineno,
                    column=node.col_offset,
                    message=f"String concatenation with '+=' on '{node.target.id}' inside a loop is O(n²).",
                    root_cause="Strings are immutable; each += copies the whole accumulated string.",
                    impact="Quadratic time and memory on large inputs.",
                    evidence={"variable": node.target.id},
                )
            )
    return hits


def _p002_range_len(tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.For):
            continue
        it = node.iter
        if isinstance(it, ast.Call) and call_name(it) == "range" and it.args:
            first = it.args[0]
            if isinstance(first, ast.Call) and call_name(first) == "len":
                hits.append(
                    RuleHit(
                        line=node.lineno,
                        column=node.col_offset,
                        message="Loop over range(len(sequence)); prefer enumerate(sequence) or iterating directly.",
                        root_cause="Index-based iteration is less readable and slightly slower.",
                        impact="Minor overhead and off-by-one risk.",
                        evidence={"iter": "range(len(...))"},
                        confidence=0.7,
                    )
                )
    return hits


_BLOCKING_CALLS = {
    "time.sleep",
    "requests.get",
    "requests.post",
    "requests.put",
    "requests.delete",
    "requests.patch",
    "requests.request",
    "urllib.request.urlopen",
    "subprocess.run",
    "subprocess.call",
    "subprocess.check_output",
    "subprocess.Popen",
    "socket.socket",
    "os.system",
    "httpx.get",
    "httpx.post",
}


def _p003_blocking_async(
    tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext
) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node, ancestors in walk_scoped(tree):
        if not isinstance(node, ast.Call):
            continue
        name = call_name(node)
        if name not in _BLOCKING_CALLS:
            continue
        func = enclosing_function(ancestors)
        if not isinstance(func, ast.AsyncFunctionDef):
            continue
        # Calls inside a nested synchronous function are not blocking this coroutine directly.
        hits.append(
            RuleHit(
                line=node.lineno,
                column=node.col_offset,
                message=f"Blocking call {name}() inside async function '{func.name}' stalls the event loop.",
                root_cause="Synchronous I/O or sleep used in a coroutine without a thread/executor.",
                trigger_condition="Every request served while the call is in progress.",
                impact="Event loop starvation; latency spikes for all concurrent tasks.",
                evidence={"callee": name, "function": func.name},
            )
        )
    return hits


_IO_CALL_SUFFIXES = (".execute", ".executemany", ".fetchone", ".fetchall", ".commit")
_IO_CALL_EXACT = frozenset(
    {
        "requests.get",
        "requests.post",
        "requests.put",
        "requests.delete",
        "requests.patch",
        "requests.request",
        "httpx.get",
        "httpx.post",
        "urllib.request.urlopen",
        "urlopen",
    }
)


def _p004_io_in_loop(
    tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext
) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node, ancestors in walk_scoped(tree):
        if not isinstance(node, ast.Call):
            continue
        if not _in_loop(ancestors):
            continue
        # Skip calls inside a nested function/lambda defined in the loop (not executed per iteration here).
        inner_fn = None
        for anc in reversed(ancestors):
            if isinstance(anc, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                inner_fn = anc
                break
            if isinstance(anc, (ast.For, ast.AsyncFor, ast.While)):
                break
        if inner_fn is not None:
            continue
        name = call_name(node)
        if name not in _IO_CALL_EXACT and not name.endswith(_IO_CALL_SUFFIXES):
            continue
        hits.append(
            RuleHit(
                line=node.lineno,
                column=node.col_offset,
                message=f"I/O or query call {name}() inside a loop may cause N+1 requests/queries.",
                root_cause="Per-iteration database/network round trip.",
                impact="Latency grows linearly with loop size.",
                evidence={"callee": name},
                confidence=0.65,
            )
        )
    return hits


def _p005_regex_compile_loop(
    tree: ast.Module, sf: SourceFile, text: str, ctx: RuleContext
) -> list[RuleHit]:
    hits: list[RuleHit] = []
    for node, ancestors in walk_scoped(tree):
        if isinstance(node, ast.Call) and call_name(node) == "re.compile" and _in_loop(ancestors):
            hits.append(
                RuleHit(
                    line=node.lineno,
                    column=node.col_offset,
                    message="re.compile() inside a loop re-compiles the pattern on every iteration.",
                    root_cause="Pattern compilation placed inside loop body.",
                    impact="Wasted CPU and allocations per iteration.",
                    evidence={"callee": "re.compile"},
                    confidence=0.75,
                )
            )
    return hits


PYTHON_RULES: list[Rule] = [
    FunctionRule(
        _meta(
            "CS-P001",
            "String concatenation in loop",
            Severity.P3,
            "Accumulating a string with += inside a loop is quadratic.",
            "Collect parts in a list and use ''.join(parts).",
        ),
        _p001_string_concat_loop,
    ),
    FunctionRule(
        _meta(
            "CS-P002",
            "Index loop over range(len(...))",
            Severity.P4,
            "range(len(seq)) indexing instead of enumerate/direct iteration.",
            "Use enumerate(seq) or iterate over the sequence.",
            confidence=0.7,
        ),
        _p002_range_len,
    ),
    FunctionRule(
        _meta(
            "CS-P003",
            "Blocking call inside async function",
            Severity.P2,
            "Synchronous sleep/network/process call inside a coroutine blocks the event loop.",
            "Use the async equivalent (asyncio.sleep, httpx.AsyncClient) or asyncio.to_thread.",
        ),
        _p003_blocking_async,
    ),
    FunctionRule(
        _meta(
            "CS-P004",
            "I/O call inside loop",
            Severity.P3,
            "Database or network call executed per loop iteration (N+1).",
            "Batch the operation or move the call outside the loop.",
            confidence=0.65,
        ),
        _p004_io_in_loop,
    ),
    FunctionRule(
        _meta(
            "CS-P005",
            "Regex compiled inside loop",
            Severity.P4,
            "re.compile() called on every iteration.",
            "Compile the pattern once at module level.",
            confidence=0.75,
        ),
        _p005_regex_compile_loop,
    ),
]

PATTERN_RULES: list[Rule] = [
    PatternRule(
        _meta(
            "CS-P101",
            "Sequential await inside loop",
            Severity.P4,
            "await inside a for/while loop serialises independent async operations.",
            "Collect the coroutines and run them with asyncio.gather / Promise.all.",
            languages=(Language.JAVASCRIPT, Language.TYPESCRIPT),
            confidence=0.6,
        ),
        r"\b(?:for|while)\s*\([^)]*\)\s*\{[^}]{0,300}?\bawait\s",
        "await inside a loop runs iterations sequentially.",
    ),
]


def pack() -> list[Rule]:
    return [*PYTHON_RULES, *PATTERN_RULES]


__all__ = ["pack"]
