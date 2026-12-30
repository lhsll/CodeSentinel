"""Record the applied diff's identity, never a regenerated or display-only diff."""

from __future__ import annotations

import hashlib
from typing import Any

RUN_FIELDS = ("kind", "command", "status", "exit_code", "passed", "failed", "errors", "skipped")


def run_counts(result: dict[str, Any]) -> dict[str, Any]:
    """Persist the comparison inputs without copying the test log."""
    return {key: result.get(key) for key in RUN_FIELDS}


def patch_receipt(attempt_id: str, source: dict[str, Any], diff: str) -> dict[str, Any]:
    """An integrity check for a trusted local database, not a digital signature."""
    return {
        "version": 1,
        "repair_id": attempt_id,
        "source_sha256": source.get("source_sha256"),
        "sha256": hashlib.sha256(diff.encode("utf-8")).hexdigest(),
    }
