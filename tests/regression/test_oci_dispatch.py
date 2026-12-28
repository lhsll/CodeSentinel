"""Command contract between the test runner and the untrusted OCI sandbox.

Untrusted execution is intentionally narrow: the sandbox accepts only the canonical
built-in pytest command ``["python3", "-m", "pytest", "-q"]`` verbatim.  These tests
pin that contract end to end with a fake Podman/OCI receiver: the canonical command
must be forwarded without host-side path resolution, and every non-canonical variant
must stay blocked without spawning Podman.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest

from codesentinel.sandbox import oci
from codesentinel.sandbox.runner import SandboxPolicy, SandboxRunner
from codesentinel.testing.runner import TestRunner

BUILTIN_PYTEST_COMMAND = ["python3", "-m", "pytest", "-q"]


class _FakePipe(io.BytesIO):
    """Minimal stdout pipe accepted by ``oci._read``."""


class _FakeProc:
    """Minimal ``subprocess.Popen`` stand-in that reports a successful run."""

    def __init__(self, output: bytes, returncode: int = 0) -> None:
        self.stdout = _FakePipe(output)
        self.returncode = returncode
        self.pid = 4242

    def __enter__(self) -> _FakeProc:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode


def _untrusted_runner(monkeypatch: pytest.MonkeyPatch) -> TestRunner:
    monkeypatch.delenv("CODESENTINEL_TRUSTED_FIXTURES", raising=False)
    sandbox = SandboxRunner(allow_unshare_probe=False)
    assert sandbox.trusted is False
    return TestRunner(sandbox, SandboxPolicy())


def _fake_oci_host(
    monkeypatch: pytest.MonkeyPatch,
    *,
    podman_available: bool = True,
    output: bytes = b"1 passed in 0.01s\n",
) -> tuple[list[list[str]], list[list[str]]]:
    """Install a fake Podman receiver and spy on commands reaching ``oci.run``."""

    received: list[list[str]] = []
    podman_calls: list[list[str]] = []

    monkeypatch.setattr(oci.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(
        oci.shutil,
        "which",
        lambda name: "/usr/bin/podman" if podman_available and name == "podman" else None,
    )

    def fake_popen(args: list[str], **kwargs: Any) -> _FakeProc:
        podman_calls.append(list(args))
        return _FakeProc(output)

    monkeypatch.setattr(oci.subprocess, "Popen", fake_popen)

    real_oci_run = oci.run

    def spy(command: list[str], root: Path, policy: SandboxPolicy) -> Any:
        received.append(list(command))
        return real_oci_run(command, root, policy)

    monkeypatch.setattr(oci, "run", spy)
    return received, podman_calls


def test_untrusted_dispatch_forwards_canonical_python_command_unresolved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    workdir = tmp_path / "project"
    workdir.mkdir()
    (workdir / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    runner = _untrusted_runner(monkeypatch)
    received, podman_calls = _fake_oci_host(monkeypatch)

    result = runner.run(workdir=workdir, command=BUILTIN_PYTEST_COMMAND, timeout_s=10)

    # The receiver gets the literal command (not an absolute interpreter path), so
    # oci.run's exact-match policy accepts it and actually starts the container.
    assert received == [BUILTIN_PYTEST_COMMAND]
    assert len(podman_calls) == 1
    args = podman_calls[0]
    assert args[0] == "podman"
    assert "localhost/codesentinel-test:0.1.0" in args
    assert "--network=none" in args
    assert result.exit_code == 0
    assert result.status == "passed"
    assert result.network_isolation == "podman-none"
    assert result.command == BUILTIN_PYTEST_COMMAND


@pytest.mark.parametrize(
    "command",
    [
        ["/usr/bin/python3", "-m", "pytest", "-q"],
        ["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        ["python", "-m", "pytest", "-q"],
        ["python3", "-m", "pytest"],
        ["python3", "-m", "pytest", "-q", "-k", "anything"],
    ],
)
def test_untrusted_dispatch_keeps_noncanonical_commands_blocked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, command: list[str]
) -> None:
    workdir = tmp_path / "project"
    workdir.mkdir()
    (workdir / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    runner = _untrusted_runner(monkeypatch)
    received, podman_calls = _fake_oci_host(monkeypatch)

    result = runner.run(workdir=workdir, command=command, timeout_s=10)

    assert received == [command]
    assert podman_calls == []
    assert result.exit_code == 126
    assert result.status == "error"
    assert result.network_isolation == "blocked"
    assert "Execution blocked" in result.output_excerpt
    assert result.passed == 0


def test_untrusted_dispatch_stays_blocked_without_podman(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    workdir = tmp_path / "project"
    workdir.mkdir()
    (workdir / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    runner = _untrusted_runner(monkeypatch)
    received, podman_calls = _fake_oci_host(monkeypatch, podman_available=False)

    result = runner.run(workdir=workdir, command=BUILTIN_PYTEST_COMMAND, timeout_s=10)

    assert received == [BUILTIN_PYTEST_COMMAND]
    assert podman_calls == []
    assert result.exit_code == 126
    assert result.status == "error"
    assert result.network_isolation == "blocked"
    assert result.passed == 0


def test_untrusted_dispatch_stays_blocked_when_network_is_allowed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    workdir = tmp_path / "project"
    workdir.mkdir()
    (workdir / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    monkeypatch.delenv("CODESENTINEL_TRUSTED_FIXTURES", raising=False)
    sandbox = SandboxRunner(allow_unshare_probe=False)
    assert sandbox.trusted is False
    runner = TestRunner(sandbox, SandboxPolicy(allow_network=True))
    received, podman_calls = _fake_oci_host(monkeypatch)

    result = runner.run(workdir=workdir, command=BUILTIN_PYTEST_COMMAND, timeout_s=10)

    assert received == [BUILTIN_PYTEST_COMMAND]
    assert podman_calls == []
    assert result.exit_code == 126
    assert result.status == "error"
    assert result.network_isolation == "blocked"
