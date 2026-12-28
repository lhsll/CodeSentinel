"""Local single-operator authority, not a multi-tenant authentication mechanism."""

from __future__ import annotations

import re
from pathlib import Path

from starlette.requests import HTTPConnection

from codesentinel.core.errors import ValidationError


def allowed(conn: HTTPConnection) -> bool:
    host = conn.headers.get("host", "").lower()
    if not re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\]|testserver)(?::[0-9]{1,5})?", host):
        return False
    origin = conn.headers.get("origin")
    if origin and origin.lower() not in {f"http://{host}", f"https://{host}"}:
        return False
    return conn.headers.get("sec-fetch-site") not in {"cross-site", "same-site"}


def project_path(value: str, base: Path) -> str:
    path = Path(value).expanduser()
    resolved = (base / path).resolve()
    if not resolved.is_relative_to(base):
        raise ValidationError("outside the configured project root")
    return str(resolved)
