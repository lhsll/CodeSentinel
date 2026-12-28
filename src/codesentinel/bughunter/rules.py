"""Bug Hunter rule pack: deterministic detection of common defect classes."""

from __future__ import annotations

import re

from codesentinel.analyzers.rulekit import (
    FunctionRule,
    PatternRule,
    Rule,
    RuleMeta,
    is_const_str,
)
from codesentinel.bughunter.async_flow import _b013, _b014, _b015, _b016, _b019, _b022
from codesentinel.bughunter.branches import _b006, _b007, _b008, _b009, _b010, _b011, _b012
from codesentinel.bughunter.defaults import _b001, _b002, _b003, _b004, _b005, _b023
from codesentinel.core.enums import FindingCategory, Language, Severity, ValidationMethod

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
        skip_comments=True,
    ),
    PatternRule(
        _meta(
            "CS-B102",
            "Comparison with NaN",
            Severity.P3,
            "For numeric NaN, equality is false and inequality is true, even against NaN.",
            "Use Number.isNaN(x) / !Number.isNaN(x).",
            languages=(Language.JAVASCRIPT, Language.TYPESCRIPT),
            confidence=0.85,
        ),
        r"[!=]==?\s*NaN\b|\bNaN\s*[!=]==?",
        "For numeric NaN, equality is false and inequality is true; check Number.isNaN().",
        skip_comments=True,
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
        skip_comments=True,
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
        skip_comments=True,
    ),
]


def pack() -> list[Rule]:
    return [*PYTHON_RULES, *PATTERN_RULES]


__all__ = ["PATTERN_RULES", "PYTHON_RULES", "is_const_str", "pack", "re"]
