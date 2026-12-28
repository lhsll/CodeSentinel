"""Opt-in, offline rootless Podman backend. Local image, no mount or daemon socket."""

from __future__ import annotations

import contextlib
import os
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
from pathlib import Path
from typing import BinaryIO

from codesentinel.core.errors import PolicyError
from codesentinel.core.input_policy import exclude_local_file
from codesentinel.core.redaction import redact
from codesentinel.sandbox.types import SandboxPolicy, SandboxResult

# tar stream is created by the controller. No shell, dynamic command, or dependency install.
_BOOT = """import os,sys,tarfile
os.chdir('/tmp')
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as archive:
    archive.extractall(filter='data')
os.execvp('python3',['python3','-B','-m','pytest','-p','no:cacheprovider','-q'])
"""


def arguments(name: str, policy: SandboxPolicy) -> list[str]:
    return [
        "podman",
        "--remote=false",
        "run",
        "--rm",
        "--name",
        name,
        "--pull=never",
        "--network=none",
        "--http-proxy=false",
        "--log-driver=none",
        "--read-only",
        "--read-only-tmpfs=false",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pid=private",
        "--ipc=private",
        "--pids-limit=64",
        "--cpus=1",
        f"--timeout={int(policy.timeout_s) + 2}",
        f"--ulimit=cpu={policy.cpu_seconds}:{policy.cpu_seconds + 1}",
        f"--memory={policy.memory_mb}m",
        f"--memory-swap={policy.memory_mb}m",
        f"--tmpfs=/tmp:rw,nosuid,nodev,noexec,size={policy.file_size_mb}m,mode=1777",
        "--env=HOME=/tmp",
        "--env=PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",
        "--entrypoint=python3",
        "-i",
        "localhost/codesentinel-test:0.1.0",
        "-I",
        "-c",
        _BOOT,
    ]


def archive(root: Path, dest: BinaryIO, limit: int) -> None:
    size = 0
    count = 0
    with tarfile.open(fileobj=dest, mode="w|") as stream:
        for folder, dirs, files in os.walk(root):
            dirs[:] = [
                d
                for d in dirs
                if not exclude_local_file(d)
                and d not in {".git", ".venv", "node_modules", "__pycache__"}
            ]
            for name in files:
                path = Path(folder) / name
                if name == ".git" or name.lower().startswith(".env") or exclude_local_file(name):
                    continue
                if path.is_symlink() or not path.is_file():
                    raise PolicyError("non-regular sandbox input")
                size += path.stat().st_size
                count += 1
                if size > limit or count > 10000:
                    raise PolicyError("sandbox input exceeds quota")
                stream.add(path, arcname=path.relative_to(root).as_posix(), recursive=False)
    dest.seek(0)


def _read(pipe: BinaryIO, buf: bytearray, limit: int) -> None:
    with pipe:
        while chunk := pipe.read(65536):
            buf.extend(chunk[: max(0, limit - len(buf))])


def run(command: list[str], root: Path, p: SandboxPolicy) -> SandboxResult:

    t = time.monotonic()
    name = "cs-run-" + secrets.token_hex(12)
    out = SandboxResult(
        command=[redact(c) for c in command],
        cwd=str(root),
        exit_code=126,
        timed_out=False,
        duration_ms=0,
        network_isolation="blocked",
        killed_reason="blocked",
        stderr="Execution blocked: requires offline rootless Podman and the local pytest image",
    )
    if (
        not shutil.which("podman")
        or os.geteuid() == 0
        or p.allow_network
        or command != ["python3", "-m", "pytest", "-q"]
    ):
        return out
    clean = {
        "PATH": os.defpath + ":/usr/local/bin",
        "HOME": str(Path.home()),
        "XDG_RUNTIME_DIR": os.getenv("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"),
    }
    buf = bytearray()
    try:
        with tempfile.TemporaryFile() as stream:
            archive(root, stream, p.file_size_mb * 1024**2)
            with subprocess.Popen(
                arguments(name, p),
                cwd="/",
                env=clean,
                stdin=stream,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            ) as proc:
                if proc.stdout is None:
                    raise PolicyError("no sandbox pipe")
                reader = threading.Thread(
                    target=_read, args=(proc.stdout, buf, p.max_output_bytes + 1), daemon=True
                )
                reader.start()
                try:
                    code = proc.wait(timeout=p.timeout_s)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    out.timed_out = True
                    out.killed_reason = "timeout"
                    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                        subprocess.run(
                            ["podman", "--remote=false", "rm", "-f", name],
                            cwd="/",
                            env=clean,
                            timeout=5,
                            capture_output=True,
                            check=False,
                        )
                    return out
                reader.join(timeout=2)
                if reader.is_alive() or len(buf) > p.max_output_bytes or code in {125, 126, 127}:
                    return out
                out.network_isolation = "podman-none"
                out.exit_code = code
                out.stdout = redact(buf.decode(errors="replace"))
                out.stderr = ""
                out.killed_reason = None
    except (OSError, tarfile.TarError, PolicyError):
        return out
    finally:
        out.duration_ms = int(1000 * (time.monotonic() - t))
    return out
