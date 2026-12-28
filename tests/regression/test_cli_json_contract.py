"""A change of output mode must not turn failed checks into successful commands."""

import json

from typer.testing import CliRunner

from codesentinel.cli.main import app


def invoke(root, *args):
    return CliRunner().invoke(app, ["--data-dir", str(root), *args])


def test_json_report_to_stdout_and_markdown_export(data_dir, example_project):
    task = json.loads(invoke(data_dir, "audit", str(example_project("no-tests")), "--json").stdout)[
        "task"
    ]["id"]
    for flags in ([], ["-f", "markdown"], ["-f", "json"]):
        actual = invoke(data_dir, "report", "--task", task, "--json", *flags)
        assert actual.exit_code == 0
        assert json.loads(actual.stdout)["task_id"] == task
    dest = data_dir / "export.md"
    meta = invoke(data_dir, "--json", "report", "--task", task, "-o", str(dest))
    assert meta.exit_code == 0
    assert json.loads(meta.stdout)["format"] == "markdown"
    assert dest.read_text().startswith("# CodeSentinel Audit Report")


def test_json_test_command_propagates_failure(data_dir, example_project):
    task = json.loads(invoke(data_dir, "audit", str(example_project("cart")), "--json").stdout)[
        "task"
    ]["id"]
    result = invoke(data_dir, "test", "--task", task, "--json")
    body = json.loads(result.stdout)
    assert body["status"] == "failed"
    assert body["passed"] == body["failed"] == 1
    assert result.exit_code == 1
