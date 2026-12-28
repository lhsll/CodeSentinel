"""Programmatic entry points for the package-embedded Alembic migrations."""

from __future__ import annotations

from io import StringIO
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import Connection, Engine

MIGRATIONS_DIR = Path(__file__).resolve().parent


def make_alembic_config(
    *,
    connection: Engine | Connection | None = None,
    url: str | None = None,
) -> Config:
    """Build an Alembic config pointing at the migrations shipped in the wheel.

    ``connection`` may be a SQLAlchemy :class:`~sqlalchemy.engine.Engine` or an
    open :class:`~sqlalchemy.engine.Connection`.  When a connection is supplied
    the configured database URL is ignored (and never needs to be embedded in
    an ini file).
    """
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.attributes["configure_logger"] = False
    if url is not None:
        config.set_main_option("sqlalchemy.url", url)
        config.attributes["url"] = url
    if connection is not None:
        config.attributes["connection"] = connection
    return config


def upgrade_to_head(
    connection: Engine | Connection,
    *,
    revision: str = "head",
) -> None:
    """Run ``alembic upgrade <revision>`` using an existing SQLAlchemy engine/connection.

    Passing an :class:`Engine` lets this function open and commit its own
    connection.  Passing an open :class:`Connection` leaves transaction
    ownership with the caller (use it inside ``engine.begin()``/``connect()``).
    """
    if not isinstance(connection, (Engine, Connection)):
        raise TypeError("upgrade_to_head expects a SQLAlchemy Engine or Connection")
    config: Config = make_alembic_config(connection=connection)
    command.upgrade(config, revision)


def render_offline_sql(url: str, *, revision: str = "head") -> str:
    """Return the ``--sql`` migration script for ``url`` without connecting."""
    config: Config = make_alembic_config(url=url)
    buffer = StringIO()
    config.attributes["output_buffer"] = buffer
    command.upgrade(config, revision, sql=True)
    return buffer.getvalue()


__all__ = [
    "MIGRATIONS_DIR",
    "make_alembic_config",
    "render_offline_sql",
    "upgrade_to_head",
]
