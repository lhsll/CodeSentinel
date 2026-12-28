"""Unique, sortable identifiers for domain entities."""

from __future__ import annotations

import secrets
import time

_PREFIXES = {
    "project": "prj",
    "task": "tsk",
    "workflow": "wfl",
    "agent": "agt",
    "finding": "fnd",
    "repair": "rpr",
    "patch": "pat",
    "test": "tst",
    "report": "rpt",
    "event": "evt",
    "provider": "prv",
    "config": "cfg",
    "checkpoint": "ckp",
}


def new_id(kind: str) -> str:
    """Return an ID like ``fnd_1735390000_a1b2c3d4`` (time-ordered + random)."""
    prefix = _PREFIXES.get(kind, kind[:3] or "id")
    stamp = int(time.time())
    return f"{prefix}_{stamp}_{secrets.token_hex(4)}"


def is_valid_id(value: str, kind: str | None = None) -> bool:
    if not isinstance(value, str) or "_" not in value:
        return False
    parts = value.split("_")
    if len(parts) != 3 or not parts[1].isdigit() or len(parts[2]) != 8:
        return False
    if kind is not None:
        return parts[0] == _PREFIXES.get(kind, kind[:3])
    return True
