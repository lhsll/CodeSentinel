"""Sandboxed command execution: resource limits, sanitized env, timeout, audit trail."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import resource
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from codesentinel.core.config import SandboxSettings
from codesentinel.core.errors import PolicyError, SandboxError
from codesentinel.core.logging import get_logger
from codesentinel.core.redaction import redact

log = get_logger(__name__)

_FORBIDDEN_CWDS = ("/", "/etc", "/proc", "/sys", "/dev", "/root", "/boot", "/var/run")
_FORBIDDEN_PREFIXES = ("/proc", "/sys", "/dev")
_NETWORK_ENV = ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")


@dataclass
class SandboxPolicy:
    cpu_seconds: int = 180
    memory_mb: int = 1024
    file_size_mb: int = 128
    timeout_s: float = 300.0
    allow_network: bool = False
    max_output_bytes: int = 200_000
    allowed_env: tuple[str, ...] = ("PATH", "LANG", "LC_ALL", "TERM", "HOME", "TMPDIR")

    @classmethod
    def from_settings(cls, s: SandboxSettings) -> SandboxPolicy:
        return cls(
            cpu_seconds=s.cpu_seconds,
            memory_mb=s.memory_mb,
            file_size_mb=s.file_size_mb,
            timeout_s=s.timeout_s,
            allow_network=s.allow_network,
            max_output_bytes=s.max_output_bytes,
            allowed_env=tuple(s.allowed_env),
        )


@dataclass
class SandboxResult:
    command: list[str]
    cwd: str
    exit_code: int | None
    timed_out: bool
    duration_ms: int
    stdout: str = ""
    stderr: str = ""
    network_isolation: str = "none"
    killed_reason: str | None = None
    policy: dict[str, Any] = field(default_factory=dict)
    changed_files: dict[str, list[str]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


class SandboxRunner:
    """Runs commands with CPU/memory/file limits, sanitized environment and audit logging."""

    def __init__(
        self, audit_log_path: Path | None = None, *, allow_unshare_probe: bool = True
    ) -> None:
        self.audit_log_path = audit_log_path
        self._lock = threading.Lock()
        self.trusted = os.getenv("CODESENTINEL_TRUSTED_FIXTURES") == "1" and os.geteuid() != 0
        self._netns_available: bool | None = None
        if self.trusted and allow_unshare_probe:
            self._netns_available = self._probe_netns()

    @staticmethod
    def _probe_netns() -> bool:
        if shutil.which("unshare") is None:
            return False
        try:
            probe = subprocess.run(
                ["unshare", "-rn", "true"], capture_output=True, timeout=5, check=False
            )
            return probe.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def network_isolation_mode(self, allow_network: bool) -> str:
        if not self.trusted:
            return "podman-required" if shutil.which("podman") else "blocked"
        if allow_network:
            return "disabled-by-policy"
        return "netns" if self._netns_available else "proxy-blackhole"

    def validate_cwd(self, cwd: Path) -> Path:
        resolved = Path(cwd).resolve()
        if not resolved.is_dir():
            raise SandboxError(f"sandbox cwd does not exist: {cwd}")
        text = str(resolved)
        home = str(Path.home().resolve())
        if (
            text in _FORBIDDEN_CWDS
            or text == home
            or any(text == p or text.startswith(p + "/") for p in _FORBIDDEN_PREFIXES)
        ):
            raise PolicyError(f"refusing to execute commands in protected directory: {text}")
        return resolved

    def _build_env(
        self, policy: SandboxPolicy, overrides: dict[str, str] | None, cwd: Path
    ) -> dict[str, str]:
        env: dict[str, str] = {}
        for key in policy.allowed_env:
            if key in os.environ:
                env[key] = os.environ[key]
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        env["HOME"] = str(cwd)
        env["TMPDIR"] = str(cwd / ".tmp") if (cwd / ".tmp").exists() else tempfile.gettempdir()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["CI"] = "1"
        if overrides:
            for k, v in overrides.items():
                if any(
                    s in k.upper() for s in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")
                ):
                    raise PolicyError(
                        f"refusing to pass credential-like environment variable {k} to sandbox"
                    )
                env[k] = v
        if not policy.allow_network:
            for key in _NETWORK_ENV:
                env[key] = "http://127.0.0.1:9"
            env["no_proxy"] = ""
            env["NO_PROXY"] = ""
        return env

    def _preexec(self, policy: SandboxPolicy):
        cpu = policy.cpu_seconds
        mem = policy.memory_mb * 1024 * 1024
        fsize = policy.file_size_mb * 1024 * 1024
        drop_to_nobody = os.geteuid() == 0

        def _apply() -> None:
            os.setsid()
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 5))
            resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
            resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            with contextlib.suppress(ValueError, OSError):
                resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
            if drop_to_nobody:
                try:
                    import pwd

                    nobody = pwd.getpwnam("nobody")
                    os.setgid(nobody.pw_gid)
                    os.setuid(nobody.pw_uid)
                except (KeyError, OSError):
                    pass

        return _apply

    def run(
        self,
        command: list[str],
        *,
        cwd: Path,
        policy: SandboxPolicy | None = None,
        env: dict[str, str] | None = None,
        task_id: str | None = None,
        audit_files: bool = False,
        stdin_data: str | None = None,
    ) -> SandboxResult:
        if not command or not isinstance(command, list):
            raise SandboxError("command must be a non-empty argument list")
        policy = policy or SandboxPolicy()
        workdir = self.validate_cwd(cwd)
        if not self.trusted:
            from codesentinel.sandbox import oci

            if stdin_data is not None:
                raise PolicyError("standard input disabled")
            isolated = oci.run(command, workdir, policy)
            self._audit(isolated, task_id)
            return isolated
        if not policy.allow_network and self._netns_available:
            command = ["unshare", "-rn", *command]
        child_env = self._build_env(policy, env, workdir)
        mode = self.network_isolation_mode(policy.allow_network)
        before = snapshot_tree(workdir) if audit_files else None

        started = time.perf_counter()
        timed_out = False
        killed_reason: str | None = None
        exit_code: int | None = None
        stdout_text = ""
        stderr_text = ""
        with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
            stdin_arg: Any = subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL
            try:
                proc = subprocess.Popen(
                    command,
                    cwd=str(workdir),
                    env=child_env,
                    stdin=stdin_arg,
                    stdout=out_f,
                    stderr=err_f,
                    preexec_fn=self._preexec(policy),
                    close_fds=True,
                )
            except FileNotFoundError:
                result = SandboxResult(
                    command=command,
                    cwd=str(workdir),
                    exit_code=127,
                    timed_out=False,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    stderr=f"command not found: {command[0]}",
                    network_isolation=mode,
                    killed_reason="not_found",
                    policy=policy.__dict__,
                )
                self._audit(result, task_id)
                return result
            except OSError as exc:
                raise SandboxError(f"failed to start sandboxed command: {exc}") from exc
            try:
                if stdin_data is not None and proc.stdin is not None:
                    proc.stdin.write(stdin_data.encode("utf-8"))
                    proc.stdin.close()
                exit_code = proc.wait(timeout=policy.timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                killed_reason = "timeout"
                self._kill_group(proc)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                exit_code = proc.returncode
            except BaseException:
                self._kill_group(proc)
                raise
            out_f.seek(0)
            err_f.seek(0)
            stdout_text = out_f.read(policy.max_output_bytes).decode("utf-8", errors="replace")
            stderr_text = err_f.read(policy.max_output_bytes).decode("utf-8", errors="replace")

        if exit_code is not None and exit_code < 0:
            sig = -exit_code
            if sig == signal.SIGXCPU:
                killed_reason = "cpu_limit"
            elif sig == signal.SIGXFSZ:
                killed_reason = "file_size_limit"
            elif sig == signal.SIGKILL and killed_reason is None:
                killed_reason = "killed"

        changed: dict[str, list[str]] = {}
        if before is not None:
            after = snapshot_tree(workdir)
            changed = diff_snapshots(before, after)

        result = SandboxResult(
            command=[redact(c) for c in command],
            cwd=str(workdir),
            exit_code=exit_code,
            timed_out=timed_out,
            duration_ms=int((time.perf_counter() - started) * 1000),
            stdout=stdout_text,
            stderr=stderr_text,
            network_isolation=mode,
            killed_reason=killed_reason,
            policy={
                "cpu_seconds": policy.cpu_seconds,
                "memory_mb": policy.memory_mb,
                "file_size_mb": policy.file_size_mb,
                "timeout_s": policy.timeout_s,
                "allow_network": policy.allow_network,
            },
            changed_files=changed,
        )
        self._audit(result, task_id)
        return result

    @staticmethod
    def _kill_group(proc: subprocess.Popen[Any]) -> None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            with contextlib.suppress(OSError):
                proc.kill()

    def _audit(self, result: SandboxResult, task_id: str | None) -> None:
        entry = {
            "ts": datetime.now(UTC).isoformat(),
            "task_id": task_id,
            "command": result.command,
            "cwd": result.cwd,
            "exit_code": result.exit_code,
            "timed_out": result.timed_out,
            "killed_reason": result.killed_reason,
            "duration_ms": result.duration_ms,
            "network_isolation": result.network_isolation,
            "changed_files": result.changed_files,
        }
        if self.audit_log_path is not None:
            try:
                self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
                with self._lock, open(self.audit_log_path, "a", encoding="utf-8") as fh:
                    fh.write(redact(json.dumps(entry, ensure_ascii=False)) + "\n")
            except OSError as exc:
                log.warning("cannot write sandbox audit log: %s", exc)


def snapshot_tree(
    root: Path,
    *,
    max_files: int = 3000,
    skip_dirs: tuple[str, ...] = (".git", "node_modules", ".venv", "__pycache__"),
) -> dict[str, str]:
    """Hash files under ``root`` (relative path → sha256:size) for change auditing."""
    snapshot: dict[str, str] = {}
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            try:
                data = path.read_bytes()
            except OSError:
                continue
            snapshot[rel] = f"{hashlib.sha256(data).hexdigest()}:{len(data)}"
            count += 1
            if count >= max_files:
                return snapshot
    return snapshot


def diff_snapshots(before: dict[str, str], after: dict[str, str]) -> dict[str, list[str]]:
    added = sorted(k for k in after if k not in before)
    deleted = sorted(k for k in before if k not in after)
    modified = sorted(k for k in after if k in before and after[k] != before[k])
    return {"added": added, "modified": modified, "deleted": deleted}
