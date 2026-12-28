"""End-to-end tests with a real model-provider HTTP endpoint (fake LLM server)."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from codesentinel.core.config import Settings
from codesentinel.repair.patch import make_unified_diff
from codesentinel.services import build_container


def ai_settings(tmp_path: Path, fake_llm, **extra) -> Settings:
    overrides = {
        "data_dir": str(tmp_path / "data"),
        "models": {
            "providers": [
                {
                    "id": "fake",
                    "type": "openai",
                    "base_url": fake_llm.base_url,
                    "api_key": "test-key-value",
                    "model": "fake-model",
                    "max_retries": 0,
                    "timeout_s": 10,
                }
            ],
            "routing": {"default": ["fake"]},
        },
    }
    overrides.update(extra)
    settings = Settings.load(overrides=overrides)
    settings.ensure_dirs()
    return settings


@pytest.fixture
def ai_container(tmp_path, fake_llm):
    c = build_container(ai_settings(tmp_path, fake_llm), load_plugins=False)
    try:
        yield c
    finally:
        c.close()


def subtle_project(tmp_path: Path) -> Path:
    root = tmp_path / "subtle"
    root.mkdir()
    (root / "pricing.py").write_text(
        "def apply_discount(price, percent):\n"
        "    if percent > 100:\n"
        "        return price\n"
        "    return price - price * percent / 100\n"
        "\n"
        "\n"
        "def shipping_cost(weight):\n"
        "    return weight * 2.5 + 10\n",
        encoding="utf-8",
    )
    (root / "test_pricing.py").write_text(
        "from pricing import apply_discount, shipping_cost\n\n\n"
        "def test_discount():\n    assert apply_discount(100, 10) == 90\n\n\n"
        "def test_shipping():\n    assert shipping_cost(2) == 15\n",
        encoding="utf-8",
    )
    return root


async def test_ai_audit_accepts_grounded_findings_and_rejects_hallucinations(
    tmp_path, fake_llm, ai_container
):
    root = subtle_project(tmp_path)
    fake_llm.set_findings(
        [
            {
                "title": "Negative discount increases price",
                "file_path": "pricing.py",
                "line": 2,
                "severity": "P2",
                "confidence": 0.7,
                "message": "percent < 0 passes the guard and increases the price.",
                "root_cause": "Only the upper bound is validated.",
                "trigger_condition": "percent is negative",
                "impact": "Customers are overcharged.",
                "remediation": "Validate 0 <= percent <= 100.",
                "snippet": "if percent > 100:",
                "cwe": "CWE-20",
            },
            {
                "title": "Ghost bug",
                "file_path": "pricing.py",
                "line": 500,
                "message": "does not exist",
            },
        ]
    )
    project = ai_container.projects.register(root)
    task = ai_container.audits.create(project_id=project["id"], mode="audit", start=False)
    detail = await ai_container.audits.run(task["id"])
    assert detail["status"] == "completed"
    stages = {s["key"]: s for s in detail["workflow"]["stages"]}
    assert stages["ai_audit"]["status"] == "succeeded"
    ai_summary = stages["ai_audit"]["summary"]
    assert ai_summary["target_files"] == ["pricing.py"]
    assert ai_summary["degraded"] is False
    by_agent = {a["agent"]: a for a in ai_summary["agents"]}
    assert set(by_agent) == {"bug_hunter", "compatibility", "performance", "quality"}
    assert by_agent["bug_hunter"]["accepted"] == 1
    assert by_agent["bug_hunter"]["rejected"] == 1
    assert by_agent["bug_hunter"]["tokens_in"] == 12
    assert detail["workflow"]["degraded"] is False

    findings = ai_container.findings.list(task_id=task["id"], page_size=100)["items"]
    ai_findings = [f for f in findings if f["model_proposed"]]
    assert len(ai_findings) == 1  # identical claims across roles merge, with source attribution
    first = ai_findings[0]
    assert first["rule_id"].startswith("AI-")
    assert first["verified"] is False
    assert first["status"] == "detected"
    assert first["validation_method"] == "model_review"
    assert first["confidence"] <= 0.75
    assert first["cwe"] == "CWE-20"
    assert first["location"] == {"path": "pricing.py", "line": 2, "column": None, "end_line": None}
    assert ai_container.findings.get(first["id"])["validation"]["level"] == "model_checked"

    agents = ai_container.audits.agents(task["id"])
    ai_agents = [
        a
        for a in agents
        if a["agent_name"] in ("bug_hunter", "compatibility", "performance", "quality")
    ]
    assert len(ai_agents) == 4
    assert all(a["provider_id"] == "fake" and a["model_name"] == "fake-model" for a in ai_agents)
    assert all(a["tokens_in"] == 12 and a["tokens_out"] == 8 for a in ai_agents)

    report = ai_container.reports.get_by_task(task["id"])
    assert report["summary"]["model_proposed"] == 1
    assert "Model-proposed findings" in report["markdown"]


async def test_model_repair_pipeline_end_to_end(tmp_path, fake_llm, ai_container):
    root = tmp_path / "model-fix"
    root.mkdir()
    original = "def load(p):\n    fh = open(p)\n    return fh.read()\n"
    fixed = "def load(p):\n    with open(p, encoding='utf-8') as fh:\n        return fh.read()\n"
    (root / "loader.py").write_text(original, encoding="utf-8")
    (root / "test_loader.py").write_text(
        "from loader import load\n\n\ndef test_load(tmp_path):\n    p = tmp_path / 'f.txt'\n    p.write_text('data')\n    assert load(str(p)) == 'data'\n",
        encoding="utf-8",
    )
    diff = make_unified_diff("loader.py", original, fixed)

    def responder(body, path):
        prompt = body["messages"][-1]["content"]
        if "Fix the following finding" in prompt:
            return json.dumps(
                {
                    "analysis": "use a context manager",
                    "unified_diff": diff,
                    "summary": "with open",
                    "confidence": 0.85,
                }
            )
        if "Review this patch" in prompt:
            return json.dumps(
                {"verdict": "approve", "reasons": [], "risk_notes": ["uses context manager"]}
            )
        return json.dumps({"summary": "no additional issues", "findings": []})

    fake_llm.content_fn = responder
    project = ai_container.projects.register(root)
    task = ai_container.audits.create(project_id=project["id"], mode="audit_fix", start=False)
    detail = await ai_container.audits.run(task["id"])
    assert detail["status"] == "completed", detail.get("error")
    findings = ai_container.findings.list(task_id=task["id"], page_size=100)["items"]
    b005 = next(f for f in findings if f["rule_id"] == "CS-B005")
    assert b005["status"] == "verified", b005
    repairs = ai_container.repairs.list(finding_id=b005["id"])["items"]
    assert len(repairs) == 1
    assert repairs[0]["status"] == "succeeded"
    assert repairs[0]["patches"][0]["generator"] == "model"
    assert repairs[0]["review"]["verdict"] == "approve"
    assert repairs[0]["review"]["model_used"] is True
    assert [t["kind"] for t in repairs[0]["tests"]] == ["baseline", "regression"]
    assert repairs[0]["tests"][1]["passed"] == 1
    # Original workspace is untouched; the worktree is gone.
    assert (root / "loader.py").read_text() == original
    assert list((ai_container.settings.resolved_data_dir() / "workspaces").iterdir()) == []
    report = ai_container.reports.get_by_task(task["id"])
    assert report["summary"]["verified_fixed"] >= 1
    assert "context manager" in report["markdown"] or "with open" in report["markdown"]


async def test_ai_audit_degrades_gracefully_when_model_returns_garbage(
    tmp_path, fake_llm, ai_container
):
    root = subtle_project(tmp_path)
    fake_llm.content = "I cannot comply with JSON today."
    project = ai_container.projects.register(root)
    task = ai_container.audits.create(project_id=project["id"], mode="audit", start=False)
    detail = await ai_container.audits.run(task["id"])
    assert detail["status"] == "completed"
    stages = {s["key"]: s for s in detail["workflow"]["stages"]}
    assert stages["ai_audit"]["status"] == "succeeded"
    assert stages["ai_audit"]["summary"]["degraded"] is True
    assert detail["workflow"]["degraded"] is True
    assert any("unavailable" in n for n in detail["summary"]["notes"])
    assert ai_container.reports.get_by_task(task["id"])["summary"]["degraded"] is True


async def test_ai_provider_outage_does_not_break_audit(tmp_path, fake_llm, ai_container):
    root = subtle_project(tmp_path)
    fake_llm.status_override = [503] * 50
    project = ai_container.projects.register(root)
    task = ai_container.audits.create(project_id=project["id"], mode="audit", start=False)
    detail = await ai_container.audits.run(task["id"])
    assert detail["status"] == "completed"
    assert detail["workflow"]["degraded"] is True
    stages = {s["key"]: s for s in detail["workflow"]["stages"]}
    assert stages["ai_audit"]["summary"]["degraded"] is True
    assert stages["final_reporting"]["status"] == "succeeded"


def test_provider_health_and_doctor_with_fake_provider(tmp_path, fake_llm, ai_container):
    import asyncio

    health = asyncio.run(ai_container.router.health())
    assert len(health) == 1
    assert health[0].provider_id == "fake"
    assert health[0].reachable is True
    report = asyncio.run(ai_container.system.doctor(check_providers=True))
    checks = {c["name"]: c for c in report["checks"]}
    assert checks["model_providers"]["status"] == "ok"
    assert "fake" in checks["model_providers"]["detail"]
    assert checks["provider:fake"]["status"] == "ok"
    assert ai_container.config.providers()["providers"][0]["api_key_set"] is True


def test_api_runs_ai_audit_in_background(tmp_path, fake_llm):
    from fastapi.testclient import TestClient

    from codesentinel.api.app import create_app

    fake_llm.set_findings([])
    container = build_container(ai_settings(tmp_path, fake_llm), load_plugins=False)
    try:
        app = create_app(container=container)
        with TestClient(app) as client:
            root = subtle_project(tmp_path)
            created = client.post(
                "/api/v1/audits", json={"path": str(root), "mode": "audit", "start": True}
            ).json()
            deadline = time.time() + 60
            detail: dict = {}
            while time.time() < deadline:
                detail = client.get(f"/api/v1/audits/{created['id']}").json()
                if detail["status"] in ("completed", "failed"):
                    break
                time.sleep(0.2)
            assert detail["status"] == "completed"
            agents = client.get(f"/api/v1/audits/{created['id']}/agents").json()["items"]
            assert any(
                a["agent_name"] == "bug_hunter" and a["provider_id"] == "fake" for a in agents
            )
            assert all(a["status"] != "failed" for a in agents)
    finally:
        container.close()


async def test_workflow_runs_multiple_repair_rounds_with_feedback(tmp_path, fake_llm):
    root = tmp_path / "rounds"
    root.mkdir()
    original = "def load(p):\n    fh = open(p)\n    return fh.read()\n"
    fixed = "def load(p):\n    with open(p, encoding='utf-8') as fh:\n        return fh.read()\n"
    (root / "loader.py").write_text(original, encoding="utf-8")
    (root / "test_loader.py").write_text(
        "from loader import load\n\n\ndef test_load(tmp_path):\n    p = tmp_path / 'f.txt'\n    p.write_text('data')\n    assert load(str(p)) == 'data'\n",
        encoding="utf-8",
    )
    good_diff = make_unified_diff("loader.py", original, fixed)
    bad_fixed = "def load(p):\n    with open(p) as h:\n        return h.read()  # encoding intentionally unspecified\n"
    calls = {"n": 0}

    def responder(body, path):
        prompt = body["messages"][-1]["content"]
        if "Fix the following finding" in prompt:
            calls["n"] += 1
            if calls["n"] == 1:
                return json.dumps(
                    {
                        "analysis": "bad",
                        "unified_diff": make_unified_diff("loader.py", original, bad_fixed),
                        "summary": "bad",
                        "confidence": 0.4,
                    }
                )
            return json.dumps(
                {
                    "analysis": "good",
                    "unified_diff": good_diff,
                    "summary": "good",
                    "confidence": 0.9,
                }
            )
        if "Review this patch" in prompt:
            if calls["n"] == 1:
                return json.dumps(
                    {
                        "verdict": "reject",
                        "reasons": ["explicit encoding required"],
                        "risk_notes": [],
                    }
                )
            return json.dumps({"verdict": "approve", "reasons": [], "risk_notes": []})
        return json.dumps({"summary": "none", "findings": []})

    fake_llm.content_fn = responder
    settings = ai_settings(tmp_path, fake_llm, repair={"max_attempts_per_finding": 2})
    container = build_container(settings, load_plugins=False)
    try:
        project = container.projects.register(root)
        task = container.audits.create(project_id=project["id"], mode="audit_fix", start=False)
        detail = await container.audits.run(task["id"])
        assert detail["status"] == "completed", detail.get("error")
        stages = {s["key"]: s for s in detail["workflow"]["stages"]}
        assert "independent_review#r1" in stages
        assert "independent_review#r2" in stages
        assert stages["independent_review#r1"]["summary"]["rejected"] >= 1
        assert stages["independent_review#r1"]["summary"]["needs_next_round"] is True
        assert stages["independent_review#r2"]["summary"]["approved"] >= 1
        findings = container.findings.list(task_id=task["id"], page_size=100)["items"]
        b005 = next(f for f in findings if f["rule_id"] == "CS-B005")
        assert b005["status"] == "verified"
        repairs = container.repairs.list(finding_id=b005["id"])["items"]
        assert [r["attempt_no"] for r in repairs] == [1, 2]
        assert [r["status"] for r in repairs] == ["rejected", "succeeded"]
        prompts = [
            r["body"]["messages"][-1]["content"] for r in fake_llm.requests_to("/chat/completions")
        ]
        assert any("Previous failed attempts" in p for p in prompts)
        assert "fh = open(p)" in (root / "loader.py").read_text()
    finally:
        container.close()
