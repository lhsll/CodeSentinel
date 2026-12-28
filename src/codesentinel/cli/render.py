"""Terminal rendering helpers (rich tables, panels, JSON)."""

from __future__ import annotations

import json
from typing import Any

from rich.console import Console
from rich.table import Table

console = Console()
err_console = Console(stderr=True)

SEVERITY_STYLE = {"P0": "bold red", "P1": "red", "P2": "yellow", "P3": "cyan", "P4": "dim"}
STATUS_STYLE = {
    "succeeded": "green",
    "completed": "green",
    "verified": "green",
    "passed": "green",
    "confirmed": "green",
    "running": "yellow",
    "pending": "dim",
    "paused": "yellow",
    "skipped": "dim",
    "failed": "red",
    "error": "red",
    "timeout": "red",
    "rolled_back": "red",
    "rejected": "red",
    "unresolved": "red",
    "degraded": "yellow",
    "fixed": "cyan",
    "detected": "white",
    "suppressed": "dim",
    "planned": "dim",
}


def echo_json(data: Any) -> None:
    console.print_json(json.dumps(data, ensure_ascii=False, default=str))


def print_error(message: str) -> None:
    err_console.print(f"[bold red]error:[/bold red] {message}")


def kv_panel(title: str, rows: list[tuple[str, Any]]) -> None:
    table = Table(title=title, show_header=False, box=None, padding=(0, 2))
    table.add_column("key", style="bold")
    table.add_column("value")
    for key, value in rows:
        table.add_row(str(key), "" if value is None else str(value))
    console.print(table)


def findings_table(items: list[dict[str, Any]], title: str = "Findings") -> None:
    table = Table(title=title, show_lines=False)
    table.add_column("Severity", no_wrap=True)
    table.add_column("Rule", no_wrap=True)
    table.add_column("Status", no_wrap=True)
    table.add_column("Location", no_wrap=True, overflow="fold")
    table.add_column("Title", overflow="fold")
    for f in items:
        sev = f.get("severity", "P4")
        loc = f.get("location", {})
        table.add_row(
            f"[{SEVERITY_STYLE.get(sev, 'white')}]{sev}[/]",
            str(f.get("rule_id")),
            f"[{STATUS_STYLE.get(f.get('status', ''), 'white')}]{f.get('status')}[/]",
            f"{loc.get('path')}:{loc.get('line')}",
            str(f.get("title", ""))[:90],
        )
    console.print(table)


def stages_table(stages: list[dict[str, Any]]) -> None:
    table = Table(title="Workflow stages")
    table.add_column("Stage", no_wrap=True)
    table.add_column("Status", no_wrap=True)
    table.add_column("Duration", justify="right")
    table.add_column("Notes", overflow="fold")
    for st in stages:
        status = str(st.get("status", ""))
        table.add_row(
            str(st.get("key") or st.get("stage")),
            f"[{STATUS_STYLE.get(status, 'white')}]{status}[/]",
            f"{st.get('duration_ms') or 0} ms",
            (st.get("error") or "")[:100],
        )
    console.print(table)


def checks_table(checks: list[dict[str, Any]]) -> None:
    table = Table(title="Doctor")
    table.add_column("Check", no_wrap=True)
    table.add_column("Status", no_wrap=True)
    table.add_column("Detail", overflow="fold")
    for c in checks:
        status = str(c.get("status", ""))
        style = {"ok": "green", "warn": "yellow", "fail": "red"}.get(status, "white")
        table.add_row(str(c.get("name")), f"[{style}]{status}[/]", str(c.get("detail", "")))
    console.print(table)
