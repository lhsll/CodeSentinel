"""Exercise the real sandbox dispatch with a self-contained, non-networked fixture.

Default requires a real, pre-built local rootless Podman image. --expect-blocked is
only for hosts without a runtime. It cannot satisfy the positive release gate.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path

from codesentinel.sandbox.runner import SandboxRunner
from codesentinel.sandbox.types import SandboxPolicy

SAMPLE = """import os
from pathlib import Path


def test_isolated_copy():
    assert os.geteuid() == 65534
    assert os.getegid() == 65534
    assert Path.cwd() == Path('/tmp')
    assert Path('data.txt').read_text() == 'in container'
    assert not Path('.env').exists()
    assert os.statvfs('/').f_flag & os.ST_RDONLY
    assert set(os.listdir('/sys/class/net')) <= {'lo'}
    Path('data.txt').write_text('changed in container')
"""


def run(path: Path, expect_blocked: bool) -> None:
    if not __debug__ or os.geteuid() == 0 or os.getenv("CODESENTINEL_TRUSTED_FIXTURES"):
        raise SystemExit("Use a normal user, default test policy, no -O.")
    src = path / "subject"
    src.mkdir()
    (src / "test_demo.py").write_text(SAMPLE)
    (src / ".env").write_text("fixture-only")
    (src / "data.txt").write_text("in container")
    log = path / "audit.jsonl"
    box = SandboxRunner(audit_log_path=log)
    assert not box.trusted
    argv = ["python3", "-m", "pytest", "-q"]
    result = box.run(argv, cwd=src, policy=SandboxPolicy(timeout_s=45))
    if expect_blocked:
        assert result.exit_code == 126
        assert result.network_isolation == "blocked"
        assert result.killed_reason == "blocked"
    else:
        assert result.ok, "Podman/image/isolation check failed: not verified"
        assert "1 passed" in result.stdout
        assert result.network_isolation == "podman-none"
    assert (src / "data.txt").read_text() == "in container"
    unsupported = box.run(["false"], cwd=src)
    assert unsupported.exit_code == 126
    assert unsupported.network_isolation == "blocked"
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(events) == 2
    print(
        json.dumps(
            {
                "expected_block": expect_blocked,
                "mode": result.network_isolation,
                "exit": result.exit_code,
                "input_unchanged": True,
                "records": len(events),
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-blocked", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="cs-oci-smoke-") as tmp:
        run(Path(tmp), args.expect_blocked)
