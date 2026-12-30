"""CodeSentinel command line interface (thin layer over the application services)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import typer

from codesentinel import __version__
from codesentinel.cli import render
from codesentinel.cli.context import CliContext
from codesentinel.cli.patches import patch_command, repairs_command
from codesentinel.core.enums import Severity
from codesentinel.core.errors import CodeSentinelError
from codesentinel.core.logging import configure_logging

app = typer.Typer(
    name="codesentinel",
    help="CodeSentinel — Autonomous AI Code Auditor & Repair Engine",
    no_args_is_help=False,
    add_completion=False,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)

app.command("repairs")(repairs_command)
app.command("patch")(patch_command)

CONFIG_TEMPLATE = """# CodeSentinel configuration
# Values here override built-in defaults; environment variables (CODESENTINEL_*) override this file.
data_dir: ~/.local/share/codesentinel
api_host: 127.0.0.1
api_port: 8765
log_level: INFO

models:
  # API keys are read from environment variables (${VAR}); never commit real keys.
  providers: []
  #  - id: openai
  #    type: openai            # openai | deepseek | anthropic | ollama | openai_compatible
  #    base_url: https://api.openai.com/v1
  #    api_key: ${OPENAI_API_KEY}
  #    model: gpt-4o-mini
  #    temperature: 0.1
  #    timeout_s: 60
  #    max_retries: 2
  #    max_tokens: 2048
  routing: {}
  #  default: [openai]
  #  bug_hunter: [openai]
  #  compatibility: [deepseek]

audit:
  max_files: 5000
  max_file_bytes: 1000000
  max_ai_files: 12
  severity_threshold: P4

repair:
  enabled: true
  max_attempts_per_finding: 3
  max_findings_per_run: 5
  min_severity: P3
  run_tests: true
  require_review: true
  allow_ai_patches: true
  max_patch_lines: 200

sandbox:
  cpu_seconds: 180
  memory_mb: 1024
  file_size_mb: 128
  timeout_s: 300
  allow_network: false

workflow:
  stage_timeout_s: 600
  max_stage_retries: 1
"""


def _cli(ctx: typer.Context) -> CliContext:
    obj = ctx.obj
    if not isinstance(obj, CliContext):
        raise typer.Exit(code=2)
    return obj


def _apply_json(ctx: typer.Context, flag: bool) -> None:
    """Allow ``--json`` both as a global option and after a subcommand."""
    if flag:
        _cli(ctx).json_output = True


def _fail(exc: CodeSentinelError) -> typer.Exit:
    render.print_error(exc.message)
    if exc.details:
        render.err_console.print(
            f"[dim]{json.dumps(exc.details, ensure_ascii=False, default=str)[:500]}[/dim]"
        )
    return typer.Exit(code=1)


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
    config: str | None = typer.Option(None, "--config", "-c", help="Path to codesentinel.yaml"),
    data_dir: str | None = typer.Option(None, "--data-dir", help="Override data directory"),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Verbose (debug) logging to stderr"
    ),
    version: bool = typer.Option(False, "--version", help="Show version and exit", is_eager=True),
) -> None:
    """CodeSentinel — Autonomous AI Code Auditor & Repair Engine."""
    if version:
        typer.echo(f"codesentinel {__version__}")
        raise typer.Exit()
    ctx.obj = CliContext(
        config_path=config, data_dir=data_dir, json_output=json_output, verbose=verbose
    )
    import logging

    logger = logging.getLogger("codesentinel")
    old_handlers, old_level, propagate = list(logger.handlers), logger.level, logger.propagate

    def restore() -> None:
        logger.handlers = old_handlers
        logger.setLevel(old_level)
        logger.propagate = propagate

    ctx.call_on_close(restore)
    ctx.call_on_close(ctx.obj.close)
    configure_logging("DEBUG" if verbose else "INFO", json_output=False)
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())
        raise typer.Exit()


# ---- init ---------------------------------------------------------------
@app.command("init")
def init_command(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
    path: str = typer.Argument(".", help="Project directory"),
    force: bool = typer.Option(False, "--force", help="Overwrite an existing codesentinel.yaml"),
) -> None:
    """Initialize CodeSentinel for a project (config template + project registration)."""
    _apply_json(ctx, json_output)
    c = _cli(ctx)
    root = Path(path).expanduser().resolve()
    if not root.is_dir():
        render.print_error(f"not a directory: {root}")
        raise typer.Exit(code=1)
    cfg_path = root / "codesentinel.yaml"
    created = False
    if cfg_path.is_symlink():
        render.print_error("refusing to write a symbolic link")
        raise typer.Exit(code=1)
    if force or not cfg_path.exists():
        cfg_path.write_text(CONFIG_TEMPLATE, encoding="utf-8")
        created = True
    try:
        project = c.container().projects.register(root)
    except CodeSentinelError as exc:
        raise _fail(exc) from exc
    if c.json_output:
        render.echo_json(
            {"config_file": str(cfg_path), "config_created": created, "project": project}
        )
        return
    render.kv_panel(
        "CodeSentinel initialized",
        [
            ("project id", project["id"]),
            ("name", project["name"]),
            ("language", project["primary_language"]),
            ("source files", project["source_files"]),
            ("config", f"{cfg_path} ({'created' if created else 'kept existing'})"),
            ("data dir", c.settings().resolved_data_dir()),
        ],
    )


# ---- scan ---------------------------------------------------------------
@app.command("scan")
def scan_command(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
    path: str = typer.Argument(".", help="Project directory"),
    no_architecture: bool = typer.Option(
        False, "--no-architecture", help="Skip dependency graph analysis"
    ),
) -> None:
    """Detect languages, frameworks, manifests, tests and architecture (read-only)."""
    _apply_json(ctx, json_output)
    c = _cli(ctx)
    try:
        data = c.container().projects.scan(path, include_architecture=not no_architecture)
    except CodeSentinelError as exc:
        raise _fail(exc) from exc
    if c.json_output:
        render.echo_json(data)
        return
    langs = ", ".join(
        f"{item['language']}({item['files']} files, {item['lines']} lines)"
        for item in data["languages"][:6]
    )
    render.kv_panel(
        f"Scan: {data['name']}",
        [
            ("root", data["root"]),
            ("primary language", data["primary_language"]),
            ("languages", langs),
            ("ecosystems", ", ".join(data["ecosystems"]) or "-"),
            ("manifests", ", ".join(data["manifests"]) or "-"),
            ("test frameworks", ", ".join(data["test_frameworks"]) or "-"),
            ("test command", " ".join(data["test_command"]) if data["test_command"] else "-"),
            ("has tests", data["has_tests"]),
            ("entry points", ", ".join(data["entry_points"][:5]) or "-"),
            ("source files", f"{data['source_files']} ({data['total_lines']} lines)"),
            ("git", f"branch={data['git'].get('branch')} dirty={data['git'].get('dirty')}"),
        ],
    )
    arch = data.get("architecture")
    if arch:
        render.kv_panel(
            "Architecture",
            [
                ("modules", arch["modules"]),
                ("call sites (syntax only)", len(arch["call_index"]["sites"])),
                ("dependency edges", arch["edges"]),
                ("import cycles", len(arch["cycles"])),
                ("layers", ", ".join(f"{k}:{v}" for k, v in arch["layers"].items())),
                ("top external packages", ", ".join(list(arch["external_packages"])[:8]) or "-"),
            ],
        )


# ---- audit --------------------------------------------------------------
def _print_audit_result(
    c: CliContext, detail: dict[str, Any], *, findings: list[dict[str, Any]] | None = None
) -> None:
    if c.json_output:
        render.echo_json({"task": detail, "findings": findings or []})
        return
    render.kv_panel(
        f"Audit {detail['id']}",
        [
            ("status", detail["status"]),
            ("mode", detail["mode"]),
            ("error", detail.get("error") or "-"),
            (
                "workflow",
                f"{(detail.get('workflow') or {}).get('status')} degraded={(detail.get('workflow') or {}).get('degraded')}",
            ),
            ("findings", json.dumps(detail.get("finding_counts", {}).get("by_severity", {}))),
        ],
    )
    workflow = detail.get("workflow") or {}
    if workflow.get("stages"):
        render.stages_table(workflow["stages"])
    if findings:
        render.findings_table(findings, title="Findings")
    summary = detail.get("summary") or {}
    if summary.get("repairs"):
        render.console.print(
            f"Repairs: {json.dumps(summary['repairs'])}  fixed={summary.get('fixed', 0)} verified={summary.get('verified_fixed', 0)}"
        )


@app.command("audit")
def audit_command(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
    path: str | None = typer.Argument(
        None, help="Project directory (omit when using --project-id)"
    ),
    project_id: str | None = typer.Option(None, "--project-id", help="Existing project ID"),
    fix: bool = typer.Option(False, "--fix", help="Also plan and apply automatic repairs"),
    max_ai_files: int | None = typer.Option(
        None, "--max-ai-files", help="Override number of files sent to the model"
    ),
) -> None:
    """Run a full audit workflow on a project."""
    _apply_json(ctx, json_output)
    c = _cli(ctx)
    if path is None and project_id is None:
        render.print_error("provide PATH or --project-id")
        raise typer.Exit(code=1)
    try:
        container = c.container()
        task = container.audits.create(
            project_id=project_id,
            path=path if project_id is None else None,
            mode="audit_fix" if fix else "audit",
            start=False,
            max_ai_files=max_ai_files,
        )
        detail = asyncio.run(container.audits.run(task["id"]))
        findings = (
            container.findings.list(task_id=task["id"], page_size=200)["items"]
            if detail["status"] == "completed"
            else []
        )
    except CodeSentinelError as exc:
        raise _fail(exc) from exc
    _print_audit_result(c, detail, findings=findings)
    if detail["status"] != "completed":
        raise typer.Exit(code=1)


# ---- fix ----------------------------------------------------------------
@app.command("fix")
def fix_command(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
    task_id: str = typer.Option(..., "--task", help="Audit task ID"),
    auto: bool = typer.Option(
        False, "--auto", help="Repair all eligible confirmed findings automatically"
    ),
    finding_id: str | None = typer.Option(None, "--finding", help="Repair one specific finding"),
    max_findings: int | None = typer.Option(
        None, "--max", help="Maximum findings to repair in this run"
    ),
) -> None:
    """Repair confirmed findings in isolated worktrees (patch → test → review → rollback on failure)."""
    _apply_json(ctx, json_output)
    c = _cli(ctx)

    try:
        result = asyncio.run(
            c.container().repairs.fix_task(
                task_id, finding_id=finding_id, max_findings=max_findings, auto=auto, actor="cli"
            )
        )
    except CodeSentinelError as exc:
        raise _fail(exc) from exc
    if c.json_output:
        render.echo_json(result)
        return
    if "single" in result:
        res = result["single"]
        render.kv_panel(
            f"Repair {res['finding']['rule_id']}",
            [
                ("finding", res["finding"]["id"]),
                ("status", res["finding"]["status"]),
                ("outcome", res["outcome"]["status"]),
                ("verified", res["outcome"]["verified"]),
                ("message", res["outcome"]["message"]),
            ],
        )
        return
    detail = result["task"]
    if result.get("note"):
        typer.echo(result["note"])
    render.kv_panel(
        "Fix run",
        [
            ("task", detail["id"]),
            ("status", detail["status"]),
            ("workflow", (detail.get("workflow") or {}).get("status")),
        ],
    )
    outcomes = result.get("outcomes") or []
    if outcomes:
        from rich.table import Table

        table = Table(title="Repair outcomes")
        table.add_column("Finding")
        table.add_column("Rule")
        table.add_column("Outcome")
        table.add_column("Verified")
        table.add_column("Message", overflow="fold")
        for o in outcomes:
            table.add_row(
                str(o.get("finding_id")),
                str(o.get("rule_id")),
                str(o.get("status")),
                str(o.get("verified")),
                str(o.get("message"))[:90],
            )
        render.console.print(table)
    elif detail.get("summary", {}).get("repairs"):
        render.console.print(json.dumps(detail["summary"]["repairs"]))


# ---- test ---------------------------------------------------------------
@app.command("test")
def run_tests_command(
    ctx: typer.Context,
    task_id: str = typer.Option(..., "--task", help="Audit task ID"),
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
) -> None:
    """Run the project's detected test suite inside the sandbox (isolated copy)."""
    _apply_json(ctx, json_output)
    c = _cli(ctx)
    try:
        result = asyncio.run(c.container().audits.run_tests(task_id))
    except CodeSentinelError as exc:
        raise _fail(exc) from exc
    failed = result["status"] not in ("passed", "no_tests")
    if c.json_output:
        render.echo_json(result)
        raise typer.Exit(code=int(failed))
    render.kv_panel(
        "Test run",
        [
            ("status", result["status"]),
            ("exit code", result["exit_code"]),
            (
                "passed/failed/errors/skipped",
                f"{result['passed']}/{result['failed']}/{result['errors']}/{result['skipped']}",
            ),
            ("duration", f"{result['duration_ms']} ms"),
            ("command", " ".join(result.get("command") or []) or "-"),
            ("notes", "; ".join(result.get("notes") or []) or "-"),
        ],
    )
    if result.get("excerpt"):
        render.console.print(result["excerpt"][-2000:])
    if failed:
        raise typer.Exit(code=1)


# ---- report -------------------------------------------------------------
@app.command("report")
def report_command(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
    task_id: str = typer.Option(..., "--task", help="Audit task ID"),
    fmt: str = typer.Option(
        "markdown", "--format", "-f", help="markdown | json | summary (counts only)"
    ),
    output: str | None = typer.Option(None, "--output", "-o", help="Write report to file"),
) -> None:
    """Generate a private report or export counts from a completed snapshot."""
    _apply_json(ctx, json_output)
    c = _cli(ctx)
    if fmt not in ("markdown", "md", "json", "summary"):
        raise typer.BadParameter("Choose markdown, md, json or summary", param_hint="--format")
    try:
        if fmt == "summary":
            counts = c.container().reports.summary_export(task_id, by_task=True)
            if output:
                try:
                    with Path(output).open("x", encoding="utf-8") as dest:
                        dest.write(counts)
                except OSError:
                    render.print_error("Cannot create summary; specify a new writable file")
                    raise typer.Exit(code=1) from None
            if not output or c.json_output:
                typer.echo(counts)
            else:
                typer.echo("Counts-only summary written.")
            return
        report = c.container().reports.ensure_for_task(task_id)
    except CodeSentinelError as exc:
        raise _fail(exc) from exc
    if fmt == "json" or (c.json_output and not output):
        content = json.dumps(report["content"], indent=2, ensure_ascii=False, default=str)
    else:
        content = report.get("markdown") or ""
    if output:
        Path(output).write_text(content, encoding="utf-8")
        if c.json_output:
            render.echo_json({"report_id": report["id"], "output": output, "format": fmt})
        else:
            render.console.print(f"report written to {output}")
    else:
        print(content)


@app.command("compare")
def compare_command(
    ctx: typer.Context,
    task: str = typer.Option(..., "--task", help="Target task ID"),
    baseline: str = typer.Option(..., "--baseline", help="Baseline task ID from the same project"),
    kind: str = typer.Option("all", help="all | added | changed | removed | unchanged"),
    page: int = typer.Option(1, min=1),
    page_size: int = typer.Option(20, min=1, max=100),
    fail_on_new: Severity | None = typer.Option(
        None,
        "--fail-on-new",
        help="Exit 3 for any new observation at this severity or higher, even on other pages",
    ),
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
) -> None:
    """Compare two completed audit snapshots by exact rule and location. No rescan."""
    _apply_json(ctx, json_output)
    c = _cli(ctx)
    try:
        reports = c.container().reports
        delta = reports.compare(
            task, baseline, by_task=True, kind=kind, page=page, page_size=page_size
        )
    except CodeSentinelError as exc:
        raise _fail(exc) from exc
    if c.json_output:
        typer.echo(json.dumps(delta, ensure_ascii=True))
    else:
        render.comparison(delta)
    if fail_on_new is not None and reports.exceeds_threshold(delta, fail_on_new):
        raise typer.Exit(code=3)


# ---- status / resume ----------------------------------------------------
@app.command("status")
def status_command(
    ctx: typer.Context,
    task_id: str = typer.Argument(..., help="Audit task ID"),
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
) -> None:
    """Show audit task status, stages, findings and repairs."""
    _apply_json(ctx, json_output)
    c = _cli(ctx)
    try:
        detail = c.container().audits.get(task_id)
    except CodeSentinelError as exc:
        raise _fail(exc) from exc
    _print_audit_result(c, detail)


@app.command("resume")
def resume_command(
    ctx: typer.Context,
    task_id: str = typer.Argument(..., help="Audit task ID"),
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
) -> None:
    """Resume an interrupted, paused or failed audit from its last checkpoint."""
    _apply_json(ctx, json_output)
    c = _cli(ctx)
    try:
        detail = asyncio.run(c.container().audits.resume(task_id))
    except CodeSentinelError as exc:
        raise _fail(exc) from exc
    _print_audit_result(c, detail)
    if detail["status"] != "completed":
        raise typer.Exit(code=1)


# ---- config -------------------------------------------------------------
config_app = typer.Typer(
    help="Show or update configuration", invoke_without_command=True, no_args_is_help=False
)


@config_app.callback()
def config_root(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
) -> None:
    _apply_json(ctx, json_output)
    if ctx.invoked_subcommand is not None:
        return
    c = _cli(ctx)
    data = c.container().config.get_public()
    if c.json_output:
        render.echo_json(data)
        return
    render.echo_json(data)


@config_app.command("set")
def config_set(
    ctx: typer.Context,
    key: str = typer.Argument(...),
    value: str = typer.Argument(...),
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
) -> None:
    """Set a runtime-tunable setting, e.g. `codesentinel config set repair.min_severity P2`."""
    _apply_json(ctx, json_output)
    c = _cli(ctx)
    try:
        parsed: Any = json.loads(value)
    except json.JSONDecodeError:
        parsed = value
    try:
        data = c.container().config.set_value(key, parsed)
    except CodeSentinelError as exc:
        raise _fail(exc) from exc
    section, field = key.split(".", 1)
    if c.json_output:
        render.echo_json({"key": key, "value": data[section][field]})
    else:
        render.console.print(f"[green]{key}[/green] = {data[section][field]!r}")


@config_app.command("get")
def config_get(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
    key: str = typer.Argument(..., help="Dotted path, e.g. repair.max_attempts_per_finding"),
) -> None:
    """Print one configuration value."""
    _apply_json(ctx, json_output)
    c = _cli(ctx)
    data = c.container().config.get_public()
    node: Any = data
    for part in key.split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            render.print_error(f"unknown config key: {key}")
            raise typer.Exit(code=1)
    if c.json_output or isinstance(node, (dict, list)):
        render.echo_json({key: node})
    else:
        print(node)


app.add_typer(config_app, name="config")


# ---- doctor -------------------------------------------------------------
@app.command("doctor")
def doctor_command(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
    check_providers: bool = typer.Option(
        False, "--check-providers", help="Also probe configured model providers"
    ),
) -> None:
    """Check the environment, analyzers, sandbox and providers."""
    _apply_json(ctx, json_output)
    c = _cli(ctx)
    try:
        report = asyncio.run(c.container().system.doctor(check_providers=check_providers))
    except CodeSentinelError as exc:
        raise _fail(exc) from exc
    if c.json_output:
        render.echo_json(report)
    else:
        render.checks_table(report["checks"])
        render.console.print(
            f"overall: [bold]{report['status']}[/bold]  (codesentinel {report['version']})"
        )
    if report["status"] == "error":
        raise typer.Exit(code=1)


# ---- serve --------------------------------------------------------------
@app.command("serve")
def serve_command(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
    host: str | None = typer.Option(None, "--host", help="Bind address (default from config)"),
    port: int | None = typer.Option(None, "--port", help="Bind port (default from config)"),
) -> None:
    """Start the REST API + Web UI server."""
    _apply_json(ctx, json_output)
    from codesentinel.api.app import run_server

    c = _cli(ctx)
    settings = c.settings()
    render.console.print(
        f"CodeSentinel API listening on http://{host or settings.api_host}:{port or settings.api_port} (docs at /docs)"
    )
    run_server(settings, host=host, port=port)


@app.command("version")
def version_command() -> None:
    """Show the CodeSentinel version."""
    typer.echo(f"codesentinel {__version__}")


if __name__ == "__main__":  # pragma: no cover
    app()
