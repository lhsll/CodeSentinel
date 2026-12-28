"""Rule-pack tests: every built-in rule must fire on a minimal positive example and stay quiet on clean code."""

from __future__ import annotations

from pathlib import Path

import pytest

from codesentinel.analyzers.base import ScanContext
from codesentinel.analyzers.engine import load_rule_packs
from codesentinel.analyzers.rule_engine import RulePackAdapter
from codesentinel.core.config import AuditSettings
from codesentinel.discovery import ProjectDetector


def run_packs(root: Path, *, disabled: list[str] | None = None, packs: dict | None = None):
    detector = ProjectDetector()
    profile = detector.detect(root)
    inventory = detector.inventory(root)
    settings = AuditSettings(disabled_rules=disabled or [])
    ctx = ScanContext(root=root, inventory=inventory, profile=profile, audit_settings=settings)
    adapter = RulePackAdapter(packs if packs is not None else load_rule_packs())
    return adapter.analyze(ctx)


def run_snippet(tmp_path: Path, files: dict[str, str], **kwargs):
    for rel, content in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return run_packs(tmp_path, **kwargs)


PYTHON_CASES = [
    ("CS-B001", "def f(x=[]):\n    return x\n"),
    ("CS-B002", "def f():\n    try:\n        return 1\n    except:\n        return 2\n"),
    ("CS-B023", "def f():\n    try:\n        return 1\n    except ValueError:\n        pass\n"),
    ("CS-B003", "def f(x):\n    if x == None:\n        return True\n    return False\n"),
    ("CS-B004", "def f():\n    return 1\n    x = 2\n"),
    ("CS-B005", "def f(p):\n    handle = open(p)\n    data = handle.read()\n    return data\n"),
    (
        "CS-B006",
        "def f():\n    fs = []\n    for i in range(3):\n        fs.append(lambda: i)\n    return fs\n",
    ),
    (
        "CS-B007",
        "def f():\n    try:\n        return 1\n    except Exception:\n        return 2\n    except ValueError:\n        return 3\n",
    ),
    ("CS-B008", "def f():\n    try:\n        return 1\n    finally:\n        return 2\n"),
    ("CS-B009", "def f():\n    return {'a': 1, 'a': 2}\n"),
    ("CS-B010", "def f(x):\n    if x == 1 or 2:\n        return True\n    return False\n"),
    ("CS-B011", "def f(x):\n    if x is 'abc':\n        return True\n    return False\n"),
    ("CS-B012", "class C:\n    items = []\n"),
    ("CS-B013", "async def g():\n    return 1\n\n\ndef f():\n    g()\n"),
    ("CS-B014", "def f():\n    while True:\n        x = 1\n"),
    ("CS-B015", "def f():\n    raise 'boom'\n"),
    ("CS-B016", "def f():\n    return 1\n\n\ndef f():\n    return 2\n"),
    ("CS-B019", "def f(x):\n    if x == 0.1:\n        return True\n    return False\n"),
    ("CS-B022", "def f(x):\n    assert x > 0\n    return x\n"),
    (
        "CS-P001",
        "def f(parts):\n    out = ''\n    for p in parts:\n        out += p\n    return out\n",
    ),
    ("CS-P002", "def f(items):\n    for i in range(len(items)):\n        print(items[i])\n"),
    ("CS-P003", "import time\n\n\nasync def f():\n    time.sleep(1)\n"),
    (
        "CS-P004",
        "def f(cur, rows):\n    for r in rows:\n        cur.execute('INSERT INTO t VALUES (1)')\n",
    ),
    ("CS-P005", "import re\n\n\ndef f(items):\n    for item in items:\n        re.compile('a')\n"),
    ("CS-Q001", "import os\nimport json\n\n\ndef f():\n    return json.dumps({})\n"),
    ("CS-Q002", "def f(list):\n    return list\n"),
    (
        "CS-Q003",
        "def f(a, b, c, d, e, f, g, h):\n    if a:\n        x = 1\n    elif b:\n        x = 2\n    elif c:\n        x = 3\n    elif d:\n        x = 4\n    elif e:\n        x = 5\n    elif f:\n        x = 6\n    elif g:\n        x = 7\n    elif h:\n        x = 8\n    else:\n        x = 9\n    if a and b and c and d:\n        x += 1\n    if a or b:\n        x += 1\n    for i in range(3):\n        if i:\n            x += 1\n    return x\n",
    ),
    ("CS-Q004", "def f():\n" + "".join(f"    x{i} = {i}\n" for i in range(85)) + "    return x0\n"),
    (
        "CS-Q005",
        "def public_helper(value):\n"
        + "".join(f"    value = value + {i}\n" for i in range(15))
        + "    return value\n",
    ),
    ("CS-Q007", "def f(p):\n    with open(p) as fh:\n        return fh.read()\n"),
    ("CS-Q006", "def f():\n    # TODO: handle this later\n    return 1\n"),
]


@pytest.mark.parametrize(("rule_id", "code"), PYTHON_CASES)
def test_python_rule_detects_positive_case(tmp_path: Path, rule_id: str, code: str):
    findings = run_snippet(tmp_path, {"sample.py": code})
    ids = {f.rule_id for f in findings}
    assert rule_id in ids, f"{rule_id} not reported; got {sorted(ids)}"
    finding = next(f for f in findings if f.rule_id == rule_id)
    assert finding.location.path == "sample.py"
    assert finding.location.line >= 1
    assert finding.message
    assert finding.root_cause
    assert finding.snippet is not None
    assert finding.evidence


PATTERN_CASES = [
    ("CS-B101", "web/app.js", "if (x = getValue()) { run() }\n"),
    ("CS-B102", "web/app.js", "if (value == NaN) { fail() }\n"),
    ("CS-B105", "web/app.js", "items.forEach(async (item) => { await save(item) })\n"),
    ("CS-B106", "App.java", 'class A { void f(String s) { if (s == "x") { } } }\n'),
    ("CS-Q101", "web/legacy.js", "var counter = 0\n"),
    ("CS-Q102", "web/legacy.js", "if (a == b) { run() }\n"),
]


@pytest.mark.parametrize(("rule_id", "rel_path", "content"), PATTERN_CASES)
def test_pattern_rule_detects_positive_case(
    tmp_path: Path, rule_id: str, rel_path: str, content: str
):
    findings = run_snippet(tmp_path, {rel_path: content})
    ids = {f.rule_id for f in findings}
    assert rule_id in ids, f"{rule_id} not reported; got {sorted(ids)}"
    finding = next(f for f in findings if f.rule_id == rule_id)
    assert finding.location.path == rel_path


def test_clean_project_has_no_bug_or_security_findings(example_project):
    root = example_project("clean-python")
    findings = run_packs(root)
    high = [f for f in findings if f.rule_id.startswith(("CS-B", "CS-S")) and f.severity.rank <= 2]
    assert high == [], [f"{f.rule_id}@{f.location.path}:{f.location.line}" for f in high]


def test_disabled_rules_are_skipped(tmp_path: Path):
    code = "def f(x):\n    if x == None:\n        return 1\n    return 2\n"
    with_rule = run_snippet(tmp_path / "a", {"sample.py": code})
    without = run_snippet(tmp_path / "b", {"sample.py": code}, disabled=["CS-B003"])
    assert any(f.rule_id == "CS-B003" for f in with_rule)
    assert not any(f.rule_id == "CS-B003" for f in without)


def test_rule_catalog_metadata_is_consistent():
    packs = load_rule_packs()
    seen: set[str] = set()
    for pack_name, rules in packs.items():
        assert rules, pack_name
        for rule in rules:
            meta = rule.meta
            assert meta.id.startswith("CS-"), meta.id
            assert meta.id not in seen, f"duplicate rule id {meta.id}"
            seen.add(meta.id)
            assert meta.title
            assert meta.description
            assert meta.remediation
            assert 0.0 < meta.confidence <= 1.0
            assert meta.languages
    assert len(seen) >= 50


def test_autofix_rules_are_marked():
    packs = load_rule_packs()
    autofix = {r.meta.id for r in packs["bughunter"] + packs["quality"] if r.meta.autofix}
    assert {"CS-B001", "CS-B002", "CS-B003", "CS-Q001", "CS-Q007"} <= autofix


def test_snippet_and_location_are_accurate(tmp_path: Path):
    code = "x = 1\n\ndef f():\n    if x == None:\n        return True\n    return False\n"
    findings = run_snippet(tmp_path, {"sample.py": code})
    f = next(f for f in findings if f.rule_id == "CS-B003")
    assert f.location.line == 4
    assert f.snippet == "if x == None:"
    assert f.validation_method.value == "static_ast"
    assert f.category.value == "bug"
