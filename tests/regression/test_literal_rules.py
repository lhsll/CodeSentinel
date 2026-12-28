"""Regression tests for literal-focused Python bug hunter rules."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from codesentinel.analyzers.rulekit import FunctionRule, RuleContext, RuleHit
from codesentinel.bughunter.literals import pack
from codesentinel.core.enums import FindingCategory, Language, Severity, ValidationMethod
from codesentinel.scanner.walker import SourceFile

_COUNTER = itertools.count()


def _new_source(tmp_path: Path, code: str) -> SourceFile:
    path = tmp_path / f"case_{next(_COUNTER)}.py"
    path.write_text(code, encoding="utf-8")
    return SourceFile(
        path=path,
        rel_path=path.name,
        language=Language.PYTHON,
        size=path.stat().st_size,
        sha256="",
        lines=code.count("\n") + 1,
    )


def _rule_map():
    return {rule.meta.id: rule for rule in pack()}


def _run(tmp_path: Path, rule_id: str, code: str) -> list[RuleHit]:
    source = _new_source(tmp_path, code)
    return _rule_map()[rule_id].check(source, code, RuleContext())


POSITIVE_CASES = [
    ("CS-L001", "x = max([])\n", 1),
    ("CS-L002", "x = [][0]\n", 1),
    ("CS-L003", "x = 10 / 0\n", 1),
    ("CS-L004", "r = range(0, 10, 0)\n", 1),
    ("CS-L005", "x = values[::0]\n", 1),
    ("CS-L006", "a, b = (1, 2, 3)\n", 1),
    ("CS-L007", 'x = "a" + 1\n', 1),
    ("CS-L008", "x = [1, 2][5]\n", 1),
    ("CS-L009", 'x = {"a": 1}["b"]\n', 1),
    ("CS-L010", "x = 0 ** -1\n", 1),
    ("CS-L011", "x = 1 << -1\n", 1),
    ("CS-L012", "import datetime\nx = datetime.date(2023, 2, 30)\n", 2),
    ("CS-L013", "x = {[1]: 2}\n", 1),
    ("CS-L014", "x = max(1, 2, default=0)\n", 1),
]


@pytest.mark.parametrize(("rule_id", "code", "expected_line"), POSITIVE_CASES)
def test_positive_literal_case(tmp_path: Path, rule_id: str, code: str, expected_line: int):
    hits = _run(tmp_path, rule_id, code)
    assert len(hits) == 1, f"{rule_id}: {hits}"
    hit = hits[0]
    assert hit.line == expected_line
    assert hit.message
    assert hit.root_cause
    assert hit.trigger_condition
    assert hit.impact
    assert hit.evidence
    assert hit.end_line is None or hit.end_line >= hit.line


NEGATIVE_CASES = [
    ("CS-L001", "x = max([], default=0)\n"),
    ("CS-L001", "x = max([1, 2])\n"),
    ("CS-L001", "x = min((1,))\n"),
    ("CS-L001", "def f(max):\n    return max([])\n"),
    ("CS-L001", "def f():\n    max = len\n    return max([])\n"),
    ("CS-L002", "x = [1][0]\n"),
    ("CS-L002", "x = [][0:1]\n"),
    ("CS-L002", 'x = {}["k"]\n'),
    ("CS-L002", 'x = ""[0:1]\n'),
    ("CS-L002", "x = [1, 2][0]\n"),
    ("CS-L003", "x = 10 / 2\n"),
    ("CS-L003", "x = value // divisor\n"),
    ("CS-L003", 'x = "value=%s" % 0\n'),
    ("CS-L003", 'x = b"%d" % 0\n'),
    ("CS-L003", 'x = f"{value} %s" % 0\n'),
    ("CS-L003", "x = 10 % 3\n"),
    ("CS-L003", "def f(divmod):\n    return divmod(1, 0)\n"),
    ("CS-L003", "x = divmod(10, 2)\n"),
    ("CS-L003", "x = value / 2\n"),
    ("CS-L004", "r = range(10)\n"),
    ("CS-L004", "r = range(10, 0)\n"),
    ("CS-L004", "r = range(0, 10, 2)\n"),
    ("CS-L004", "def f(range):\n    return range(0, 10, 0)\n"),
    ("CS-L004", "def f():\n    range = custom\n    return range(0, 10, 0)\n"),
    ("CS-L005", "x = values[::2]\n"),
    ("CS-L005", "x = values[::-1]\n"),
    ("CS-L005", "x = values[1:5]\n"),
    ("CS-L005", "x = values[::]\n"),
    ("CS-L005", "x = values[1:5:2]\n"),
    ("CS-L006", "a, b = (1, 2)\n"),
    ("CS-L006", "a, *b = (1, 2, 3)\n"),
    ("CS-L006", "a, b = get_pair()\n"),
    ("CS-L006", "a, b = [1, *rest]\n"),
    ("CS-L006", "for a, b in [(1, 2), (3, 4)]:\n    pass\n"),
    ("CS-L006", "[a, b], c = ([1, 2], 3)\n"),
    ("CS-L007", "x = 1 + 2\n"),
    ("CS-L007", "x = 1.5 + 2\n"),
    ("CS-L007", 'x = "a" + "b"\n'),
    ("CS-L007", 'x = b"a" + b"b"\n'),
    ("CS-L007", "x = [1] + [2]\n"),
    ("CS-L007", 'x = "a" + value\n'),
    ("CS-L007", "x = value + 1\n"),
    ("CS-L007", "x = True + 1\n"),
    ("CS-L008", "x = [1, 2][1]\n"),
    ("CS-L008", "x = [1, 2][-2]\n"),
    ("CS-L008", 'x = "abc"[2]\n'),
    ("CS-L008", 'x = "abc"[-3]\n'),
    ("CS-L008", "x = [1, 2][idx]\n"),
    ("CS-L008", "x = [1, 2][0:10]\n"),
    ("CS-L008", "x = [1, 2][True]\n"),
    ("CS-L009", 'x = {"a": 1}["a"]\n'),
    ("CS-L009", 'x = {"a": 1}[key]\n'),
    ("CS-L009", 'x = {**other}["missing"]\n'),
    ("CS-L009", 'x = {1: "v"}[True]\n'),
    ("CS-L009", 'x = {True: "v"}[1]\n'),
    ("CS-L009", 'x = {b"a": 1}[b"a"]\n'),
    ("CS-L009", 'x = {"a": 1}["a" + ""]\n'),
    ("CS-L010", "x = 2 ** -1\n"),
    ("CS-L010", "x = 0 ** 0\n"),
    ("CS-L010", "x = 0 ** 2\n"),
    ("CS-L010", "x = pow(2, -1)\n"),
    ("CS-L010", "x = base ** -1\n"),
    ("CS-L010", "def f(pow):\n    return pow(0, -1)\n"),
    ("CS-L011", "x = 1 << 2\n"),
    ("CS-L011", "x = value >> 0\n"),
    ("CS-L011", "x = 1 << 100000000000000000000\n"),
    ("CS-L011", "x = value >> 3\n"),
    ("CS-L012", "import datetime\nx = datetime.date(2024, 2, 29)\n"),
    ("CS-L012", "import datetime\nx = datetime.datetime(2023, 12, 31, 23, 59, 59, 999999)\n"),
    ("CS-L012", "import datetime\nx = datetime.time(23, 59)\n"),
    ("CS-L012", "import datetime\nx = datetime.date(year, 2, 29)\n"),
    (
        "CS-L012",
        "from datetime import date\n\ndef f(date):\n    return date(2023, 2, 30)\n",
    ),
    ("CS-L012", "x = date(2023, 2, 30)\n"),
    ("CS-L012", "import datetime as dt\nx = dt.date(2023, 1, 1)\n"),
    ("CS-L013", "x = {(1, 2): 3}\n"),
    ("CS-L013", 'x = {"a": [1]}\n'),
    ("CS-L013", "x = {(1, 2), 3}\n"),
    ("CS-L013", "x = {(1, (2, 3)): 4}\n"),
    ("CS-L013", 'x = {1, "a"}\n'),
    ("CS-L014", "x = max([], default=0)\n"),
    ("CS-L014", "x = max(1, 2)\n"),
    ("CS-L014", "x = min([1, 2], default=0)\n"),
    ("CS-L014", "x = min(1, 2, key=lambda v: v)\n"),
    ("CS-L014", "def f(max):\n    return max(1, 2, default=0)\n"),
    ("CS-L014", "x = max(*args, default=0)\n"),
    ("CS-L014", "x = max(1, 2, **opts)\n"),
]


@pytest.mark.parametrize(("rule_id", "code"), NEGATIVE_CASES)
def test_negative_literal_case(tmp_path: Path, rule_id: str, code: str):
    assert _run(tmp_path, rule_id, code) == []


def test_pack_metadata_is_consistent():
    rules = pack()
    assert len(rules) >= 12
    ids = [rule.meta.id for rule in rules]
    assert len(ids) == len(set(ids))
    for rule in rules:
        meta = rule.meta
        assert isinstance(rule, FunctionRule)
        assert meta.id.startswith("CS-L")
        assert meta.category is FindingCategory.BUG
        assert meta.languages == (Language.PYTHON,)
        assert meta.validation_method is ValidationMethod.STATIC_AST
        assert meta.title
        assert meta.description
        assert meta.remediation
        assert 0.0 < meta.confidence <= 1.0
        assert meta.severity in (Severity.P1, Severity.P2, Severity.P3)
        assert "literal" in meta.tags


def test_hit_converts_to_finding_draft(tmp_path: Path):
    code = "x = 10 / 0\n"
    source = _new_source(tmp_path, code)
    rule = _rule_map()["CS-L003"]
    hits = rule.check(source, code, RuleContext())
    assert len(hits) == 1
    draft = hits[0].to_draft(rule.meta, source, code, "bughunter")
    assert draft.rule_id == "CS-L003"
    assert draft.location.path == source.rel_path
    assert draft.location.line == 1
    assert draft.remediation == rule.meta.remediation
    assert draft.trigger_condition
    assert draft.impact
    assert len(draft.evidence) == 2


def test_shadowed_builtin_names_suppress_calls(tmp_path: Path):
    code = (
        "def max(value):\n"
        "    return value\n"
        "def min(value):\n"
        "    return value\n"
        "def range(*args):\n"
        "    return []\n"
        "def divmod(a, b):\n"
        "    return a\n"
        "def pow(a, b):\n"
        "    return a\n"
        "a = max([])\n"
        "b = min([])\n"
        "c = range(0, 10, 0)\n"
        "d = divmod(1, 0)\n"
        "e = pow(0, -1)\n"
    )
    for rule in pack():
        assert rule.check(_new_source(tmp_path, code), code, RuleContext()) == []


def test_large_integer_boundaries_are_stable(tmp_path: Path):
    huge = "9" * 400
    code = f"x = [1, 2][{huge}]\ny = 1 << {huge}\nz = {huge} % 0\n"
    hits_8 = _run(tmp_path, "CS-L008", code)
    assert len(hits_8) == 1
    assert hits_8[0].line == 1
    assert hits_8[0].evidence["index"] == "large_int"
    assert _run(tmp_path, "CS-L011", code) == []
    hits_3 = _run(tmp_path, "CS-L003", code)
    assert len(hits_3) == 1
    assert hits_3[0].line == 3


def test_extra_zero_divisor_forms(tmp_path: Path):
    code = "a = 10 // 0.0\nb = 10 % 0\nc = 10 / -0\n"
    hits = _run(tmp_path, "CS-L003", code)
    assert [hit.line for hit in hits] == [1, 2, 3]


def test_extra_literal_boundaries(tmp_path: Path):
    assert len(_run(tmp_path, "CS-L001", "x = min(())\ny = max({})\n")) == 2
    assert len(_run(tmp_path, "CS-L002", 'x = ()[0]\ny = b""[1]\n')) == 2
    assert len(_run(tmp_path, "CS-L004", "r = range(0, 10, -0)\n")) == 1
    assert len(_run(tmp_path, "CS-L005", "x = values[1:5:-0]\n")) == 1
    assert len(_run(tmp_path, "CS-L006", "for a, b in [(1, 2, 3)]:\n    pass\n")) == 1
    assert len(_run(tmp_path, "CS-L007", "x = None + 1\n")) == 1
    assert len(_run(tmp_path, "CS-L008", 'x = "abc"[-4]\n')) == 1
    assert len(_run(tmp_path, "CS-L009", 'x = {}["k"]\n')) == 1
    assert len(_run(tmp_path, "CS-L010", "x = 0.0 ** -2.5\n")) == 1
    assert len(_run(tmp_path, "CS-L011", "x = 1 >> -2\n")) == 1
    assert len(_run(tmp_path, "CS-L012", "import datetime\nx = datetime.date(1900, 2, 29)\n")) == 1
    assert _run(tmp_path, "CS-L012", "import datetime\nx = datetime.date(2000, 2, 29)\n") == []
    assert len(_run(tmp_path, "CS-L013", "x = {[]}\n")) == 1
    assert len(_run(tmp_path, "CS-L014", "x = max(default=0)\n")) == 1


def test_syntax_error_file_is_skipped(tmp_path: Path):
    source = _new_source(tmp_path, "def broken(:\n")
    for rule in pack():
        assert rule.check(source, "def broken(:\n", RuleContext()) == []
