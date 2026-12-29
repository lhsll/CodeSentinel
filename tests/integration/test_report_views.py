"""Two completed audits; no tests or model calls against any user project."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from codesentinel.cli.main import app
from codesentinel.storage.repositories import ReportRepository, TaskRepository


@pytest.fixture
def pair(tmp_path, container):
    root = tmp_path / "private-project"
    root.mkdir()

    def snapshot(text):
        import asyncio

        (root / "private_module.py").write_text(text)
        task = container.audits.create(path=str(root))
        assert asyncio.run(container.audits.run(task["id"]))["status"] == "completed"
        return container.reports.get_by_task(task["id"])

    old = snapshot("def cost(x, rows=[]):\n    return rows + [x]\n")
    new = snapshot("def cost(x, rows=None):\n    return x / 0\n")
    return old, new


def cli(container, *args):
    root = container.settings.resolved_data_dir()
    return CliRunner().invoke(app, ["--data-dir", str(root), *args])


def test_snapshot_api_matches_cli(container, client, pair):
    old, new = pair
    base = old["id"]
    url = f"/api/v1/reports/{new['id']}/compare"
    history = client.get("/api/v1/reports").json()["items"]
    assert len(history) == 2
    assert {h["project_id"] for h in history} == {new["project"]["id"]}
    assert all(h["task_status"] == "completed" and "content" not in h for h in history)
    assert client.get(f"/api/v1/reports/{base}").json()["project_id"] == history[0]["project_id"]
    args = ["compare", "--task", new["task_id"], "--baseline", old["task_id"]]
    result = cli(container, *args, "--json")
    response = client.get(url, params={"baseline": base})
    assert response.status_code == 200
    delta = response.json()
    assert result.exit_code == 0
    assert json.loads(result.stdout) == delta
    assert delta["baseline_id"] == base
    assert delta["report_id"] == new["id"]
    assert delta["counts"]["added"] >= 1
    assert sum(delta["added_by_severity"].values()) == delta["counts"]["added"]
    assert any(
        i["kind"] == "removed" and i["before"]["rule_id"] == "CS-B001" for i in delta["items"]
    )
    assert "return x / 0" not in response.text
    assert "private-project" not in response.text
    assert "not proof" in " ".join(delta["warnings"]).lower()
    page = client.get(url, params={"baseline": base, "kind": "removed", "page_size": 1}).json()
    assert page["total"] == delta["counts"]["removed"]
    assert page["pages"] == page["total"]
    assert len(page["items"]) == 1
    assert page["counts"] == delta["counts"]
    gate = cli(
        container, "--json", *args, "--kind", "removed", "--page-size", "1", "--fail-on-new", "P4"
    )
    assert gate.exit_code == 3
    assert json.loads(gate.stdout) == page
    assert cli(container, *args, "--kind", "added").exit_code == 0
    for change in ({"kind": "fixed"}, {"page": 0}, {"page_size": 101}, {"baseline": ""}):
        bad = client.get(url, params={"baseline": base, **change})
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "validation_error"
    assert client.get(url, params={"baseline": "missing"}).status_code == 404
    assert client.get(url, params={"baseline": new["id"]}).status_code == 409
    assert cli(container, *args, "--fail-on-new", "P5").exit_code != 0
    assert cli(container, *args, "--baseline", new["task_id"]).exit_code == 1
    assert container.reports.get(base) == old
    assert container.reports.get(new["id"]) == new


def test_counts_are_not_the_private_summary(container, client, pair, tmp_path):
    old, new = pair
    args = ["report", "--task", new["task_id"]]
    url = f"/api/v1/reports/{new['id']}/export"
    out = tmp_path / "counts.json"
    raw = client.get(url, params={"format": "summary"})
    assert raw.status_code == 200
    assert raw.headers["content-disposition"] == 'attachment; filename="codesentinel-summary.json"'
    for opts in ([], ["--json"], ["-o", str(out), "--json"]):
        p = cli(container, *args, "-f", "summary", *opts)
        assert p.exit_code == 0
        assert json.loads(p.stdout) == raw.json()
    assert out.read_bytes() == raw.content
    assert all(
        s not in raw.text for s in (new["id"], new["task_id"], "private", "notes", old["id"])
    )
    assert cli(container, *args, "-f", "summary", "-o", str(out)).exit_code == 1
    typo = cli(container, *args, "--json", "-f", "summarry")
    assert typo.exit_code != 0
    assert "private_module" not in typo.stdout
    with_typo = cli(container, *args, "-f", "summarry", "--json", "-o", str(out))
    assert with_typo.exit_code != 0
    assert out.read_bytes() == raw.content
    assert not client.get(url, params={"format": "summarry"}).is_success
    assert client.get(url, params={"format": "json"}).json() == new["content"]


def test_no_implicit_report_generation(container, client, pair):
    old, new = pair
    pending = container.audits.create(project_id=new["project"]["id"])
    command = ["compare", "--task", new["task_id"], "--baseline", pending["id"], "--json"]
    assert cli(container, *command).exit_code == 1
    assert cli(container, "report", "--task", pending["id"], "-f", "summary").exit_code == 1
    assert container.reports.list()["total"] == 2
    with container.db.session() as s:
        TaskRepository(s).get(old["task_id"]).status = "paused"
    compare = f"/api/v1/reports/{new['id']}/compare"
    assert client.get(compare, params={"baseline": old["id"]}).status_code == 409
    with container.db.session() as s:
        TaskRepository(s).get(old["task_id"]).status = "completed"
        row = ReportRepository(s).get(old["id"])
        row.content_json = {**row.content_json, "findings": []}
    err = client.get(compare, params={"baseline": old["id"]})
    assert err.status_code == 409
    assert "private_module" not in err.text
    assert client.get(f"/api/v1/reports/{old['id']}/export?format=summary").status_code == 409


def test_reject_unrelated_projects(container, client, pair, example_project):
    import asyncio

    other = container.audits.create(path=str(example_project("clean-python")))
    asyncio.run(container.audits.run(other["id"]))
    rid = container.reports.get_by_task(other["id"])["id"]
    res = client.get(f"/api/v1/reports/{rid}/compare", params={"baseline": pair[0]["id"]})
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "conflict"
    assert "same project" in res.json()["error"]["message"]
