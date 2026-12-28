"""Live app + generated local fixtures, no external runners required."""

from __future__ import annotations

import io
import tarfile

import pytest
from pydantic import ValidationError as Invalid

from codesentinel.api.app import run_server
from codesentinel.core.config import ModelProviderConfig, Settings
from codesentinel.core.errors import ConfigError, ConflictError, PolicyError, ValidationError
from codesentinel.core.leases import exclusive
from codesentinel.repair.patch import make_unified_diff
from codesentinel.repair.policy import compare_tests, patch_allowed
from codesentinel.sandbox import oci
from codesentinel.sandbox.runner import SandboxPolicy, SandboxRunner
from codesentinel.storage.repositories import TaskRepository
from codesentinel.worker import claim_one


def test_queue_is_durable_and_not_inline(client, example_project, container):
    import asyncio

    root = example_project("no-tests")
    held = container.audits.create(path=str(root))["id"]
    item = client.post("/api/v1/audits", json={"path": str(root), "queue": True}).json()
    assert item["status"] == "pending"
    assert asyncio.run(claim_one(container)) == item["id"]
    assert asyncio.run(claim_one(container)) is None
    assert container.audits.get(held)["status"] == "pending"
    assert client.get("/api/v1/audits/" + item["id"]).json()["status"] == "completed"


async def test_abandoned_worker_requires_explicit_recovery(container, example_project):
    key = container.audits.create(path=str(example_project("no-tests")), queue=True)["id"]
    with container.db.session() as s:
        TaskRepository(s).get(key).status = "running"
    assert await claim_one(container) is None
    with exclusive(container.settings.resolved_data_dir(), key):
        assert await claim_one(container, recover=True) is None
        with pytest.raises(ConflictError):
            await container.audits.resume(key)
    assert await claim_one(container, recover=True) == key
    assert container.audits.get(key)["status"] == "completed"
    with pytest.raises(ConflictError):
        await container.workflow.run(key, expected="pending")


def test_origin_and_directory_policy(client, tmp_path):
    from starlette.websockets import WebSocketDisconnect

    assert (
        client.get("/api/v1/health", headers={"Origin": "https://not-local.invalid"}).status_code
        == 403
    )
    assert client.get("/api/v1/health", headers={"host": "other.invalid"}).status_code == 403
    assert client.post("/api/v1/projects", json={"path": str(tmp_path.parent)}).status_code == 422
    assert (
        client.put(
            "/api/v1/config", json={"key": "sandbox.allowed_env", "value": ["X"]}
        ).status_code
        == 400
    )
    assert (
        client.post("/api/v1/audits", json={"mode": "UNRECOGNISED_VALUE"}).text.find(
            "UNRECOGNISED_VALUE"
        )
        == -1
    )
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/api/v1/ws/tasks/unknown", headers={"origin": "https://not-local.invalid"}
        ):
            pytest.fail("cross-origin websocket accepted")
    from ipaddress import IPv4Address

    with pytest.raises(ConfigError):
        run_server(host=str(IPv4Address(0)))


def test_no_project_config_discovery(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "codesentinel.yaml"
    config.write_text("audit: {max_ai_files: 8}")
    assert Settings.load().audit.max_ai_files != 8
    monkeypatch.setenv("CODESENTINEL_CONFIG", str(config))
    assert Settings.load().audit.max_ai_files == 8
    config.write_text("api_port: invalid_value")
    with pytest.raises(ConfigError, match="invalid configuration") as err:
        Settings.load()
    assert "invalid_value" not in str(err.value)
    for bad in ["http://remote.invalid", "https://user@demo.invalid", "https://demo.invalid/?s=x"]:
        with pytest.raises(Invalid):
            ModelProviderConfig(id="demo", type="openai", model="m", base_url=bad)


def test_default_does_not_run_on_host(tmp_path, monkeypatch):
    monkeypatch.delenv("CODESENTINEL_TRUSTED_FIXTURES")
    monkeypatch.setattr(oci.shutil, "which", lambda name: None)
    box = SandboxRunner(audit_log_path=tmp_path / "audit.jsonl")
    assert box.network_isolation_mode(False) == "blocked"
    outcome = box.run(["python3", "-c", 'open("marker", "w").close()'], cwd=tmp_path)
    assert outcome.exit_code == 126
    assert not (tmp_path / "marker").exists()
    assert "blocked" in (tmp_path / "audit.jsonl").read_text()
    with pytest.raises(PolicyError):
        box.run(["true"], cwd=tmp_path, stdin_data="input")


def test_rootless_manifest_and_limited_input(tmp_path):
    args = oci.arguments("fixture", SandboxPolicy())
    for k in [
        "--cap-drop=ALL",
        "--read-only",
        "--network=none",
        "--user=65534:65534",
        "--pull=never",
        "--pid=private",
        "--pids-limit=64",
    ]:
        assert k in args
    assert not any("socket" in x or "--volume" in x or "--mount" in x for x in args)
    for name in [".git", ".env", "file.key", "test_app.py"]:
        (tmp_path / name).write_text("text")
    out = io.BytesIO()
    oci.archive(tmp_path, out, 100)
    with tarfile.open(fileobj=out) as archive:
        assert archive.getnames() == ["test_app.py"]
    with pytest.raises(PolicyError):
        oci.archive(tmp_path, io.BytesIO(), 1)
    (tmp_path / "link").symlink_to(tmp_path / "test_app.py")
    with pytest.raises(PolicyError):
        oci.archive(tmp_path, io.BytesIO(), 100)


def test_only_single_source_edits():
    patch = make_unified_diff("app.py", "a=2\n", "a=3\n")
    assert patch_allowed(patch, "app.py", 2)
    assert patch_allowed("diff --git a/app.py b/app.py\nindex aa..bb 100644\n" + patch, "app.py", 2)
    for bad in ["", "test_app.py", "app.js", "../app.py", "/app.py", "setup.py", "tests/app.py"]:
        assert not patch_allowed(patch, bad, 3)
    for bad in [
        patch + "unknown\n",
        patch + patch,
        patch + "\x00",
        patch.replace("a/app", "a/other"),
    ]:
        assert not patch_allowed(bad, "app.py", 100)
    assert not patch_allowed(patch, "app.py", 1)
    assert compare_tests({"status": "passed", "passed": 2}, {"status": "no_tests"}) == (
        False,
        "failed",
    )
    assert compare_tests({"status": "passed", "passed": 2}, {"status": "passed", "passed": 0}) == (
        False,
        "failed",
    )


async def test_fixed_does_not_equal_verified(container, example_project):
    root = example_project("no-tests")
    before = (root / "service.py").read_bytes()
    key = container.audits.create(path=str(root))["id"]
    await container.audits.run(key)
    f = next(f for f in container.audits.findings(key)["items"] if f["rule_id"] == "CS-B003")
    with pytest.raises(ValidationError):
        container.findings.update_status(f["id"], "fix_planned")
    with pytest.raises(ValidationError):
        await container.repairs.fix_task("unrelated", finding_id=f["id"])
    batch = await container.repairs.fix_task(key, auto=True)
    assert any(a["status"] == "succeeded" for a in batch["outcomes"])
    state = container.findings.get(f["id"])
    assert state["status"] == "fixed"
    with pytest.raises(ValidationError):
        container.findings.update_status(f["id"], "verified")
    assert container.reports.get_by_task(key)["summary"]["verified_fixed"] == 0
    assert (root / "service.py").read_bytes() == before


async def test_blocked_regression_never_verifies(settings, git_project, monkeypatch):
    from codesentinel.services.container import build_container

    monkeypatch.delenv("CODESENTINEL_TRUSTED_FIXTURES")
    original = oci.shutil.which
    monkeypatch.setattr(
        oci.shutil,
        "which",
        lambda name, *a, **kw: None if name == "podman" else original(name, *a, **kw),
    )
    root = git_project()
    app = build_container(settings, load_plugins=False)
    try:
        key = app.audits.create(path=str(root), mode="audit_fix")["id"]
        result = await app.audits.run(key)
        assert result["status"] == "completed"
        outcomes = app.repairs.list(task_id=key)["items"]
        assert outcomes
        assert all(attempt["status"] == "rolled_back" for attempt in outcomes)
        assert not result["finding_counts"]["by_status"].get("verified")
        assert "== None" in (root / "app.py").read_text()
    finally:
        app.close()


def test_workspaces_must_not_overlap_the_source(tmp_path):
    from codesentinel.core.errors import SandboxError
    from codesentinel.repair.worktree import WorktreeManager

    manager = WorktreeManager(tmp_path / "sandbox")
    with pytest.raises(SandboxError):
        manager.create(tmp_path, "a", "a")
    with pytest.raises(SandboxError):
        manager.create(tmp_path / "sandbox", "a", "a")


async def test_stage_summary_distinguishes_skipped_tests(container, example_project):
    root = example_project("no-tests")
    key = container.audits.create(path=str(root), mode="audit_fix")["id"]
    detail = await container.audits.run(key)
    from codesentinel.core.enums import Stage

    summary = next(
        s["summary"]
        for s in detail["workflow"]["stages"]
        if s["key"] == Stage.REGRESSION_TESTING.value + "#r1"
    )
    assert summary["passed"] == 0
    assert summary["skipped"] >= 1
    assert detail["finding_counts"]["by_status"].get("fixed", 0) > 0
    assert detail["finding_counts"]["by_status"].get("verified", 0) == 0
