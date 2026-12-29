"""CI only: exercise a fresh, disposable Postgres service, never a configured user DB."""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

from sqlalchemy import create_engine, inspect

from codesentinel.core.config import Settings
from codesentinel.migrations import VERSION_TABLE
from codesentinel.services import build_container
from codesentinel.storage.models import Base

# libpq reads the short-lived CI service password from PGPASSWORD, not the URL.
URL = "postgresql+psycopg://ci@127.0.0.1:5432/cs_disposable"


def check() -> None:
    if os.getenv("GITHUB_ACTIONS") != "true" or not os.getenv("PGPASSWORD"):
        raise SystemExit("This check requires the disposable GitHub Actions database.")
    if any(k.startswith("CODESENTINEL_") for k in os.environ):
        raise SystemExit("Unexpected application overrides")
    engine = create_engine(URL)
    try:
        if inspect(engine).get_table_names():
            raise SystemExit("CI database must be empty")
    finally:
        engine.dispose()
    with tempfile.TemporaryDirectory(prefix="cs-pg-ci-") as folder:
        root = Path(folder)
        src = root / "src"
        src.mkdir()
        (src / "sample.py").write_text("def record(x, entries=[]):\n    return entries + [x]\n")
        settings = Settings(data_dir=root / "state", database_url=URL)
        app = build_container(settings, load_plugins=False)
        try:
            tables = set(inspect(app.db.engine).get_table_names())
            assert tables == {*Base.metadata.tables, VERSION_TABLE}
            key = app.audits.create(path=str(src))["id"]
            task = asyncio.run(app.audits.run(key))
            assert task["status"] == "completed"
        finally:
            app.close()
        reopened = build_container(settings, load_plugins=False)
        try:
            assert reopened.audits.get(key)["status"] == "completed"
            assert reopened.reports.get_by_task(key)["content"]["task"]["id"] == key
            findings = reopened.findings.list(task_id=key)["items"]
            assert any(f["rule_id"] == "CS-B001" for f in findings)
            (src / "sample.py").write_text("def record(x):\n    return [x]\n")
            second = reopened.audits.create(path=str(src))["id"]
            assert asyncio.run(reopened.audits.run(second))["status"] == "completed"
            delta = reopened.reports.compare(second, key, by_task=True)
            assert any(
                item["kind"] == "removed" and item["before"]["rule_id"] == "CS-B001"
                for item in delta["items"]
            )
            assert "sample.py" not in reopened.reports.summary_export(second, by_task=True)
            print("Postgres: fresh migration, audit, reopen, findings, comparison and counts OK")
        finally:
            reopened.close()


if __name__ == "__main__":
    check()
