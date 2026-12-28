"""Secret redaction helpers — used by logging, reports, events and error messages."""

from __future__ import annotations

import re
import threading

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{12,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (
        re.compile(
            r"(?i)\b(authorization|proxy-authorization)\s*[:=]\s*(bearer\s+)?[A-Za-z0-9._\-]{8,}"
        ),
        r"\1: [REDACTED]",
    ),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{12,}"), r"\1 [REDACTED]"),
    (
        re.compile(
            r"(?i)(api[_-]?key|secret|password|passwd|token|credential)\s*([:=])\s*['\"]?[^\s'\",}]{6,}['\"]?"
        ),
        r"\1\2 [REDACTED]",
    ),
    (re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@"), r"\1[REDACTED]@"),
]


class SecretRegistry:
    """Thread-safe registry of literal secret values that must never be printed."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._values: set[str] = set()

    def register(self, value: str | None) -> None:
        if not value:
            return
        value = value.strip()
        # Never register tiny values: redacting "a" would destroy all output.
        if len(value) < 6:
            return
        with self._lock:
            self._values.add(value)

    def clear(self) -> None:
        with self._lock:
            self._values.clear()

    def values(self) -> list[str]:
        with self._lock:
            return sorted(self._values, key=len, reverse=True)

    def redact(self, text: str) -> str:
        if not text:
            return text
        for value in self.values():
            if value in text:
                text = text.replace(value, "[REDACTED]")
        for pattern, repl in _PATTERNS:
            text = pattern.sub(repl, text)
        return text


_REGISTRY = SecretRegistry()


def secret_registry() -> SecretRegistry:
    return _REGISTRY


def register_secret(value: str | None) -> None:
    _REGISTRY.register(value)


def redact(text: str) -> str:
    """Redact registered secrets and well-known credential patterns from ``text``."""
    return _REGISTRY.redact(text)


def redact_obj(obj: object) -> object:
    """Recursively redact strings inside dict/list/tuple structures."""
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_obj(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(redact_obj(v) for v in obj)
    return obj
