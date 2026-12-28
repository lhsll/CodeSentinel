"""Regression tests for packaged Alembic migrations and legacy adoption."""

from __future__ import annotations

import ast
import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection, Engine

from codesentinel.core.errors import StorageError, StorageUnavailable
from codesentinel.migrations import (
    INITIAL_REVISION,
    MIGRATIONS_DIR,
    VERSION_TABLE,
    MigrationBaselineError,
    make_alembic_config,
    render_offline_sql,
    upgrade_to_head,
)
from codesentinel.migrations.initial_schema import INITIAL_SCHEMA
from codesentinel.migrations.schema import (
    describe_connection,
    describe_schema_differences,
    format_schema_differences,
)
from codesentinel.storage.db import Database, check_database

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_TABLES = set(INITIAL_SCHEMA)
SQLITE_HEADER = "sqlite:///"


def _db_url(path: Path) -> str:
    return f"{SQLITE_HEADER}{path}"


@contextmanager
def _sqlite_connection(db_path: Path) -> Iterator[sqlite3.Connection]:
    # sqlite3.Connection's context manager only commits/rolls back; it does
    # not close the connection (unlike io/file objects).  closing() guarantees
    # the underlying database handle is released deterministically.
    with closing(sqlite3.connect(db_path)) as con, con:
        yield con


def _tables(db_path: Path) -> set[str]:
    with _sqlite_connection(db_path) as con:
        rows = con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {str(row[0]) for row in rows}


def _version_rows(db_path: Path) -> list[str]:
    with _sqlite_connection(db_path) as con:
        rows = con.execute("SELECT version_num FROM alembic_version").fetchall()
    return [str(row[0]) for row in rows]


def _alembic_env(tmp_path: Path, *, database_url: str | None = None) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(tmp_path / "home"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if database_url is None:
        data_dir = tmp_path / "cli-data"
        data_dir.mkdir(parents=True, exist_ok=True)
        env["CODESENTINEL_DATA_DIR"] = str(data_dir)
    else:
        env["CODESENTINEL_DATABASE_URL"] = database_url
    return env


def _run_alembic(
    tmp_path: Path, *args: str, database_url: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", *args],
        cwd=ROOT,
        env=_alembic_env(tmp_path, database_url=database_url),
        capture_output=True,
        text=True,
        timeout=120,
    )


def _create_legacy_database(db_path: Path) -> None:
    engine = create_engine(_db_url(db_path))
    try:
        # Exactly what pre-Alembic CodeSentinel releases did.
        from codesentinel.storage.models import Base

        Base.metadata.create_all(engine)
    finally:
        engine.dispose()
    with _sqlite_connection(db_path) as con:
        con.execute(
            "INSERT INTO projects (id, name, root_path, profile_json, created_at, updated_at) "
            "VALUES ('legacy-project', 'legacy', '/virtual/legacy', '{}', "
            "'2020-01-01 00:00:00', '2020-01-01 00:00:00')"
        )
        con.commit()


def test_initial_migration_is_explicit_and_frozen() -> None:
    migration = MIGRATIONS_DIR / "versions" / "0001_initial_schema.py"
    text = migration.read_text(encoding="utf-8")
    assert INITIAL_REVISION in text
    tree = ast.parse(text)
    called_attributes = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert "create_table" in called_attributes
    assert "create_index" in called_attributes
    assert "create_all" not in called_attributes


def test_upgrade_to_head_creates_initial_schema_from_engine(tmp_path: Path) -> None:
    db_path = tmp_path / "fresh.db"
    engine = create_engine(_db_url(db_path))
    try:
        upgrade_to_head(engine)
        upgrade_to_head(engine)  # idempotent
        with engine.connect() as connection:
            actual = describe_connection(connection)
        assert describe_schema_differences(INITIAL_SCHEMA, actual) == []
    finally:
        engine.dispose()
    assert _version_rows(db_path) == [INITIAL_REVISION]
    assert _tables(db_path) >= EXPECTED_TABLES
    assert _tables(db_path) == EXPECTED_TABLES | {VERSION_TABLE}


def test_initial_revision_matches_frozen_snapshot(tmp_path: Path) -> None:
    db_path = tmp_path / "initial.db"
    engine = create_engine(_db_url(db_path))
    try:
        upgrade_to_head(engine, revision=INITIAL_REVISION)
        with engine.connect() as connection:
            actual = describe_connection(connection)
        assert describe_schema_differences(INITIAL_SCHEMA, actual) == []
    finally:
        engine.dispose()
    assert _version_rows(db_path) == [INITIAL_REVISION]


def test_database_create_all_uses_migrations_and_drop_all_resets(tmp_path: Path) -> None:
    db_path = tmp_path / "database.db"
    db = Database(_db_url(db_path))
    try:
        db.create_all()
        assert _version_rows(db_path) == [INITIAL_REVISION]
        assert db.ping() is True
        db.drop_all()
        assert _tables(db_path) == set()
        db.create_all()
        assert _version_rows(db_path) == [INITIAL_REVISION]
        assert _tables(db_path) >= EXPECTED_TABLES
    finally:
        db.dispose()


def test_legacy_exact_schema_is_stamped_without_touching_data(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    _create_legacy_database(db_path)
    assert VERSION_TABLE not in _tables(db_path)

    db = Database(_db_url(db_path))
    try:
        db.create_all()
        db.create_all()  # second run is a no-op
    finally:
        db.dispose()

    assert _version_rows(db_path) == [INITIAL_REVISION]
    assert _tables(db_path) == EXPECTED_TABLES | {VERSION_TABLE}
    with _sqlite_connection(db_path) as con:
        rows = con.execute("SELECT id, name, root_path FROM projects").fetchall()
    assert rows == [("legacy-project", "legacy", "/virtual/legacy")]


def test_unversioned_partial_schema_is_refused_without_changes(tmp_path: Path) -> None:
    db_path = tmp_path / "partial.db"
    engine = create_engine(_db_url(db_path))
    try:
        from codesentinel.storage.models import Base

        Base.metadata.tables["projects"].create(engine)
    finally:
        engine.dispose()
    with _sqlite_connection(db_path) as con:
        con.execute(
            "INSERT INTO projects (id, name, root_path, profile_json, created_at, updated_at) "
            "VALUES ('keep', 'keep', '/virtual/keep', '{}', "
            "'2020-01-01 00:00:00', '2020-01-01 00:00:00')"
        )
        con.commit()

    db = Database(_db_url(db_path))
    try:
        with pytest.raises(MigrationBaselineError) as excinfo:
            db.create_all()
    finally:
        db.dispose()

    assert excinfo.value.code == "migration_baseline_mismatch"
    assert "refusing to stamp or upgrade" in str(excinfo.value)
    assert _tables(db_path) == {"projects"}
    assert VERSION_TABLE not in _tables(db_path)
    with _sqlite_connection(db_path) as con:
        assert con.execute("SELECT id FROM projects").fetchall() == [("keep",)]


def test_unversioned_modified_schema_is_refused_without_changes(tmp_path: Path) -> None:
    db_path = tmp_path / "modified.db"
    _create_legacy_database(db_path)
    with _sqlite_connection(db_path) as con:
        con.execute("ALTER TABLE projects ADD COLUMN surprise TEXT")
        con.execute("UPDATE projects SET surprise = 'keepme'")
        con.commit()

    db = Database(_db_url(db_path))
    try:
        with pytest.raises(MigrationBaselineError, match="unexpected column 'surprise'"):
            db.create_all()
    finally:
        db.dispose()

    assert VERSION_TABLE not in _tables(db_path)
    assert _tables(db_path) == EXPECTED_TABLES
    with _sqlite_connection(db_path) as con:
        assert con.execute("SELECT id, surprise FROM projects").fetchall() == [
            ("legacy-project", "keepme")
        ]


@pytest.mark.parametrize("kind", ["engine", "connection"])
def test_programmatic_alembic_config_accepts_engine_and_connection(
    tmp_path: Path, kind: str
) -> None:
    db_path = tmp_path / f"programmatic-{kind}.db"
    engine = create_engine(_db_url(db_path))
    try:
        config = make_alembic_config()
        if kind == "engine":
            config.attributes["connection"] = engine
            command.upgrade(config, "head")
        else:
            with engine.begin() as connection:
                connection = connection
                assert isinstance(connection, Connection)
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
    finally:
        engine.dispose()
    assert _version_rows(db_path) == [INITIAL_REVISION]
    assert _tables(db_path) >= EXPECTED_TABLES


def test_cli_upgrade_head_uses_packaged_migrations(tmp_path: Path) -> None:
    proc = _run_alembic(tmp_path, "upgrade", "head")
    assert proc.returncode == 0, proc.stderr
    db_path = tmp_path / "cli-data" / "codesentinel.db"
    assert _version_rows(db_path) == [INITIAL_REVISION]
    assert _tables(db_path) >= EXPECTED_TABLES


def test_cli_adopts_exact_legacy_database_and_current_is_readonly(tmp_path: Path) -> None:
    exact_path = tmp_path / "exact.db"
    _create_legacy_database(exact_path)
    proc = _run_alembic(tmp_path, "upgrade", "head", database_url=_db_url(exact_path))
    assert proc.returncode == 0, proc.stderr
    assert _version_rows(exact_path) == [INITIAL_REVISION]
    with _sqlite_connection(exact_path) as con:
        assert con.execute("SELECT id FROM projects").fetchall() == [("legacy-project",)]

    unversioned_path = tmp_path / "unversioned-current.db"
    _create_legacy_database(unversioned_path)
    current = _run_alembic(tmp_path, "current", database_url=_db_url(unversioned_path))
    assert current.returncode == 0, current.stderr
    assert VERSION_TABLE not in _tables(unversioned_path)


def test_cli_refuses_mismatched_legacy_database(tmp_path: Path) -> None:
    db_path = tmp_path / "mismatch.db"
    engine = create_engine(_db_url(db_path))
    try:
        from codesentinel.storage.models import Base

        Base.metadata.tables["projects"].create(engine)
    finally:
        engine.dispose()
    proc = _run_alembic(tmp_path, "upgrade", "head", database_url=_db_url(db_path))
    assert proc.returncode != 0
    assert "refusing to stamp or upgrade" in (proc.stderr + proc.stdout)
    assert _tables(db_path) == {"projects"}


def test_offline_sql_supports_sqlite_and_postgresql(tmp_path: Path) -> None:
    sqlite_path = tmp_path / "offline.db"
    sqlite_sql = render_offline_sql(_db_url(sqlite_path))
    assert "CREATE TABLE alembic_version" in sqlite_sql
    assert "CREATE TABLE projects" in sqlite_sql
    assert "CREATE TABLE findings" in sqlite_sql
    assert not sqlite_path.exists()  # offline mode never connects

    pg_url = "postgresql+psycopg://alice:offline-secret@db.example:5432/codesentinel"
    postgres_sql = render_offline_sql(pg_url)
    assert "BEGIN;" in postgres_sql
    assert "CREATE TABLE alembic_version" in postgres_sql
    assert "CREATE TABLE projects" in postgres_sql
    assert "TIMESTAMP WITH TIME ZONE" in postgres_sql
    assert "BOOLEAN" in postgres_sql
    assert "JSON" in postgres_sql
    assert "offline-secret" not in postgres_sql


def test_database_errors_do_not_leak_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_url = "postgresql+psycopg://alice:s3cr3t-pass@db.example:5432/app"
    raw_message = (
        f"connection to {secret_url} failed: password=s3cr3t-pass "
        "postgresql://bob:other-secret@other.example/db"
    )

    def boom(*_args: object, **_kwargs: object) -> Engine:
        raise RuntimeError(raw_message)

    import codesentinel.storage.db as db_module

    with monkeypatch.context() as local_patch:
        local_patch.setattr(db_module, "create_engine", boom)
        with pytest.raises(StorageError) as excinfo:
            db_module.Database(secret_url)

    message = str(excinfo.value)
    assert "s3cr3t-pass" not in message
    assert "other-secret" not in message
    assert "alice" not in message
    assert "postgresql+psycopg://***@db.example:5432/app" in message

    db = Database(_db_url(tmp_path / "redact.db"))

    class FailingSession:
        def __enter__(self) -> None:
            raise RuntimeError(raw_message)

        def __exit__(self, *_exc: object) -> bool:
            return False

    try:
        monkeypatch.setattr(db, "session", lambda: FailingSession())
        with pytest.raises(StorageUnavailable) as unavailable:
            check_database(db)
    finally:
        db.dispose()
    unavailable_message = str(unavailable.value)
    assert "s3cr3t-pass" not in unavailable_message
    assert "other-secret" not in unavailable_message
    assert "postgresql://***@" in unavailable_message


def test_database_error_redaction_handles_sqlite_urls(tmp_path: Path) -> None:
    db = Database(_db_url(tmp_path / "plain.db"))
    try:
        assert check_database(db)["ok"] is True
    finally:
        db.dispose()


def test_postgresql_reflection_type_signatures_match_metadata() -> None:
    from sqlalchemy.dialects import postgresql

    from codesentinel.migrations.schema import _type_signature

    assert _type_signature(postgresql.VARCHAR(length=64)) == "string(64)"
    assert _type_signature(postgresql.INTEGER()) == "integer"
    assert _type_signature(postgresql.BOOLEAN()) == "boolean"
    assert _type_signature(postgresql.JSON()) == "json"
    assert _type_signature(postgresql.TIMESTAMP(timezone=True)) == "datetime"
    assert _type_signature(postgresql.DOUBLE_PRECISION()) == "float"
    assert _type_signature(postgresql.TEXT()) == "text"
    assert format_schema_differences([]) == "none"
