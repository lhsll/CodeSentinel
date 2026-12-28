"""Literal-focused Python bug hunter rules.

Rules only report constructs whose failure follows from literal syntax and
standard Python semantics: no data-flow inference, no code execution, and no
eval. Builtin calls are ignored when the builtin name is bound anywhere in the
file, which suppresses shadowing false positives.
"""

from __future__ import annotations

from codesentinel.analyzers.rulekit import FunctionRule, Rule, RuleMeta
from codesentinel.bughunter.literal_constructors import _l012, _l013, _l014
from codesentinel.bughunter.literal_operators import _l007, _l008, _l009, _l010, _l011
from codesentinel.bughunter.literal_sequences import _l001, _l002, _l003, _l004, _l005, _l006
from codesentinel.core.enums import FindingCategory, Language, Severity, ValidationMethod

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
