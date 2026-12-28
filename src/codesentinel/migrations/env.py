"""Alembic environment for the migrations packaged inside ``codesentinel``.

Works both from ``alembic -c alembic.ini upgrade head`` (CLI) and when an
existing SQLAlchemy ``Engine``/``Connection`` is supplied through
``config.attributes["connection"]`` (see
:func:`codesentinel.migrations.runner.make_alembic_config`).
"""

from __future__ import annotations

import logging
import os
import sys
from logging.config import fileConfig
from pathlib import Path
from typing import Any

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlalchemy.engine import Connection, Engine

_SOURCE_ROOT = Path(__file__).resolve().parents[2]
if str(_SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SOURCE_ROOT))

from codesentinel.core.errors import StorageError  # noqa: E402
from codesentinel.migrations.baseline import (  # noqa: E402
    BaselineOutcome,
    MigrationBaselineError,
    ensure_initial_schema_version,
)
from codesentinel.migrations.security import sanitize_database_error  # noqa: E402
from codesentinel.storage.models import Base  # noqa: E402

log = logging.getLogger("alembic.env")
config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    """Resolve the database URL without logging it."""
    explicit = config.attributes.get("url")
    if explicit:
        return str(explicit)
    env_url = os.environ.get("CODESENTINEL_DATABASE_URL")
    if env_url:
        return env_url
    try:
        from codesentinel.core.config import Settings

        return Settings.load().resolved_database_url()
    except Exception:
        fallback = config.get_main_option("sqlalchemy.url")
        if fallback:
            return fallback
        raise RuntimeError("no database URL configured for migrations") from None


def _should_stamp_legacy() -> bool:
    """Only auto-adopt a legacy schema for upgrades (not ``current``/``check``)."""
    if config.attributes.get("skip_legacy_baseline"):
        return False
    cmd_opts = getattr(config, "cmd_opts", None)
    command_spec = getattr(cmd_opts, "cmd", None) if cmd_opts is not None else None
    if isinstance(command_spec, tuple) and command_spec:
        return getattr(command_spec[0], "__name__", "") == "upgrade"
    # Programmatic command.upgrade(config, ...) has no cmd_opts; the caller is
    # expected to be running a migration (our runner always does).
    return True


def _run_with_connection(connection: Connection, *, manage_transaction: bool, url: str) -> None:
    try:
        if _should_stamp_legacy():
            outcome: BaselineOutcome = ensure_initial_schema_version(connection)
            if outcome.stamped:
                log.info(
                    "adopted legacy CodeSentinel schema as Alembic revision %s",
                    outcome.revision,
                )
        if manage_transaction and connection.in_transaction():
            # Finish the read/baseline transaction so Alembic can begin and
            # commit its own transaction around the migration.
            connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    except MigrationBaselineError:
        raise
    except Exception as exc:
        # Never surface credentials from driver/URL errors.
        raise StorageError(
            f"database migration failed: {sanitize_database_error(exc, url=url)}"
        ) from None


def run_migrations_offline() -> None:
    """Emit SQL for the migration (no live connection, no baseline detection)."""
    url = _database_url()
    configure_kwargs: dict[str, Any] = {
        "url": url,
        "target_metadata": target_metadata,
        "literal_binds": True,
        "dialect_opts": {"paramstyle": "named"},
        "render_as_batch": True,
        "compare_type": True,
    }
    output_buffer = config.attributes.get("output_buffer")
    if output_buffer is not None:
        configure_kwargs["output_buffer"] = output_buffer
    context.configure(**configure_kwargs)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    provided = config.attributes.get("connection")
    if provided is None:
        provided = config.attributes.get("engine")
    if provided is not None:
        if isinstance(provided, Engine):
            url = str(provided.url)
            with provided.connect() as connection:
                _run_with_connection(connection, manage_transaction=True, url=url)
            return
        if isinstance(provided, Connection):
            url = str(provided.engine.url)
            _run_with_connection(
                provided,
                manage_transaction=not provided.in_transaction(),
                url=url,
            )
            return
        raise TypeError("config.attributes['connection'] must be an Engine or Connection")

    url = _database_url()
    section: dict[str, Any] = dict(config.get_section(config.config_ini_section, {}) or {})
    section["sqlalchemy.url"] = url
    connectable: Engine = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    try:
        with connectable.connect() as connection:
            _run_with_connection(connection, manage_transaction=True, url=url)
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
