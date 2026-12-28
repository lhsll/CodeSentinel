"""Sandbox and test-runner tests: limits, timeout, environment isolation, audit trail, output parsing."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from codesentinel.core.errors import PolicyError, SandboxError
from codesentinel.sandbox.runner import SandboxPolicy, SandboxRunner, diff_snapshots, snapshot_tree
from codesentinel.testing.runner import TestRunner, parse_test_output

PY = sys.executable


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    d = tmp_path / "work"
    d.mkdir()
    return d


def test_run_simple_command(workdir, tmp_path):
    audit = tmp_path / "audit.jsonl"
    runner = SandboxRunner(audit_log_path=audit)
    res = runner.run([PY, "-c", "print('hello sandbox')"], cwd=workdir, task_id="tsk_test")
    assert res.ok
    assert res.exit_code == 0
    assert "hello sandbox" in res.stdout
    assert res.network_isolation in ("netns", "proxy-blackhole")
    lines = [json.loads(line) for line in audit.read_text().splitlines()]
    assert lines[-1]["task_id"] == "tsk_test"
    assert lines[-1]["exit_code"] == 0
    assert lines[-1]["command"][0] == PY


def test_timeout_kills_process_group(workdir):
    runner = SandboxRunner(allow_unshare_probe=False)
    policy = SandboxPolicy(timeout_s=1.0)
    res = runner.run([PY, "-c", "import time; time.sleep(30)"], cwd=workdir, policy=policy)
    assert res.timed_out is True
    assert res.killed_reason == "timeout"
    assert res.exit_code != 0
    assert res.duration_ms < 8000


def test_memory_limit_enforced(workdir):
    runner = SandboxRunner(allow_unshare_probe=False)
    policy = SandboxPolicy(memory_mb=128, timeout_s=20)
    res = runner.run(
        [PY, "-c", "x = bytearray(600 * 1024 * 1024); print(len(x))"],
        cwd=workdir,
        policy=policy,
    )
    assert not res.ok
    assert "MemoryError" in res.stderr or res.killed_reason in ("killed", "cpu_limit")


def test_missing_binary_reports_not_found(workdir):
    runner = SandboxRunner(allow_unshare_probe=False)
    res = runner.run(["definitely-not-a-real-binary-xyz"], cwd=workdir)
    assert res.exit_code == 127
    assert res.killed_reason == "not_found"
    with pytest.raises(SandboxError):
        runner.run([], cwd=workdir)


def test_protected_cwd_is_refused(workdir):
    runner = SandboxRunner(allow_unshare_probe=False)
    for forbidden in ("/", "/etc", str(Path.home())):
        with pytest.raises(PolicyError):
            runner.run([PY, "-c", "print(1)"], cwd=Path(forbidden))
    with pytest.raises(SandboxError):
        runner.run([PY, "-c", "print(1)"], cwd=workdir / "missing")


def test_credential_env_is_refused_and_env_is_sanitised(workdir):
    runner = SandboxRunner(allow_unshare_probe=False)
    with pytest.raises(PolicyError):
        runner.run(
            [PY, "-c", "print(1)"], cwd=workdir, env={"OPENAI_API_KEY": "sk-test-1234567890"}
        )

    res = runner.run(
        [PY, "-c", "import os; print(sorted(os.environ))"],
        cwd=workdir,
        policy=SandboxPolicy(allow_network=False),
    )
    env_keys = set(res.stdout.strip().strip("[]").replace("'", "").split(", "))
    assert {"PATH", "HOME", "http_proxy", "https_proxy"} <= env_keys
    assert "OPENAI_API_KEY" not in env_keys

    res2 = runner.run(
        [PY, "-c", "import os; print(os.environ.get('http_proxy', 'unset'))"],
        cwd=workdir,
        policy=SandboxPolicy(allow_network=True),
    )
    assert res2.stdout.strip() == "unset"


def test_audit_files_tracks_added_modified_deleted(workdir):
    (workdir / "keep.txt").write_text("one", encoding="utf-8")
    (workdir / "remove.txt").write_text("bye", encoding="utf-8")
    runner = SandboxRunner(allow_unshare_probe=False)
    code = (
        "from pathlib import Path\n"
        "Path('new.txt').write_text('hello')\n"
        "Path('keep.txt').write_text('changed')\n"
        "Path('remove.txt').unlink()\n"
    )
    res = runner.run([PY, "-c", code], cwd=workdir, audit_files=True)
    assert res.ok
    assert res.changed_files["added"] == ["new.txt"]
    assert res.changed_files["modified"] == ["keep.txt"]
    assert res.changed_files["deleted"] == ["remove.txt"]


def test_snapshot_helpers(workdir):
    (workdir / "a.txt").write_text("x", encoding="utf-8")
    before = snapshot_tree(workdir)
    (workdir / "a.txt").write_text("y", encoding="utf-8")
    (workdir / "b.txt").write_text("z", encoding="utf-8")
    after = snapshot_tree(workdir)
    assert diff_snapshots(before, after) == {
        "added": ["b.txt"],
        "modified": ["a.txt"],
        "deleted": [],
    }


@pytest.mark.parametrize(
    ("text", "exit_code", "expected_status", "counts"),
    [
        ("5 passed, 1 failed, 2 skipped in 0.12s", 1, "failed", (5, 1, 0, 2)),
        ("10 passed in 0.30s", 0, "passed", (10, 0, 0, 0)),
        ("no tests ran in 0.01s", 5, "no_tests", (0, 0, 0, 0)),
        ("collected 0 items", 5, "no_tests", (0, 0, 0, 0)),
        ("Ran 4 tests in 0.002s\nOK", 0, "passed", (4, 0, 0, 0)),
        ("Ran 4 tests in 0.002s\nFAILED (failures=1, errors=1)", 1, "failed", (2, 1, 1, 0)),
        ("# pass 3\n# fail 1", 1, "failed", (3, 1, 0, 0)),
        ("test result: ok. 7 passed; 0 failed; 1 ignored", 0, "passed", (7, 0, 0, 1)),
        ("Tests:       1 failed, 2 passed, 3 total", 1, "failed", (2, 1, 0, 0)),
        ("", 127, "error", (0, 0, 0, 0)),
        ("something broke", 2, "error", (0, 0, 0, 0)),
        ("ImportError: boom", 1, "failed", (0, 0, 0, 0)),
    ],
)
def test_parse_test_output(text, exit_code, expected_status, counts):
    result = parse_test_output(text, exit_code, timed_out=False)
    assert result.status == expected_status
    assert (result.passed, result.failed, result.errors, result.skipped) == counts


def test_parse_test_output_timeout():
    assert parse_test_output("anything", None, timed_out=True).status == "timeout"


def test_test_runner_executes_pytest_and_parses(workdir, tmp_path):
    (workdir / "test_math.py").write_text(
        "def test_add():\n    assert 1 + 1 == 2\n", encoding="utf-8"
    )
    runner = TestRunner(SandboxRunner(allow_unshare_probe=False))
    res = runner.run(
        workdir=workdir,
        command=["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        timeout_s=120,
        kind="baseline",
    )
    assert res.status == "passed", res.output_excerpt
    assert res.passed == 1
    assert res.failed == 0
    assert res.command[0] == "python3"

    (workdir / "test_math.py").write_text(
        "def test_add():\n    assert 1 + 1 == 3\n", encoding="utf-8"
    )
    res2 = runner.run(
        workdir=workdir,
        command=["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        timeout_s=120,
    )
    assert res2.status == "failed"
    assert res2.failed == 1
    assert res2.exit_code != 0


def test_test_runner_reports_missing_binary(workdir):
    runner = TestRunner(SandboxRunner(allow_unshare_probe=False))
    res = runner.run(
        workdir=workdir, command=["definitely-missing-runner-xyz", "--test"], timeout_s=10
    )
    assert res.status == "error"
    assert "not available" in " ".join(res.notes)
    assert runner.resolve_command([]) == (None, "empty test command")
