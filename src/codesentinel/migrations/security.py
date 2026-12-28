"""Helpers that keep database credentials out of error messages and logs."""

from __future__ import annotations

import re

from sqlalchemy.engine import make_url

# Any ``scheme://userinfo@host`` sequence: keep scheme, hide the whole userinfo block.
_USERINFO_RE = re.compile(r"(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*://)(?P<userinfo>[^/\s]*@)")
_QUERY_SECRET_RE = re.compile(
    r"(?i)(?P<prefix>[?&](?:password|passwd|pwd|secret|token|api[_-]?key)=)[^&#\s'\"]+"
)
_KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)\b(?P<key>password|passwd|pwd|secret|token)\s*(?P<sep>[:=])\s*(?P<value>[^\s,;'\"]+)"
)
_MASK = "***"


def mask_database_url(url: str) -> str:
    """Return a display-safe version of a database URL (no username/password)."""
    masked = _USERINFO_RE.sub(r"\g<scheme>***@", url)
    return _QUERY_SECRET_RE.sub(r"\g<prefix>***", masked)


def sanitize_database_error(error: BaseException | str, *, url: str | None = None) -> str:
    """Render an exception/message with credentials removed.

    Handles arbitrary database URL schemes (not only HTTP), literal password
    occurrences from the configured URL, and common ``password=...`` forms.
    """
    text = str(error) or type(error).__name__
    secret_values: list[str] = []
    if url:
        masked_url = mask_database_url(url)
        if url != masked_url:
            text = text.replace(url, masked_url)
        try:
            parsed = make_url(url)
        except Exception:
            parsed = None
        if parsed is not None:
            for candidate in (parsed.password, parsed.username):
                # Never replace one/two-character values: doing so would
                # shred the whole message and add no real protection.
                if candidate and len(str(candidate)) >= 3:
                    secret_values.append(str(candidate))
    # Generic URL credentials, e.g. ``postgresql+psycopg://user:pw@host/db``.
    text = _USERINFO_RE.sub(r"\g<scheme>***@", text)
    text = _QUERY_SECRET_RE.sub(r"\g<prefix>***", text)
    text = _KEY_VALUE_SECRET_RE.sub(r"\g<key>\g<sep>***", text)
    # Longest first so a password containing another secret is fully removed.
    for secret in sorted(set(secret_values), key=len, reverse=True):
        if secret:
            text = text.replace(secret, _MASK)
    return text


__all__ = ["mask_database_url", "sanitize_database_error"]
