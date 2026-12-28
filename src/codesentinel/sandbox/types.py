"""Data contracts shared by isolated and trusted fixture runtimes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from codesentinel.core.config import SandboxSettings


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
