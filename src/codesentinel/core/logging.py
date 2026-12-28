"""Structured logging with secret redaction."""

from __future__ import annotations

import json
import logging
import sys
from typing import Any, TextIO

from codesentinel.core.redaction import redact

_CONFIGURED = False


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        for key in ("task_id", "stage", "agent", "event"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = val
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(
    level: str = "INFO", *, json_output: bool = False, stream: TextIO | None = None
) -> None:
    global _CONFIGURED
    root = logging.getLogger("codesentinel")
    root.setLevel(level.upper())
    root.handlers.clear()
    handler = logging.StreamHandler(stream or sys.stderr)
    if json_output:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            RedactingFormatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
        )
    root.addHandler(handler)
    root.propagate = False
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    if name.startswith("codesentinel"):
        return logging.getLogger(name)
    return logging.getLogger(f"codesentinel.{name}")


def is_configured() -> bool:
    return _CONFIGURED
