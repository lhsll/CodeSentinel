"""Ruff adapter: fast Python linting via ``ruff check --output-format json``."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from codesentinel.analyzers.base import AnalyzerAdapter, ScanContext
from codesentinel.core.enums import FindingCategory, Language, Severity, ValidationMethod
from codesentinel.core.models import CodeLocation, Evidence, FindingDraft

# Codes already covered (with better context) by built-in rules or pure style noise.
_SKIP_PREFIXES = ("E501", "W291", "W293", "W391", "I", "D", "ANN", "UP", "COM", "Q", "T20", "ERA")
_SKIP_EXACT = {"F401", "F811"}


def _ruff_binary() -> str | None:
    candidate = Path(sys.executable).parent / "ruff"
    if candidate.exists():
        return str(candidate)
    from shutil import which

    return which("ruff")


def _severity(code: str) -> Severity:
    if code.startswith("S"):
        return Severity.P2
    if code.startswith(("B", "A", "ASYNC", "SIM")):
        return Severity.P3
    if code.startswith(("F", "E", "W")):
        return Severity.P3
    return Severity.P4


def _category(code: str) -> FindingCategory:
    if code.startswith("S"):
        return FindingCategory.SECURITY
    if code.startswith("PERF"):
        return FindingCategory.PERFORMANCE
    if code.startswith(("B", "A", "F", "E", "W", "SIM", "ASYNC")):
        return FindingCategory.BUG
    return FindingCategory.QUALITY


class RuffAdapter(AnalyzerAdapter):
    name = "ruff"
    tool = "ruff"
    languages = frozenset({Language.PYTHON})
    requires_binary = None  # resolved dynamically (venv-aware)

    def is_available(self) -> bool:
        return _ruff_binary() is not None

    def unavailable_reason(self) -> str | None:
        if _ruff_binary() is None:
            return "ruff binary not found"
        return None

    def analyze(self, ctx: ScanContext) -> list[FindingDraft]:
        binary = _ruff_binary()
        if binary is None:
            return []
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(ctx.root), "LANG": "C.UTF-8"}
        proc = subprocess.run(
            [
                binary,
                "check",
                "--output-format",
                "json",
                "--isolated",
                "--select",
                "E4,E7,E9,F,B,PERF",
                "--no-cache",
                "--exit-zero",
                str(ctx.root),
            ],
            capture_output=True,
            text=True,
            timeout=180,
            cwd=str(ctx.root),
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError("ruff did not complete")
        items = json.loads(proc.stdout)
        if not isinstance(items, list):
            raise ValueError("invalid ruff diagnostics")
        findings: list[FindingDraft] = []
        root = str(ctx.root)
        for item in items:
            if not isinstance(item, dict) or not item.get("filename") or not item.get("location"):
                raise ValueError("missing ruff location")
            code = str(item.get("code") or "RUF")
            if code in _SKIP_EXACT or code.startswith(_SKIP_PREFIXES):
                continue
            filename = str(item.get("filename") or "")
            if filename.startswith(root):
                rel = filename[len(root) :].lstrip("/")
            else:
                rel = filename
            loc = item.get("location") or {}
            line = int(loc.get("row") or 1)
            col = int(loc.get("column") or 0)
            message = str(item.get("message") or "").strip()
            findings.append(
                FindingDraft(
                    rule_id=f"RUFF-{code}",
                    title=f"Ruff {code}: {message[:80]}",
                    category=_category(code),
                    severity=_severity(code),
                    confidence=0.85,
                    location=CodeLocation(path=rel, line=line, column=col),
                    message=message,
                    root_cause=f"Reported by ruff rule {code}.",
                    remediation=str(
                        item.get("url") or f"See https://docs.astral.sh/ruff/rules/ for {code}"
                    ),
                    snippet=(item.get("noqa") or None),
                    source="ruff",
                    validation_method=ValidationMethod.STATIC_TOOL,
                    evidence=[
                        Evidence(
                            kind="tool_output",
                            description=f"ruff {code}",
                            location=CodeLocation(path=rel, line=line, column=col),
                            data={"code": code, "url": item.get("url")},
                        )
                    ],
                    tags=["ruff", code],
                )
            )
        return findings
