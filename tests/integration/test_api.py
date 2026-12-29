"""REST API integration tests (FastAPI TestClient against the real service layer)."""

from __future__ import annotations

import time


def wait_for_task(client, task_id: str, timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    detail: dict = {}
    while time.time() < deadline:
        detail = client.get(f"/api/v1/audits/{task_id}").json()
        if detail["status"] in ("completed", "failed", "paused"):
            return detail
        time.sleep(0.2)
    raise AssertionError(f"task did not finish in time: {detail}")


def test_system_endpoints(client):
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["version"] == "0.2.5"
    assert health.headers["X-Request-ID"]

    doctor = client.get("/api/v1/doctor").json()
    assert doctor["status"] in ("ok", "degraded")
    assert doctor["checks"]
    names = {c["name"] for c in doctor["checks"]}
    assert {"python", "database", "analyzers", "sandbox_network_isolation"} <= names

    config = client.get("/api/v1/config").json()
    assert config["repair"]["max_attempts_per_finding"] == 3
    updated = client.put("/api/v1/config", json={"key": "audit.max_ai_files", "value": 5})
    assert updated.status_code == 200
    assert updated.json()["audit"]["max_ai_files"] == 5
    bad = client.put("/api/v1/config", json={"key": "audit.bogus", "value": 1})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "config_error"

    providers = client.get("/api/v1/providers").json()
    assert "providers" in providers
    assert "router" in providers
    plugins = client.get("/api/v1/plugins").json()
    assert plugins == {"plugins": []}
    assert client.get("/api/v1/openapi.json").json()["info"]["title"] == "CodeSentinel API"
    assert client.get("/docs").status_code == 200


def test_project_endpoints(client, example_project):
    root = example_project("clean-python")
    created = client.post("/api/v1/projects", json={"path": str(root), "name": "Clean Demo"})
    assert created.status_code == 201
    project = created.json()
    assert project["name"] == "Clean Demo"
    assert project["primary_language"] == "python"
    assert project["has_tests"] is True
    assert project["audit_count"] == 0

    again = client.post("/api/v1/projects", json={"path": str(root)})
    assert again.json()["id"] == project["id"]  # idempotent registration

    listing = client.get("/api/v1/projects", params={"search": "clean"}).json()
    assert listing["total"] == 1
    assert listing["items"][0]["id"] == project["id"]
    assert client.get(f"/api/v1/projects/{project['id']}").json()["id"] == project["id"]

    missing = client.get("/api/v1/projects/prj_0000000000_deadbeef")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"
    invalid = client.post("/api/v1/projects", json={"path": ""})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"
    not_dir = client.post("/api/v1/projects", json={"path": "/definitely/not/here"})
    assert not_dir.status_code == 422


def test_full_audit_lifecycle_over_rest(client, example_project):
    root = example_project("buggy-python")
    created = client.post(
        "/api/v1/audits", json={"path": str(root), "mode": "audit", "start": True}
    )
    assert created.status_code == 202
    task_id = created.json()["id"]
    detail = wait_for_task(client, task_id)
    assert detail["status"] == "completed"
    assert detail["finding_counts"]["total"] > 5
    assert detail["workflow"]["status"] == "completed"
    assert any(
        s["key"] == "final_reporting" and s["status"] == "succeeded"
        for s in detail["workflow"]["stages"]
    )

    findings = client.get(f"/api/v1/audits/{task_id}/findings", params={"severity": "P2"}).json()
    assert findings["total"] >= 3
    assert all(f["severity"] == "P2" for f in findings["items"])
    first = findings["items"][0]
    assert first["location"]["path"]
    assert first["message"]
    assert first["snippet"] is not None

    detail_finding = client.get(f"/api/v1/findings/{first['id']}").json()
    assert detail_finding["history"]
    assert detail_finding["history"][0]["to"] == "detected"
    assert detail_finding["validation"]["level"] in (
        "static_verified",
        "pattern_verified",
        "model_checked",
    )

    filtered = client.get("/api/v1/findings", params={"task_id": task_id, "category": "bug"}).json()
    assert filtered["total"] >= 1
    assert all(f["category"] == "bug" for f in filtered["items"])
    searched = client.get("/api/v1/findings", params={"task_id": task_id, "search": "None"}).json()
    assert any(f["rule_id"] == "CS-B003" for f in searched["items"])

    agents = client.get(f"/api/v1/audits/{task_id}/agents").json()["items"]
    assert {a["agent_name"] for a in agents} >= {"orchestrator", "architecture"}
    assert all(a["status"] in ("succeeded", "degraded") for a in agents)

    report = client.get(f"/api/v1/audits/{task_id}/report").json()
    assert report["task_id"] == task_id
    assert report["summary"]["total_findings"] == detail["finding_counts"]["total"]
    assert "# CodeSentinel Audit Report" in report["markdown"]
    export = client.get(f"/api/v1/reports/{report['id']}/export", params={"format": "markdown"})
    assert export.status_code == 200
    assert "attachment" in export.headers["content-disposition"]
    export_json = client.get(
        f"/api/v1/reports/{report['id']}/export", params={"format": "json"}
    ).json()
    assert export_json["task_id"] == task_id
    assert client.get(f"/api/v1/reports/{report['id']}").json()["id"] == report["id"]
    assert client.get("/api/v1/reports").json()["total"] == 1
    assert client.get(f"/api/v1/reports/by-task/{task_id}").json()["id"] == report["id"]

    events = client.get(f"/api/v1/audits/{task_id}/events").json()["items"]
    assert len(events) > 10
    types = {e["type"] for e in events}
    assert {"stage.started", "stage.finished", "finding.created", "report.generated"} <= types
    last_id = events[-1]["id"]
    assert (
        client.get("/api/v1/events", params={"task_id": task_id, "after_id": last_id}).json()[
            "items"
        ]
        == []
    )

    # A completed task cannot be resumed or re-run.
    assert client.post(f"/api/v1/audits/{task_id}/resume").status_code == 409
    audits = client.get("/api/v1/audits").json()
    assert audits["total"] == 1
    assert audits["items"][0]["workflow_status"] == "completed"


def test_finding_status_repair_and_repair_endpoints(client, git_project):
    root = git_project()
    created = client.post(
        "/api/v1/audits", json={"path": str(root), "mode": "audit", "start": True}
    )
    task_id = created.json()["id"]
    wait_for_task(client, task_id)
    findings = client.get(f"/api/v1/audits/{task_id}/findings").json()["items"]
    b003 = next(f for f in findings if f["rule_id"] == "CS-B003")

    # Invalid transition is rejected with a domain error.
    bad = client.patch(
        f"/api/v1/findings/{b003['id']}/status", json={"status": "verified", "reason": "skip"}
    )
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "validation_error"

    repaired = client.post(f"/api/v1/findings/{b003['id']}/repair")
    assert repaired.status_code == 200, repaired.text
    body = repaired.json()
    assert body["outcome"]["status"] == "succeeded"
    assert body["outcome"]["verified"] is True
    assert body["finding"]["status"] == "verified"

    repairs = client.get("/api/v1/repairs", params={"finding_id": b003["id"]}).json()
    assert repairs["total"] == 1
    attempt = repairs["items"][0]
    assert attempt["status"] == "succeeded"
    assert attempt["patches"]
    assert attempt["tests"]
    detail = client.get(f"/api/v1/repairs/{attempt['id']}").json()
    assert detail["finding"]["rule_id"] == "CS-B003"
    assert detail["review"]["verdict"] == "approve"
    assert client.get("/api/v1/repairs/rpr_missing_00000000").status_code == 404

    # Another finding can be suppressed, then repair is refused for the suppressed status.
    other = next(f for f in findings if f["id"] != b003["id"] and f["status"] == "confirmed")
    suppressed = client.post(
        f"/api/v1/findings/{other['id']}/suppress", json={"reason": "not applicable"}
    )
    assert suppressed.status_code == 200
    assert suppressed.json()["status"] == "suppressed"
    refused = client.post(f"/api/v1/findings/{other['id']}/repair")
    assert refused.status_code == 422


def test_websocket_streams_live_task_events(client, example_project):
    root = example_project("no-tests")
    created = client.post(
        "/api/v1/audits", json={"path": str(root), "mode": "audit", "start": True}
    )
    task_id = created.json()["id"]
    seen: list[str] = []
    with client.websocket_connect(f"/api/v1/ws/tasks/{task_id}") as ws:
        first = ws.receive_json()
        assert first["kind"] in ("event", "ready")
        for _ in range(500):
            msg = ws.receive_json()
            if msg.get("kind") == "ready":
                continue
            assert msg["kind"] == "event"
            seen.append(msg["type"])
            if msg["type"] == "task.status" and msg["payload"].get("status") == "completed":
                break
    assert "stage.started" in seen
    assert "finding.created" in seen
    assert "report.generated" in seen

    with client.websocket_connect("/api/v1/ws/tasks/tsk_missing_00000000") as ws:
        err = ws.receive_json()
        assert err["kind"] == "error"
        assert err["code"] == "not_found"


def test_unknown_routes_and_method_errors_use_unified_envelope(client):
    missing = client.get("/api/v1/audits/tsk_missing_00000000")
    assert missing.status_code == 404
    assert set(missing.json()["error"]) == {"code", "message", "details"}
    bad_method = client.delete("/api/v1/health")
    assert bad_method.status_code == 405
    assert bad_method.json()["error"]["code"] == "http_405"


def test_audit_validation_errors(client, example_project):
    root = example_project("no-tests")
    resp = client.post("/api/v1/audits", json={"path": str(root), "mode": "invalid-mode"})
    assert resp.status_code == 422
    resp2 = client.post("/api/v1/audits", json={})
    assert resp2.status_code == 422
    resp3 = client.post("/api/v1/audits", json={"project_id": "prj_missing_00000000"})
    assert resp3.status_code == 404
