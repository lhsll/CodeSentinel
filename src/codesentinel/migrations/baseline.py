"""Legacy (pre-Alembic) database detection and safe baseline stamping."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from codesentinel.core.errors import StorageError
from codesentinel.migrations.initial_schema import INITIAL_SCHEMA
from codesentinel.migrations.schema import (
    describe_connection,
    describe_schema_differences,
    format_schema_differences,
)

# Revision id of the frozen initial migration.  Kept identical to the original
# development migration so databases that were already stamped by it remain
# valid after the migration moves into the installed package.
INITIAL_REVISION = "192a71fa511a"
VERSION_TABLE = "alembic_version"


class MigrationBaselineError(StorageError):
    """Raised when an unversioned database cannot be safely adopted."""

    code = "migration_baseline_mismatch"


@dataclass(frozen=True)
class BaselineOutcome:
    stamped: bool
    revision: str | None = None


def _version_table() -> sa.Table:
    """Return a Table matching Alembic's default ``alembic_version`` table."""
    return sa.Table(
        VERSION_TABLE,
        sa.MetaData(),
        sa.Column("version_num", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("version_num", name="alembic_version_pkc"),
    )


def _current_version_rows(connection: Connection, tables: set[str]) -> list[str]:
    if VERSION_TABLE not in tables:
        return []
    version_table = _version_table()
    raw_rows = cast(
        "list[object]",
        connection.execute(sa.select(version_table.c.version_num)).scalars().all(),
    )
    return [str(row) for row in raw_rows]


def ensure_initial_schema_version(connection: Connection) -> BaselineOutcome:
    """Safely baseline-stamp an unversioned database when it matches exactly.

    Behaviour:

    * Already versioned (``alembic_version`` has at least one row): do nothing;
      Alembic handles the rest.
    * Empty database (no CodeSentinel tables): do nothing; a normal upgrade
      creates the schema.
    * Unversioned database containing CodeSentinel tables whose structure is
      *exactly* the frozen initial schema: create/populate ``alembic_version``
      with :data:`INITIAL_REVISION` without touching any application data.
    * Anything else (missing/extra tables, columns, indexes, constraints):
      raise :class:`MigrationBaselineError` before any write, so data and
      schema stay untouched and the mismatch is explicit.
    """
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names())
    if _current_version_rows(connection, tables):
        return BaselineOutcome(stamped=False)

    actual = describe_connection(connection)
    expected_table_names = set(INITIAL_SCHEMA)
    present_table_names = set(actual)
    if not (present_table_names & expected_table_names):
        # Fresh database (possibly with unrelated application tables).
        return BaselineOutcome(stamped=False)

    differences = describe_schema_differences(INITIAL_SCHEMA, actual)
    if differences:
        summary = format_schema_differences(differences)
        raise MigrationBaselineError(
            "unversioned database does not exactly match the frozen initial "
            f"CodeSentinel schema (revision {INITIAL_REVISION}); refusing to stamp or "
            "upgrade it so existing data is not modified. No schema changes were made. "
            f"Differences: {summary}"
        )

    version_table = _version_table()
    version_table.create(connection, checkfirst=True)
    connection.execute(sa.insert(version_table).values(version_num=INITIAL_REVISION))
    return BaselineOutcome(stamped=True, revision=INITIAL_REVISION)


__all__ = [
    "INITIAL_REVISION",
    "VERSION_TABLE",
    "BaselineOutcome",
    "MigrationBaselineError",
    "ensure_initial_schema_version",
]
