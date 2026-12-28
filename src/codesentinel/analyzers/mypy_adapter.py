"""Mypy adapter: optional static type checking via ``mypy --output json``."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from codesentinel.analyzers.base import AnalyzerAdapter, ScanContext
from codesentinel.core.enums import FindingCategory, Language, Severity, ValidationMethod
from codesentinel.core.models import CodeLocation, Evidence, FindingDraft


def _mypy_binary() -> str | None:
    candidate = Path(sys.executable).parent / "mypy"
    if candidate.exists():
        return str(candidate)
    from shutil import which

    return which("mypy")


class MypyAdapter(AnalyzerAdapter):
    name = "mypy"
    tool = "mypy"
    languages = frozenset({Language.PYTHON})
    requires_binary = None
    timeout_s = 180

    def is_available(self) -> bool:
        return _mypy_binary() is not None

    def unavailable_reason(self) -> str | None:
        if _mypy_binary() is None:
            return "mypy binary not found"
        return None

    def analyze(self, ctx: ScanContext) -> list[FindingDraft]:
        binary = _mypy_binary()
        if binary is None:
            return []
        py_files = [sf.rel_path for sf in ctx.inventory.files if sf.language is Language.PYTHON]
        if not py_files:
            return []
        with tempfile.TemporaryDirectory(prefix="cs-mypy-") as cache:
            env = {
                "PATH": os.environ.get("PATH", ""),
                "HOME": str(ctx.root),
                "LANG": "C.UTF-8",
                "MYPY_CACHE_DIR": cache,
            }
            try:
                proc = subprocess.run(
                    [
                        binary,
                        "--config-file=",
                        "--output",
                        "json",
                        "--no-error-summary",
                        "--ignore-missing-imports",
                        "--follow-imports=skip",
                        "--cache-dir",
                        cache,
                        "--no-color-output",
                        *["./" + path for path in py_files[:2000]],
                    ],
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_s,
                    cwd=str(ctx.root),
                    env=env,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise TimeoutError("mypy timeout") from exc
        if proc.returncode not in (0, 1) or (proc.returncode == 1 and not proc.stdout.strip()):
            raise RuntimeError("mypy did not return diagnostics")
        findings: list[FindingDraft] = []
        for raw in proc.stdout.splitlines():
            raw = raw.strip()
            if not raw:
                continue
            item = json.loads(raw)
            if not isinstance(item, dict) or not item.get("file") or "message" not in item:
                raise ValueError("malformed mypy diagnostic")
            file = Path(item["file"])
            rel = (file.relative_to(ctx.root) if file.is_absolute() else file).as_posix()
            code = str(item.get("code") or "misc")
            findings.append(
                FindingDraft(
                    rule_id=f"MYPY-{code}",
                    title=f"Type error [{code}]: {str(item.get('message'))[:80]}",
                    category=FindingCategory.TYPE,
                    severity=Severity.P3,
                    confidence=0.8,
                    location=CodeLocation(
                        path=rel,
                        line=int(item.get("line") or 1),
                        column=int(item.get("column") or 0),
                    ),
                    message=str(item.get("message") or ""),
                    root_cause="Static type checker reported an incompatible type.",
                    remediation="Fix the type annotation or the value passed; run mypy locally to verify.",
                    source="mypy",
                    validation_method=ValidationMethod.STATIC_TOOL,
                    evidence=[
                        Evidence(
                            kind="tool_output", description=f"mypy {code}", data={"code": code}
                        )
                    ],
                    tags=["mypy", code],
                )
            )
        return findings
