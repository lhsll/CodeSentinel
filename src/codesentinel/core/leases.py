"""Local kernel locks are released on process death, unlike a persisted running flag."""

from __future__ import annotations

import fcntl
import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from codesentinel.core.errors import ConflictError


@contextmanager
def exclusive(data: Path, key: str) -> Iterator[None]:
    locks = data / "locks"
    locks.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (locks / hashlib.sha256(key.encode()).hexdigest()).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ConflictError("Another process holds the task lease") from exc
        yield
