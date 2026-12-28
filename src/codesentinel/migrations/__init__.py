"""Alembic migrations packaged with CodeSentinel (installable inside the wheel)."""

from __future__ import annotations

from codesentinel.migrations.baseline import (
    INITIAL_REVISION,
    VERSION_TABLE,
    BaselineOutcome,
    MigrationBaselineError,
    ensure_initial_schema_version,
)
from codesentinel.migrations.runner import (
    MIGRATIONS_DIR,
    make_alembic_config,
    render_offline_sql,
    upgrade_to_head,
)
from codesentinel.migrations.security import mask_database_url, sanitize_database_error

__all__ = [
    "INITIAL_REVISION",
    "MIGRATIONS_DIR",
    "VERSION_TABLE",
    "BaselineOutcome",
    "MigrationBaselineError",
    "ensure_initial_schema_version",
    "make_alembic_config",
    "mask_database_url",
    "render_offline_sql",
    "sanitize_database_error",
    "upgrade_to_head",
]
