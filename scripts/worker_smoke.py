"""Black-box worker crash/recovery check against a fresh embedded database.

Run with the target environment's Python, including from a wheel install. A controlled
child exits without finalizers after assessment is committed, before repair planning.
No subprocess ever imports or executes files from the sample.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

_CRASH = """
import os
from codesentinel.workflow.handlers import StageHandlers
from codesentinel.worker import main

async def cut(self, key):
    os._exit(72)

StageHandlers._stage_repair_planning = cut
main()
"""


def smoke(tmp: Path) -> dict[str, object]:
    from codesentinel.core.config import Settings
    from codesentinel.services import build_container

    src = tmp / "sample"
    src.mkdir()
    data = tmp / "state"
    program = "def collect(item, values=[]):\n    values.append(item)\n    return values\n"
    (src / "sample.py").write_text(program)
    env = {
        "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin",
        "HOME": str(tmp),
        "LANG": "C.UTF-8",
        "CODESENTINEL_DATA_DIR": str(data),
        "CODESENTINEL_PROJECTS_ROOT": str(src),
    }
    # Neither a control-plane file nor a database URL is inherited.
    settings = Settings(data_dir=data, database_url=f"sqlite:///{data}/codesentinel.db", models={})
    app = build_container(settings, load_plugins=False)
    try:
        key = app.audits.create(path=str(src), mode="audit", queue=True)["id"]
    finally:
        app.close()

    def child(*args: str, code: int = 0) -> str:
        proc = subprocess.run(  # noqa: S603 -- fixed child interpreter and literal input
            [sys.executable, "-I", *args],
            env=env,
            cwd=tmp,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != code:
            raise RuntimeError(f"Expected child status {code}, got {proc.returncode}")
        return proc.stdout

    def state():
        return json.loads(child("-m", "codesentinel", "status", key, "--json"))["task"]

    child("-c", _CRASH, "--once", code=72)
    abandoned = state()
    before = abandoned["workflow"]
    assert abandoned["status"] == "running"
    stages = {s["key"]: s for s in before["stages"]}
    assert stages["severity_assessment"]["status"] == "succeeded"
    assert stages["repair_planning"]["status"] == "running"
    app = build_container(settings, load_plugins=False)
    try:
        ids = {f["id"] for f in app.findings.list(task_id=key)["items"]}
        assert ids
    finally:
        app.close()
    child("-m", "codesentinel.worker", "--once")
    assert state()["status"] == "running", "must not steal an interrupted job"
    child("-m", "codesentinel.worker", "--once", "--recover")
    done = state()
    after = done["workflow"]
    assert done["status"] == after["status"] == "completed"
    assert after["id"] == before["id"]
    for stage in after["stages"]:
        old = stages.get(stage["key"])
        if old and old["status"] == "succeeded":
            assert stage == old, f"repeated completed stage {stage['key']}"
    app = build_container(settings, load_plugins=False)
    try:
        final = app.findings.list(task_id=key)["items"]
        assert {f["id"] for f in final} == ids
        assert len(final) == len(ids)
    finally:
        app.close()
    report = json.loads(child("-m", "codesentinel", "report", "--task", key, "--json"))
    assert report["task"]["status"] == "completed"
    assert (src / "sample.py").read_text() == program
    return {
        "interrupted_before": "repair_planning",
        "child_exit": 72,
        "preserved_finding_ids": len(ids),
        "ordinary_worker_skipped": True,
        "same_execution": True,
        "report": "completed",
    }


if __name__ == "__main__":
    if os.getenv("CODESENTINEL_DATABASE_URL"):
        sys.exit("Run without a database override.")
    with tempfile.TemporaryDirectory(prefix="codesentinel-worker-") as folder:
        print(json.dumps(smoke(Path(folder))))
