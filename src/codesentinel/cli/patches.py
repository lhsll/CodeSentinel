"""CLI views of repair history and verified patch handoff."""

from __future__ import annotations

import json
from pathlib import Path

import typer

from codesentinel.cli.context import CliContext
from codesentinel.core.errors import CodeSentinelError


def _error(exc: CodeSentinelError, machine: bool) -> typer.Exit:
    if machine:
        typer.echo(json.dumps({"error": exc.to_dict()}))
    else:
        typer.echo(f"error: {exc.message}", err=True)
    return typer.Exit(code=1)


def repairs_command(
    ctx: typer.Context,
    task_id: str = typer.Option(..., "--task", help="Audit task ID"),
    page: int = typer.Option(1, min=1),
    page_size: int = typer.Option(20, min=1, max=200),
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
) -> None:
    """List attempts for one task, newest first, without diffs or test logs."""
    c: CliContext = ctx.obj
    machine = json_output or c.json_output
    try:
        result = c.container().repairs.list(
            task_id=task_id, page=page, page_size=page_size, brief=True
        )
    except CodeSentinelError as exc:
        raise _error(exc, machine) from exc
    if machine:
        typer.echo(json.dumps(result))
        return
    typer.echo(f"{result['total']} repair attempt(s) · page {page}")
    for item in result["items"]:
        rule = (item.get("finding") or {}).get("rule_id", "—")
        typer.echo(f"{item['id']}  {item['status']}  #{item['attempt_no']}  {rule!a}")
    if page < result["pages"]:
        typer.echo(f"Next: --page {page + 1} --page-size {page_size}")
    if result["items"]:
        typer.echo("Inspect: codesentinel patch --repair REPAIR_ID")


def patch_command(
    ctx: typer.Context,
    repair: str = typer.Option(..., "--repair", help="Repair attempt ID, not finding or task ID"),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="New private file outside the project"
    ),
    sha256: str | None = typer.Option(None, "--sha256", help="Require this exact patch digest"),
    json_output: bool = typer.Option(
        False, "--json", help="Machine-readable metadata, never the diff"
    ),
) -> None:
    """Inspect stored verification. Write a verified diff only when --output is given."""
    c: CliContext = ctx.obj
    machine = json_output or c.json_output
    try:
        item = c.container().repairs.handoff(repair)
        if output is not None:
            item.save(output, sha256)
        elif sha256 is not None:
            item.require(sha256)
    except CodeSentinelError as exc:
        raise _error(exc, machine) from exc
    info = item.metadata()
    if machine:
        typer.echo(json.dumps(info))
        return
    if not info["available"]:
        typer.echo(f"Unavailable: {item.reason}")
        return
    typer.echo(f"Verified patch · {info['bytes']} bytes (private snapshot, not merged)")
    typer.echo(f"Source SHA-256: {item.source_sha256}\nPatch SHA-256:  {item.sha256}")
    for key in ("baseline", "regression"):
        typer.echo(f"{key}: " + ", ".join(f"{n} {k}" for k, n in info[key].items()))
    typer.echo("Compare the source digest and review the diff before applying it.")
    typer.echo("New patch file written." if output is not None else "To save: --output NEW_FILE")
