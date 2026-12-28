"""Database engine/session management."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from codesentinel.core.errors import StorageError, StorageUnavailable
from codesentinel.core.logging import get_logger
from codesentinel.migrations import (
    VERSION_TABLE,
    mask_database_url,
    sanitize_database_error,
    upgrade_to_head,
)
from codesentinel.storage.models import Base

log = get_logger(__name__)


def _configure_sqlite(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA synchronous=NORMAL")
    finally:
        cursor.close()


class Database:
    def __init__(self, url: str, *, echo: bool = False) -> None:
        self.url = url
        kwargs: dict[str, Any] = {"echo": echo, "future": True, "pool_pre_ping": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 15}
        try:
            self.engine: Engine = create_engine(url, **kwargs)
        except Exception as exc:
            raise StorageError(
                f"cannot create database engine: {sanitize_database_error(exc, url=url)}"
            ) from None
        if url.startswith("sqlite"):
            event.listen(self.engine, "connect", _configure_sqlite)
        self._sessionmaker = sessionmaker(bind=self.engine, expire_on_commit=False, future=True)

    def create_all(self) -> None:
        """Bring the schema to the latest Alembic revision.

        Replaces the old ``Base.metadata.create_all()`` implementation while
        keeping the method name/signature.  Fresh databases are created by the
        frozen migration; unversioned legacy databases whose schema matches the
        frozen initial revision are safely stamped; incompatible databases are
        refused (see :mod:`codesentinel.migrations.baseline`).
        """
        try:
            upgrade_to_head(self.engine)
        except StorageError:
            raise
        except Exception as exc:
            raise StorageError(
                f"database migration failed: {sanitize_database_error(exc, url=self.url)}"
            ) from None

    def drop_all(self) -> None:
        Base.metadata.drop_all(self.engine)
        # Also clear Alembic's bookkeeping so a later create_all() rebuilds
        # the schema instead of believing it is already at head.
        with self.engine.begin() as connection:
            connection.execute(text(f'DROP TABLE IF EXISTS "{VERSION_TABLE}"'))

    @contextmanager
    def session(self) -> Iterator[Session]:
        session = self._sessionmaker()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def ping(self) -> bool:
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception as exc:
            log.warning("database ping failed: %s", sanitize_database_error(exc, url=self.url))
            return False

    def dispose(self) -> None:
        self.engine.dispose()


def check_database(db: Database) -> dict[str, Any]:
    try:
        with db.session() as s:
            s.execute(text("SELECT 1"))
        return {"ok": True, "url": mask_database_url(db.url)}
    except Exception as exc:
        raise StorageUnavailable(
            f"database unavailable: {sanitize_database_error(exc, url=db.url)}"
        ) from None
