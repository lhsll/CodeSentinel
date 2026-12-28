"""Test runner: executes the project's test command inside the sandbox and parses results."""

from __future__ import annotations

import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from codesentinel.core.logging import get_logger
from codesentinel.core.redaction import redact
from codesentinel.sandbox.runner import SandboxPolicy, SandboxRunner

log = get_logger(__name__)

_COUNT_PATTERNS = {
    "passed": re.compile(r"(\d+)\s+passed\b"),
    "failed": re.compile(r"(\d+)\s+failed\b"),
    "errors": re.compile(r"(\d+)\s+errors?\b"),
    "skipped": re.compile(r"(\d+)\s+(?:skipped|ignored)\b"),
}
_NO_TESTS = re.compile(
    r"no tests ran|collected 0 items|ran 0 tests|0 passing|tests:\s+0 total|no test files", re.I
)
_UNITTEST_RAN = re.compile(r"Ran (\d+) tests?")
_UNITTEST_FAILED = re.compile(r"FAILED \((?:failures=(\d+))?(?:,\s*)?(?:errors=(\d+))?\)")
_NODE_PASS = re.compile(r"^# pass (\d+)", re.M)
_NODE_FAIL = re.compile(r"^# fail (\d+)", re.M)
_CARGO = re.compile(r"test result: \w+\. (\d+) passed; (\d+) failed; (\d+) ignored")


@dataclass
class TestResult:
    status: str  # passed | failed | no_tests | error | timeout
    exit_code: int | None = None
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    duration_ms: int = 0
    output_excerpt: str = ""
    command: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    network_isolation: str = "none"

    @property
    def ok(self) -> bool:
        return self.status in ("passed", "no_tests")


def parse_test_output(text: str, exit_code: int | None, timed_out: bool) -> TestResult:
    """Parse common test runner summaries into structured counts."""
    result = TestResult(status="error", exit_code=exit_code)
    if timed_out:
        result.status = "timeout"
        return result
    tail = "\n".join(text.splitlines()[-40:])
    counts = {}
    for key, pattern in _COUNT_PATTERNS.items():
        matches = pattern.findall(tail)
        counts[key] = int(matches[-1]) if matches else 0
    node_pass = _NODE_PASS.findall(text)
    node_fail = _NODE_FAIL.findall(text)
    if node_pass or node_fail:
        counts["passed"] = int(node_pass[-1]) if node_pass else 0
        counts["failed"] = int(node_fail[-1]) if node_fail else 0
    cargo = _CARGO.findall(text)
    if cargo:
        p, f, s = cargo[-1]
        counts.update(passed=int(p), failed=int(f), skipped=int(s))
    unittest_ran = _UNITTEST_RAN.findall(text)
    if unittest_ran:
        total = int(unittest_ran[-1])
        failed_m = _UNITTEST_FAILED.search(text)
        failures = int(failed_m.group(1) or 0) if failed_m else 0
        errors = int(failed_m.group(2) or 0) if failed_m and failed_m.group(2) else 0
        counts["failed"] = failures
        counts["errors"] = errors
        counts["passed"] = max(0, total - failures - errors)
        if "OK" in tail and failures == 0 and errors == 0:
            counts["passed"] = total
    result.passed = counts.get("passed", 0)
    result.failed = counts.get("failed", 0)
    result.errors = counts.get("errors", 0)
    result.skipped = counts.get("skipped", 0)
    total = result.passed + result.failed + result.errors + result.skipped

    if _NO_TESTS.search(text) and exit_code in (0, 5):
        result.status = "no_tests"
        return result
    if exit_code == 0:
        result.status = "passed" if (result.failed == 0 and result.errors == 0) else "failed"
        return result
    if exit_code in (126, 127) and total == 0:
        result.status = "error"
        return result
    if total == 0 and exit_code == 2 and "error" not in text.lower():
        result.status = "error"
        return result
    result.status = "failed"
    return result


class TestRunner:
    __test__ = False  # not a pytest test class

    def __init__(
        self, sandbox: SandboxRunner | None = None, policy: SandboxPolicy | None = None
    ) -> None:
        self.sandbox = sandbox or SandboxRunner()
        self.policy = policy

    def resolve_command(self, command: list[str]) -> tuple[list[str] | None, str | None]:
        if not command:
            return None, "empty test command"
        exe = command[0]
        if exe in ("python3", "python"):
            return [sys.executable, *command[1:]], None
        resolved = shutil.which(exe)
        if resolved is None:
            return None, f"test runner binary not available: {exe}"
        return [resolved, *command[1:]], None

    def run(
        self,
        *,
        workdir: str | Path,
        command: list[str],
        timeout_s: float = 300.0,
        kind: str = "regression",
        task_id: str | None = None,
        sandbox_policy: SandboxPolicy | None = None,
    ) -> TestResult:
        resolved, error = self.resolve_command(command) if self.sandbox.trusted else (command, None)
        if resolved is None:
            return TestResult(
                status="error", command=list(command), notes=[error or "unresolved command"]
            )
        policy = sandbox_policy or self.policy
        if policy is None:
            policy = SandboxPolicy(timeout_s=timeout_s)
        else:
            policy = SandboxPolicy(**{**policy.__dict__, "timeout_s": timeout_s})
        run = self.sandbox.run(
            resolved,
            cwd=Path(workdir),
            policy=policy,
            task_id=task_id,
            audit_files=True,
            env={"PYTHONPATH": str(Path(workdir).resolve())}
            if "pytest" in " ".join(resolved)
            else None,
        )
        combined = (run.stdout or "") + ("\n" + run.stderr if run.stderr else "")
        parsed = parse_test_output(combined, run.exit_code, run.timed_out)
        parsed.duration_ms = run.duration_ms
        parsed.command = list(command)
        parsed.network_isolation = run.network_isolation
        excerpt = redact(combined.strip())
        parsed.output_excerpt = excerpt[-4000:]
        if run.timed_out:
            parsed.notes.append(f"test run timed out after {timeout_s}s")
        if run.killed_reason in ("cpu_limit", "file_size_limit"):
            parsed.notes.append(f"sandbox terminated the process: {run.killed_reason}")
        if kind == "baseline":
            parsed.notes.append("baseline run (before repair)")
        log.info(
            "test run kind=%s status=%s passed=%s failed=%s exit=%s",
            kind,
            parsed.status,
            parsed.passed,
            parsed.failed,
            run.exit_code,
        )
        return parsed
