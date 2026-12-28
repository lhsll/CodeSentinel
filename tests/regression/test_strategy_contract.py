"""Functional contract tests for deterministic repair strategies.

The tests pin down three things for every strategy:

* a precise edit when the reported line really contains the defect pattern,
* a refusal (``new_text is None``) when the line does not, and
* no accidental rewrite of neighbouring code or of look-alike constructs.

All inputs are tiny synthetic snippets; nothing here executes project code.
"""

from __future__ import annotations

import ast
from collections.abc import Sequence

import pytest

from codesentinel.core.enums import FindingCategory, Severity, ValidationMethod
from codesentinel.core.models import CodeLocation, Evidence, FindingDraft
from codesentinel.repair.strategies import (
    STRATEGIES,
    StrategyResult,
    _fix_bare_except,
    _fix_mutable_default,
    _fix_none_comparison,
    _fix_open_encoding,
    _fix_unused_import,
    _line_bounds,
    _parses,
    _replace_line,
    apply_strategy,
    get_strategy,
    supports_autofix,
)


def draft(
    line: int,
    *,
    rule_id: str = "CS-B003",
    path: str = "app.py",
    message: str = "reported issue",
    evidence: Sequence[Evidence] = (),
) -> FindingDraft:
    return FindingDraft(
        rule_id=rule_id,
        title="t",
        category=FindingCategory.BUG,
        severity=Severity.P2,
        confidence=0.9,
        location=CodeLocation(path=path, line=line),
        message=message,
        source="rules",
        validation_method=ValidationMethod.STATIC_AST,
        evidence=list(evidence),
    )


def ast_name(name: str) -> Evidence:
    return Evidence(kind="ast", description="imported name", data={"name": name})


# --------------------------------------------------------------------------- plumbing


def test_strategy_result_defaults_ok_from_new_text() -> None:
    assert StrategyResult("x = 1\n", "d").ok is True
    assert StrategyResult(None, "d").ok is False
    assert StrategyResult(None, "d", ok=True).ok is True
    assert StrategyResult("x = 1\n", "d", ok=False).ok is False


def test_line_bounds_rejects_out_of_range_lines() -> None:
    assert _line_bounds("a = 1\nb = 2\n", 1) == (0, 6)
    assert _line_bounds("a = 1\nb = 2\n", 2) == (6, 12)
    assert _line_bounds("a = 1\nb = 2\n", 0) is None
    assert _line_bounds("a = 1\nb = 2\n", 3) is None


def test_replace_line_is_unused_helper_with_line_boundaries() -> None:
    """``_replace_line`` is not called by any strategy but must stay well behaved."""

    assert _replace_line("a = 1\nb = 2\n", 1, "a = 9") == "a = 9\nb = 2\n"
    assert _replace_line("a = 1\nb = 2", 2, "b = 9") == "a = 1\nb = 9"
    assert _replace_line("a = 1\n", 1, "a = 9\n") == "a = 9\n"
    assert _replace_line("a = 1\n", 7, "a = 9") is None


def test_parses_reports_syntax_errors() -> None:
    assert _parses("x = 1\n") is True
    assert _parses("def broken(:\n") is False


def test_registry_covers_the_documented_rule_ids() -> None:
    assert set(STRATEGIES) == {"CS-B001", "CS-B002", "CS-B003", "CS-Q001", "CS-Q007"}
    for rule_id in STRATEGIES:
        assert supports_autofix(rule_id) is True
        assert callable(get_strategy(rule_id))
    assert supports_autofix("CS-X999") is False
    assert get_strategy("CS-X999") is None
    assert apply_strategy("CS-X999", "x = 1\n", draft(1, rule_id="CS-X999")) is None


# --------------------------------------------------------------------------- CS-B003


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("    if name == None:\n", "    if name is None:\n"),
        ("    if name != None:\n", "    if name is not None:\n"),
        ("    if None == name:\n", "    if None is name:\n"),
        ("    if None != name:\n", "    if None is not name:\n"),
        ("    if obj.value == None:\n", "    if obj.value is None:\n"),
        ("    if a == None or b != None:\n", "    if a is None or b is not None:\n"),
    ],
)
def test_none_comparison_rewrites_every_operator_form(line: str, expected: str) -> None:
    text = f"def check(name):\n{line}        return True\n"

    result = _fix_none_comparison(text, draft(2))

    assert result.ok is True
    assert result.new_text == f"def check(name):\n{expected}        return True\n"
    assert result.description == "replace equality comparison with None with 'is'/'is not'"


def test_none_comparison_refuses_lines_without_the_pattern() -> None:
    cases = (
        ("def check(name):\n    return name is None\n", "plain is-comparison"),
        ("def check(status):\n    if status == 'None':\n        return 1\n", "quoted literal"),
        ("def check(value):\n    if value == NoneType:\n        return 1\n", "None-prefixed name"),
    )
    for text, _label in cases:
        result = _fix_none_comparison(text, draft(2))
        assert result.new_text is None
        assert result.ok is False
        assert result.description == "no None comparison found on the reported line"


def test_none_comparison_refuses_out_of_range_line() -> None:
    result = _fix_none_comparison("x = 1\n", draft(9))
    assert result.new_text is None
    assert result.description == "line out of range"


def test_none_comparison_keeps_last_line_without_trailing_newline() -> None:
    result = _fix_none_comparison("if x == None:\n    pass", draft(1))
    assert result.new_text == "if x is None:\n    pass"


# --------------------------------------------------------------------------- CS-B002


def test_bare_except_is_narrowed_in_place() -> None:
    text = "try:\n    risky()\nexcept:\n    recover()\n"

    result = _fix_bare_except(text, draft(3))

    assert result.ok is True
    assert result.new_text == "try:\n    risky()\nexcept Exception:\n    recover()\n"
    assert result.description == "narrow bare except to 'except Exception:'"


def test_bare_except_keeps_indentation_and_trailing_comment() -> None:
    text = "def f():\n    try:\n        risky()\n    except:  # keep note\n        recover()\n"

    result = _fix_bare_except(text, draft(4))

    assert result.new_text is not None
    assert "    except Exception:  # keep note\n" in result.new_text
    assert _parses(result.new_text) is True


def test_bare_except_handles_final_line_without_newline() -> None:
    result = _fix_bare_except("try:\n    pass\nexcept:", draft(3))
    assert result.new_text == "try:\n    pass\nexcept Exception:"


def test_bare_except_refuses_typed_and_unrelated_lines() -> None:
    typed = _fix_bare_except("try:\n    pass\nexcept ValueError:\n    pass\n", draft(3))
    assert typed.new_text is None
    assert typed.description == "line is not a bare except"

    unrelated = _fix_bare_except("exceptional = True\n", draft(1))
    assert unrelated.new_text is None
    assert unrelated.description == "line is not a bare except"

    indented_typed = _fix_bare_except("    except (A, B) as exc:\n", draft(1))
    assert indented_typed.new_text is None


def test_bare_except_refuses_out_of_range_line() -> None:
    result = _fix_bare_except("except:\n", draft(4))
    assert result.new_text is None
    assert result.description == "line out of range"


# --------------------------------------------------------------------------- CS-Q007


def test_open_encoding_adds_utf8_for_path_and_mode() -> None:
    text = "with open('data.txt') as fh:\n    print(fh.read())\n"

    result = _fix_open_encoding(text, draft(1))

    assert result.ok is True
    assert (
        result.new_text == "with open('data.txt', encoding='utf-8') as fh:\n    print(fh.read())\n"
    )
    assert result.description == "add encoding='utf-8' to open()"


def test_open_encoding_keeps_existing_arguments() -> None:
    result = _fix_open_encoding("fh = open(path, 'r')\n", draft(1))
    assert result.new_text == "fh = open(path, 'r', encoding='utf-8')\n"


def test_open_encoding_handles_call_without_arguments() -> None:
    # Degenerate but reachable: the strategy still emits a syntactically valid call.
    result = _fix_open_encoding("fh = open()\n", draft(1))
    assert result.new_text == "fh = open(encoding='utf-8')\n"


def test_open_encoding_only_rewrites_first_call_on_a_line() -> None:
    result = _fix_open_encoding("pair = (open('a.txt'), open('b.txt'))\n", draft(1))

    assert result.new_text == "pair = (open('a.txt', encoding='utf-8'), open('b.txt'))\n"


def test_open_encoding_refuses_encoding_binary_and_nested_calls() -> None:
    explicit = _fix_open_encoding("fh = open('data.txt', encoding='latin-1')\n", draft(1))
    assert explicit.new_text is None
    assert explicit.description == "encoding already specified"

    binary = _fix_open_encoding("fh = open('data.bin', 'rb')\n", draft(1))
    assert binary.new_text is None
    assert binary.description == "binary mode does not need a text encoding"

    binary_keyword = _fix_open_encoding("fh = open('data.bin', mode='wb')\n", draft(1))
    assert binary_keyword.new_text is None
    assert binary_keyword.description == "binary mode does not need a text encoding"

    nested = _fix_open_encoding("fh = open(load())\n", draft(1))
    assert nested.new_text is None
    assert nested.description == "no single-line open(...) call found on the reported line"

    unrelated = _fix_open_encoding("fh = opener('data.txt')\n", draft(1))
    assert unrelated.new_text is None
    assert unrelated.description == "no single-line open(...) call found on the reported line"


def test_open_encoding_refuses_out_of_range_line() -> None:
    result = _fix_open_encoding("open('data.txt')\n", draft(5))
    assert result.new_text is None
    assert result.description == "line out of range"


def test_open_encoding_does_not_mistake_filename_containing_b_for_binary_mode() -> None:
    result = _fix_open_encoding("fh = open('backup.txt')\n", draft(1))

    assert result.new_text == "fh = open('backup.txt', encoding='utf-8')\n"


def test_open_encoding_identifies_explicit_text_mode() -> None:
    """Determine binary mode from the mode argument, not filename."""

    result = _fix_open_encoding("fh = open('backup.txt', mode='r')\n", draft(1))
    assert result.new_text == "fh = open('backup.txt', mode='r', encoding='utf-8')\n"


# --------------------------------------------------------------------------- CS-Q001


def test_unused_import_partial_and_full_removal() -> None:
    partial = _fix_unused_import("import os, sys\n", draft(1, evidence=[ast_name("os")]))
    assert partial.new_text == "import sys\n"
    assert partial.description == "remove unused import 'os'"

    full = _fix_unused_import("import os\n", draft(1, evidence=[ast_name("os")]))
    assert full.new_text == ""


def test_unused_import_reads_name_from_message_when_evidence_is_empty() -> None:
    result = _fix_unused_import("import json\n", draft(1, message="Import 'json' is never used"))

    assert result.new_text == ""
    assert result.description == "remove unused import 'json'"


def test_unused_import_evidence_takes_precedence_over_message() -> None:
    result = _fix_unused_import(
        "import os, sys\n",
        draft(
            1,
            message="Import 'os' is never used",
            evidence=[ast_name("sys"), Evidence(kind="ast", description="no name", data={})],
        ),
    )

    assert result.new_text == "import os\n"
    assert result.description == "remove unused import 'sys'"


def test_unused_import_handles_aliases_prefixes_and_dotted_names() -> None:
    aliased = _fix_unused_import(
        "def f():\n    import os as o, sys\n    return sys\n",
        draft(2, evidence=[ast_name("o")]),
    )
    assert aliased.new_text == "def f():\n    import sys\n    return sys\n"

    from_import = _fix_unused_import(
        "from os import path, sep\n", draft(1, message="Import 'path' is never used")
    )
    assert from_import.new_text == "from os import sep\n"

    from_single = _fix_unused_import(
        "from os import path\n", draft(1, message="Import 'path' is never used")
    )
    assert from_single.new_text == ""

    dotted = _fix_unused_import("import os.path\n", draft(1, evidence=[ast_name("os")]))
    assert dotted.new_text == ""


def test_unused_import_collapses_blank_lines_after_removal() -> None:
    result = _fix_unused_import("import os\n\n\nx = 1\n", draft(1, evidence=[ast_name("os")]))

    assert result.new_text == "\n\nx = 1\n"


def test_unused_import_refuses_complex_and_unrelated_lines() -> None:
    parenthesised = _fix_unused_import(
        "from os import (path, sep)\n", draft(1, message="Import 'path' is never used")
    )
    assert parenthesised.new_text is None
    assert parenthesised.description == "complex from-import; manual edit recommended"

    commented = _fix_unused_import(
        "from os import path  # noqa\n", draft(1, message="Import 'path' is never used")
    )
    assert commented.new_text is None
    assert commented.description == "complex from-import; manual edit recommended"

    ordinary = _fix_unused_import("x = 1\n", draft(1, message="Import 'path' is never used"))
    assert ordinary.new_text is None
    assert ordinary.description == "line is not a simple import statement"


def test_unused_import_refuses_when_name_is_unknown() -> None:
    result = _fix_unused_import("import os\n", draft(1, message="unused import detected"))
    assert result.new_text is None
    assert result.description == "cannot determine the imported name"

    without_name = _fix_unused_import(
        "import os\n", draft(1, message="unused import detected", evidence=[ast_name("")])
    )
    assert without_name.new_text is None
    assert without_name.description == "cannot determine the imported name"


def test_unused_import_refuses_out_of_range_line() -> None:
    result = _fix_unused_import("import os\n", draft(3, evidence=[ast_name("os")]))
    assert result.new_text is None
    assert result.description == "line out of range"


# --------------------------------------------------------------------------- CS-B001


def test_mutable_default_is_initialised_after_docstring() -> None:
    text = 'def f(items=[]):\n    """Doc."""\n    return items\n'

    result = _fix_mutable_default(text, draft(1, rule_id="CS-B001"))

    assert result.ok is True
    assert result.new_text == (
        "def f(items=None):\n"
        '    """Doc."""\n'
        "    if items is None:\n"
        "        items = []\n"
        "    return items\n"
    )
    assert _parses(result.new_text) is True


def test_mutable_default_covers_dict_set_and_multiple_parameters() -> None:
    text = "def f(a=[], b={}):\n    return a, b\n"

    result = _fix_mutable_default(text, draft(1, rule_id="CS-B001"))

    assert result.new_text == (
        "def f(a=None, b=None):\n"
        "    if a is None:\n"
        "        a = []\n"
        "    if b is None:\n"
        "        b = {}\n"
        "    return a, b\n"
    )

    factory = _fix_mutable_default("async def f(x=set()):\n    return x\n", draft(1))
    assert factory.new_text == (
        "async def f(x=None):\n    if x is None:\n        x = set()\n    return x\n"
    )


def test_mutable_default_covers_keyword_only_parameters() -> None:
    text = "def f(a, b={}, *, cache=list(), flag=True):\n    return b\n"

    result = _fix_mutable_default(text, draft(1))

    assert result.new_text == (
        "def f(a, b=None, *, cache=None, flag=True):\n"
        "    if b is None:\n"
        "        b = {}\n"
        "    if cache is None:\n"
        "        cache = []\n"
        "    return b\n"
    )


def test_mutable_default_skips_keyword_only_parameter_without_default() -> None:
    text = "def f(a=[], *, k):\n    return a, k\n"

    result = _fix_mutable_default(text, draft(1))

    assert result.new_text == (
        "def f(a=None, *, k):\n    if a is None:\n        a = []\n    return a, k\n"
    )


def test_mutable_default_keeps_method_indentation() -> None:
    text = "class C:\n    def m(self, x=[]):\n        return x\n"

    result = _fix_mutable_default(text, draft(2))

    assert result.new_text == (
        "class C:\n"
        "    def m(self, x=None):\n"
        "        if x is None:\n"
        "            x = []\n"
        "        return x\n"
    )


def test_mutable_default_handles_positional_only_parameters() -> None:
    text = "def f(a, /, b=[]):\n    return b\n"

    result = _fix_mutable_default(text, draft(1))

    assert result.new_text == (
        "def f(a, /, b=None):\n    if b is None:\n        b = []\n    return b\n"
    )


def test_mutable_default_refuses_when_nothing_is_mutable() -> None:
    immutable = _fix_mutable_default("def f(a, b=1):\n    return a\n", draft(1))
    assert immutable.new_text is None
    assert immutable.description == "no mutable default argument found in function"

    keyword_only = _fix_mutable_default("def f(*, flag=None):\n    return flag\n", draft(1))
    assert keyword_only.new_text is None
    assert keyword_only.description == "no mutable default argument found in function"

    factory_call = _fix_mutable_default("def f(x=compute()):\n    return x\n", draft(1))
    assert factory_call.new_text is None
    assert factory_call.description == "no mutable default argument found in function"


def test_mutable_default_refuses_outside_a_function() -> None:
    result = _fix_mutable_default("ITEMS = []\nx = 1\n", draft(1))
    assert result.new_text is None
    assert result.description == "enclosing function not found"


def test_mutable_default_refuses_unparseable_source() -> None:
    result = _fix_mutable_default("def broken(:\n", draft(1))
    assert result.new_text is None
    assert result.description == "file does not parse"


def test_mutable_default_refuses_multiline_default_expression() -> None:
    text = "def f(x=[\n    1,\n]):\n    return x\n"

    result = _fix_mutable_default(text, draft(1))

    assert result.new_text is None
    assert result.description == "multi-line default expression is not auto-fixable"


def test_mutable_default_refuses_single_line_function_body() -> None:
    """The generated block would land before the ``def`` line, so the strategy declines."""

    result = _fix_mutable_default("def f(x=[]): return x\n", draft(1))

    assert result.new_text is None
    assert result.description == "generated patch does not parse"


def test_mutable_default_ignores_nested_function_on_the_reported_line() -> None:
    """Walk order matches the outer function first, so nested defs are declined, not mis-edited."""

    text = "def outer():\n    def inner(x=[]):\n        return x\n    return inner\n"

    result = _fix_mutable_default(text, draft(2))

    assert result.new_text is None
    assert result.description == "no mutable default argument found in function"


def test_mutable_default_keeps_docstring_first_in_docstring_only_function() -> None:
    text = 'def f(x=[]):\n    """Only doc."""\n'

    result = _fix_mutable_default(text, draft(1))

    assert result.new_text is not None
    first_stmt = ast.parse(result.new_text).body[0].body[0]
    assert isinstance(first_stmt, ast.Expr)


def test_mutable_default_retains_docstring_and_initializes_argument() -> None:
    """Docstring metadata must remain accessible."""

    text = 'def f(x=[]):\n    """Only doc."""\n'

    result = _fix_mutable_default(text, draft(1))

    assert result.new_text == (
        'def f(x=None):\n    """Only doc."""\n    if x is None:\n        x = []\n'
    )
    assert _parses(result.new_text) is True


def test_mutable_default_refuses_out_of_range_line() -> None:
    result = _fix_mutable_default("def f(x=[]):\n    return x\n", draft(9))
    assert result.new_text is None
    assert result.description == "enclosing function not found"


# --------------------------------------------------------------------------- apply_strategy guards


def test_apply_strategy_returns_result_for_python_file() -> None:
    result = apply_strategy(
        "CS-B003", "def f(x):\n    if x == None:\n        return 1\n", draft(2, rule_id="CS-B003")
    )

    assert result is not None
    assert result.new_text == "def f(x):\n    if x is None:\n        return 1\n"


def test_apply_strategy_passes_through_refusals() -> None:
    result = apply_strategy("CS-B003", "x = 1\n", draft(1, rule_id="CS-B003"))

    assert result is not None
    assert result.new_text is None
    assert result.description == "no None comparison found on the reported line"


def test_apply_strategy_rejects_no_op_strategy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(STRATEGIES, "CS-T001", lambda text, finding: StrategyResult(text, "noop"))

    result = apply_strategy("CS-T001", "x = 1\n", draft(1, rule_id="CS-T001"))

    assert result is not None
    assert result.new_text is None
    assert result.description == "strategy produced no change"


def test_apply_strategy_rejects_invalid_python_for_py_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(
        STRATEGIES,
        "CS-T002",
        lambda text, finding: StrategyResult("def broken(:\n", "writes broken code"),
    )

    result = apply_strategy("CS-T002", "x = 1\n", draft(1, rule_id="CS-T002", path="pkg/app.py"))

    assert result is not None
    assert result.new_text is None
    assert result.description == "strategy produced invalid Python"


def test_apply_strategy_skips_python_check_for_non_python_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(
        STRATEGIES,
        "CS-T003",
        lambda text, finding: StrategyResult("def broken(:\n", "rewritten as text"),
    )

    result = apply_strategy("CS-T003", "value = 1\n", draft(1, rule_id="CS-T003", path="notes.txt"))

    assert result is not None
    assert result.new_text == "def broken(:\n"
    assert result.ok is True
