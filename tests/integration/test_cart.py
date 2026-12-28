"""Show an observed failure, not just a proposed correction."""

from __future__ import annotations


async def test_cart_repair_on_real_failure(container, example_project):
    root = example_project("cart")
    original = {f.name: f.read_bytes() for f in root.iterdir() if f.is_file()}
    key = container.audits.create(path=str(root), mode="audit_fix")["id"]
    task = await container.audits.run(key)
    assert task["status"] == "completed"
    assert task["created_at"].endswith("+00:00")
    items = container.audits.findings(key)["items"]
    finding = next(f for f in items if f["rule_id"] == "CS-B001")
    info = container.findings.get(finding["id"])
    attempt = info["repairs"][0]
    assert [(t["kind"], t["passed"], t["failed"], t["exit_code"]) for t in attempt["tests"]] == [
        ("baseline", 1, 1, 1),
        ("regression", 2, 0, 0),
    ]
    assert attempt["review"]["verdict"] == "approve"
    assert finding["status"] == "verified"
    assert attempt["patches"][0]["files"] == ["cart.py"]
    assert {f.name: f.read_bytes() for f in root.iterdir() if f.is_file()} == original
    assert not any((container.settings.resolved_data_dir() / "workspaces").iterdir())
