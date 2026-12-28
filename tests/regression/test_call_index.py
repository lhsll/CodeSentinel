"""Grammar compatibility and graceful degradation tests."""

from __future__ import annotations

import pytest

from codesentinel.discovery import calls
from codesentinel.scanner import walk_project


@pytest.mark.parametrize(
    ("filename", "text", "caller", "callee"),
    [
        ("a.py", "def run():\n    print(3)", "run", "print"),
        ("a.js", "function run(){ console.log(1); }", "run", "console.log"),
        ("a.ts", "const run=():void=>send(2);", "run", "send"),
        ("a.tsx", "const run=()=> <span>{view(2)}</span>;", "run", "view"),
        ("Worker.java", "class Worker{void run(){io.print(1);}}", "run", "io.print"),
        ("main.rs", "fn run(){ serve(1); }", "run", "serve"),
        ("main.go", "package main\nfunc run(){fmt.Println(5)}", "run", "fmt.Println"),
    ],
)
def test_grammar(tmp_path, filename, text, caller, callee):
    (tmp_path / filename).write_text(text)
    index = calls.index_calls(walk_project(tmp_path))
    assert index.indexed == 1
    assert [(x.path, x.caller, x.callee) for x in index.sites] == [(filename, caller, callee)]


def test_budgets(tmp_path, monkeypatch):
    (tmp_path / "one.py").write_text("print(1);print(2)")
    (tmp_path / "two.py").write_text("if bad")
    (tmp_path / "three.md").write_text("Notes")
    inventory = walk_project(tmp_path)
    assert calls.index_calls(inventory, byte_limit=1).truncated
    assert calls.index_calls(inventory, limit=1).truncated
    assert calls.index_calls(inventory).malformed == 1

    def missing(*args):
        raise ImportError

    monkeypatch.setattr(calls, "_parser", missing)
    assert calls.index_calls(inventory).missing == ["python"]


async def test_cli_service_and_report_use_same_index(container, example_project):
    root = example_project("multilang")
    scanned = container.projects.scan(root)["architecture"]["call_index"]
    assert scanned["sites"]
    key = container.audits.create(path=str(root))["id"]
    await container.audits.run(key)
    assert container.reports.get_by_task(key)["content"]["architecture"]["call_index"] == scanned


def test_directory_with_1002_files_is_bounded(tmp_path):
    for i in range(1002):
        (tmp_path / f"f{i:04d}.py").write_text("x = 4\n")
    inv = walk_project(tmp_path, max_files=1000)
    assert len(inv.files) == 1000
    assert inv.truncated
