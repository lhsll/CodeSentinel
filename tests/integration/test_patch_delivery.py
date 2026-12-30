"""One verified snapshot across CLI and REST, never an edit to the project."""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess

from typer.testing import CliRunner

from codesentinel.cli.main import app
from codesentinel.storage.repositories import FindingRepository, RepairRepository

HEADER = {"available", "reason", "bytes", "sha256", "source_sha256", "baseline", "regression"}
CART_AFTER = {"passed": 2, "failed": 0, "errors": 0, "skipped": 0}
CART_BEFORE = {**CART_AFTER, "passed": 1, "failed": 1}
# git_project contains two assertions in a single collected test.
GREET = {"passed": 1, "failed": 0, "errors": 0, "skipped": 0}


def cli(container, *args):
    return CliRunner().invoke(
        app, ["--data-dir", str(container.settings.resolved_data_dir()), *args]
    )


def good(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def audit(container, root, mode="audit_fix"):
    key = container.audits.create(path=str(root), mode=mode)["id"]
    assert asyncio.run(container.audits.run(key))["status"] == "completed"
    return key


def stored(root):
    return {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}


def check_one(client, container, root, repair_id, file, before, after, out):
    url = f"/api/v1/repairs/{repair_id}"
    detail = client.get(url).json()
    assert [r["kind"] for r in detail["tests"]] == ["baseline", "regression"]
    payload = detail["patches"][0]["content"].encode()
    sha = hashlib.sha256(payload).hexdigest()
    expected = {
        "available": True,
        "reason": "ready",
        "sha256": sha,
        "source_sha256": hashlib.sha256((root / file).read_bytes()).hexdigest(),
        "bytes": len(payload),
        "baseline": before,
        "regression": after,
    }
    assert detail["handoff"] == expected
    args = ("patch", "--repair", repair_id)
    assert good(cli(container, *args, "--json")) == expected
    assert good(cli(container, *args, "--sha256", sha, "-o", str(out), "--json")) == expected
    assert out.stat().st_mode & 0o777 == 0o600
    assert out.read_bytes() == payload
    subprocess.run(["git", "apply", "--check", str(out)], cwd=root, check=True)
    for params in ({}, {"sha256": sha}):
        res = client.get(url + "/patch", params=params)
        assert res.status_code == 200
        assert res.headers["content-type"].split(";")[0] == "text/x-diff"
        assert res.headers["content-disposition"] == 'attachment; filename="codesentinel.patch"'
        assert res.headers["cache-control"] == "no-store"
        assert res.content == payload
    return expected


def refused(client, container, repair_id, out):
    url = f"/api/v1/repairs/{repair_id}"
    item = client.get(url).json()["handoff"]
    assert set(item) == HEADER
    assert item["available"] is False
    assert item["sha256"] is None
    assert item["bytes"] == 0
    assert client.get(url + "/patch").status_code == 409
    args = ("patch", "--repair", repair_id, "--json")
    assert good(cli(container, *args)) == item
    response = cli(container, *args, "-o", str(out))
    assert response.exit_code == 1
    assert json.loads(response.stdout)["error"]["code"] == "conflict"
    assert not out.exists()


def test_automatic_exact_bytes_and_output_contract(client, container, example_project, tmp_path):
    root = example_project("cart")
    files = stored(root)
    task_id = audit(container, root)
    history = good(cli(container, "repairs", "--task", task_id, "--json"))
    brief = client.get("/api/v1/repairs", params={"task_id": task_id, "page_size": 20, "brief": 1})
    assert brief.json() == history
    assert history["total"] == 1
    entry = history["items"][0]
    assert set(entry) == {
        "id",
        "task_id",
        "attempt_no",
        "status",
        "strategy",
        "finding_id",
        "finding",
        "started_at",
        "finished_at",
    }
    assert set(entry["finding"]) == {"id", "title", "rule_id"}
    assert entry["finding"]["rule_id"] == "CS-B001"
    repair_id = entry["id"]
    out = tmp_path / "cart.patch"
    info = check_one(client, container, root, repair_id, "cart.py", CART_BEFORE, CART_AFTER, out)
    url = f"/api/v1/repairs/{repair_id}/patch"
    args = ("patch", "--repair", repair_id)
    assert client.get(url, params={"sha256": "0" * 64}).status_code == 409
    for invalid in ("", "abc", info["sha256"].upper(), "g" * 64):
        assert client.get(url, params={"sha256": invalid}).status_code == 422
    for pin in ("BAD", "0" * 64):
        blocked = tmp_path / "blocked.patch"
        assert cli(container, *args, "--sha256", pin, "-o", str(blocked)).exit_code == 1
        assert not blocked.exists()
    out.write_bytes(b"keep")
    assert cli(container, *args, "-o", str(out)).exit_code == 1
    assert out.read_bytes() == b"keep"
    assert cli(container, *args, "-o", str(root / "never.patch")).exit_code == 1
    assert stored(root) == files
    # Read-only history: moving on locally cannot retarget an old patch to a new snapshot.
    (root / "cart.py").write_bytes(b"# independent edit\n")
    assert good(cli(container, *args, "--json")) == info
    assert (root / "cart.py").read_bytes() == b"# independent edit\n"


def test_demand_snapshot_with_dirty_git_and_mismatched_evidence(
    client, container, git_project, tmp_path
):
    root = git_project()
    files = stored(root)

    def status():
        return subprocess.check_output(["git", "status", "--porcelain"], cwd=root)

    dirty = status()
    assert b"app.py" in dirty
    task_id = audit(container, root, "audit")
    finding = next(
        f for f in container.audits.findings(task_id)["items"] if f["rule_id"] == "CS-B003"
    )
    result = client.post(f"/api/v1/findings/{finding['id']}/repair")
    assert result.status_code == 200
    assert result.json()["outcome"]["verified"] is True
    repair_id = container.repairs.list(task_id=task_id)["items"][0]["id"]
    check_one(client, container, root, repair_id, "app.py", GREET, GREET, tmp_path / "app.patch")
    out = tmp_path / "blocked.patch"
    with container.db.session() as s:
        patch = RepairRepository(s).patches_for_attempt(repair_id)[0]
        old = dict(patch.validation_json)
        patch.validation_json = {"applied": True}
    refused(client, container, repair_id, out)
    with container.db.session() as s:
        patch = RepairRepository(s).patches_for_attempt(repair_id)[0]
        patch.validation_json = old
        content = patch.content
        patch.content = content.replace("hi", "hey")
        assert patch.content != content
    refused(client, container, repair_id, out)
    with container.db.session() as s:
        RepairRepository(s).patches_for_attempt(repair_id)[0].content = content
        row = FindingRepository(s).get(finding["id"])
        snapshot = dict(row.validation_json)
        row.validation_json = {**snapshot, "source_sha256": "0" * 64}
    refused(client, container, repair_id, out)
    with container.db.session() as s:
        FindingRepository(s).get(finding["id"]).validation_json = snapshot
        runs = RepairRepository(s).tests_for_attempt(repair_id)
        next(t for t in runs if t.kind == "regression").passed += 1
    refused(client, container, repair_id, out)
    assert status() == dirty
    assert stored(root) == files


def test_staged_rollback_then_demand_handoff(client, container, git_project, tmp_path, monkeypatch):
    from codesentinel.testing.runner import TestResult

    root = git_project()
    original = stored(root)

    def unavailable(*, command, **_):
        return TestResult(status="error", exit_code=126, command=command)

    with monkeypatch.context() as patch:
        patch.setattr(container.test_runner, "run", unavailable)
        task_id = audit(container, root)
    history = container.repairs.list(task_id=task_id, brief=True)["items"]
    first = next(a for a in history if a["finding"]["rule_id"] == "CS-B003")
    assert (first["status"], first["attempt_no"]) == ("rolled_back", 1)
    finding_id = first["finding_id"]
    assert container.findings.get(finding_id)["status"] == "failed"
    # Same finding and budget, now with the real runner for this synthetic repository.
    response = client.post(f"/api/v1/findings/{finding_id}/repair")
    assert response.status_code == 200
    assert response.json()["outcome"]["verified"] is True
    history = response.json()["finding"]["history"]
    assert [(h["from"], h["to"]) for h in history[-4:]] == [
        ("failed", "confirmed"),
        ("confirmed", "fix_planned"),
        ("fix_planned", "fixed"),
        ("fixed", "verified"),
    ]
    attempts = container.repairs.list(finding_id=finding_id, brief=True)["items"]
    assert [(a["attempt_no"], a["status"]) for a in attempts] == [
        (2, "succeeded"),
        (1, "rolled_back"),
    ]
    refused(client, container, first["id"], tmp_path / "rollback.patch")
    check_one(
        client, container, root, attempts[0]["id"], "app.py", GREET, GREET, tmp_path / "retry.patch"
    )
    assert stored(root) == original


def test_without_tests_fixed_is_not_verified(client, container, example_project, tmp_path):
    task_id = audit(container, example_project("no-tests"))
    attempts = container.repairs.list(task_id=task_id)["items"]
    attempt = next(a for a in attempts if a["status"] == "succeeded" and a["patches"])
    assert container.findings.get(attempt["finding_id"])["status"] == "fixed"
    refused(client, container, attempt["id"], tmp_path / "no-tests.patch")
    params = {"task_id": task_id, "brief": 1, "page_size": 1}
    pages = [
        client.get("/api/v1/repairs", params={**params, "page": n + 1}).json()
        for n in range(len(attempts))
    ]
    actual = [page["items"][0]["id"] for page in pages]
    assert actual == [
        a["id"] for a in sorted(attempts, key=lambda a: (a["started_at"], a["id"]), reverse=True)
    ]
    params["task_id"] = "other"
    assert client.get("/api/v1/repairs", params=params).json()["total"] == 0


def test_missing_repair(client, container, tmp_path):
    assert client.get("/api/v1/repairs/missing/patch").status_code == 404
    target = tmp_path / "missing.patch"
    result = cli(container, "patch", "--repair", "missing", "--json", "--output", str(target))
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"]["code"] == "not_found"
    assert not target.exists()
