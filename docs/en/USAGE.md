# Usage

Applies to CodeSentinel `0.3.0` Preview. This document covers installation, configuration, the CLI, the standalone worker, the REST/Web console, model providers, PostgreSQL, test-execution limits, and troubleshooting. See the [release checklist](../RELEASE_CHECKLIST.md) for verification steps and outstanding requirements. Container deployment is covered in [Deployment](../DEPLOYMENT.md).

## Purpose and when to use it

CodeSentinel is a local, single-user audit and repair engine. It inventories a project, runs built-in static rules (optionally plus ruff/mypy adapters), optionally adds model-assisted review, validates findings against the cited source, generates and applies single-file patches in an isolated Git worktree or shadow copy, optionally runs the project's tests, rolls back on failure, and writes JSON + Markdown reports. Every stage is persisted, so a run can pause and resume from checkpoints.

It covers only general software correctness, quality, performance, and compatibility analysis plus the platform's own execution-boundary safeguards (loopback-only server, input validation, secret redaction, isolated patches, gated test execution). It is **not** a vulnerability scanner and does **not** perform vulnerability discovery, exploit generation, attack, or external probing. There is no multi-user authentication, the API accepts loopback binds only, and leases, worktrees, and reports are local paths: single host only.

## Prerequisites

| Item | Requirement |
| --- | --- |
| OS and user | Linux, non-root user (the trusted test mode additionally requires `euid != 0`) |
| Python | `>= 3.12` (`requires-python = ">=3.12"` in `pyproject.toml`) |
| Dependency manager | `uv`; source installation and the wheel build script use `uv.lock` and `uv` |
| Git | `git` on `PATH`; needed for worktree isolation and Git state detection; `doctor` reports `git` as `fail` if missing |
| Optional: analyzers | `ruff` and `mypy` from the `dev` extra; when missing the adapters are skipped and `doctor` may report `analyzers` as `warn` |
| Optional: Tree-sitter | The `treesitter` extra provides the call-site index in `scan` and the architecture map; it is **an optional dependency**: when missing the index is empty and languages are recorded under `missing`, without affecting core analysis |
| Optional: test sandbox | Offline rootless `podman` plus the local image `localhost/codesentinel-test:0.1.0`, used for untrusted test runs when trusted fixture mode is off |
| Optional: Web UI build | Node.js and npm, needed only to build the Web console from source |
| Optional: PostgreSQL | `psycopg[binary]` from the `postgres` extra |

### Install from source

```bash
cd /path/to/CodeSentinel
uv sync --locked --extra dev --extra treesitter
# add --extra postgres if you need PostgreSQL
cd frontend && npm ci && npm run build && cd ..
uv run codesentinel --version
```

- `uv sync --locked` resolves dependencies from `uv.lock`; the core CLI/API works without extras. `dev` installs pytest, pytest-asyncio, pytest-cov, ruff, mypy, and types-PyYAML; `treesitter` installs `tree-sitter` plus python/javascript/typescript/go/java/rust grammars; `postgres` installs `psycopg[binary]`.
- When running the Web console from a source checkout, build the frontend first (`npm run build` runs `tsc -b && vite build`, output in `frontend/dist`). CLI and HTTP API do not need frontend files.
- In a source checkout `serve` finds `frontend/dist` automatically; `CODESENTINEL_FRONTEND_DIR` is normally unnecessary and overrides that lookup when set.
- `python -m codesentinel` and `python -m codesentinel.worker` are equivalent entry points; `uv run codesentinel --version` prints `codesentinel 0.3.0`.

### Build and install a wheel (frontend embedded)

The Web frontend is packaged into `codesentinel/web` inside the wheel by the build script, so a wheel install needs neither Node.js nor the source checkout:

```bash
cd /path/to/CodeSentinel
cd frontend && npm ci && npm run build && cd ..
python3 scripts/build_wheel.py --output dist
# install into the target virtual environment:
uv pip install dist/codesentinel-0.3.0-py3-none-any.whl
# or: python3 -m pip install dist/codesentinel-0.3.0-py3-none-any.whl
codesentinel --version
```

- `scripts/build_wheel.py` requires `frontend/dist/index.html` plus `assets/*.js` and `assets/*.css`, and requires `uv` on `PATH` (it invokes `uv build --wheel` in a temporary directory). Missing assets fail with `Missing assets: first run npm ci && npm run build in frontend/`; missing `uv` fails with `uv is required to build a distribution`.
- The script copies frontend assets into `src/codesentinel/web/` in a temporary tree, verifies that assets referenced by the HTML are present, asserts that the wheel contains `codesentinel/web/*` and the Alembic migration revision `0001`, and rejects `node_modules`/`__pycache__`. It copies the wheel to `--output` (default `dist/`) and prints its SHA-256 and filename.
- An installed server finds the embedded frontend in `codesentinel/web`; `CODESENTINEL_FRONTEND_DIR` still overrides it. Without any frontend directory the server exposes the API only.

## Upgrading from 0.2.5

`0.3.0` is a preview release with no database migration, schema or dependency change relative to `0.2.5`.

1. Stop the API (`codesentinel serve`) and any standalone worker (`python -m codesentinel.worker`).
2. Back up the data directory (default `~/.local/share/codesentinel`), including `codesentinel.db` and `reports/`.
3. Update the CLI, API and worker together to `0.3.0`.

Reports and saved snapshots written by `0.1.0`, `0.2.0` or `0.2.5` remain as stored; they are readable and comparable without re-auditing, and the old snapshot is not rewritten. Comparisons against a different tool version add a version warning. Upgrading does not backfill or rewrite existing repair records: patches generated before `0.3.0` carry no receipt and cannot be handed off, so run a new audit and repair with this version when you need an exportable verified patch (see "Review repair history and export a verified patch"). The offline test image stays `localhost/codesentinel-test:0.1.0`.

## Minimal working example

Run from the repository root (sample directories are included):

```bash
# 1) Read-only scan: languages, manifests, test command, architecture (project untouched)
uv run codesentinel scan examples/no-tests

# 2) Run one full audit synchronously with JSON output
uv run codesentinel audit examples/no-tests --json
#    Output looks like {"task": {...}, "findings": [...]}; note task.id

# 3) Inspect task status, stage table, and counts
uv run codesentinel status <task_id>

# 4) Export the Markdown report to a file
uv run codesentinel report --task <task_id> --output codesentinel-report.md
```

- Sample directories: `examples/buggy-python` (contains a repairable sample), `examples/no-tests`, `examples/clean-python` (clean project with tests), `examples/multilang`, `examples/prompt-injection`, `examples/dangerous-build`, and `examples/cart`. Do not run `init` directly on the repository's `examples/`: it writes `codesentinel.yaml` there. Copy it to a temporary directory first if needed.
- Any command initialises the data directory and database on first container construction; `scan` is read-only over the project but still creates the local data directory.
- With no model provider configured, `audit` still runs static analysis; the `ai_audit` stage is skipped and the run is marked degraded, while the task can still complete normally.
- See the [Release checklist](../RELEASE_CHECKLIST.md) for installation checks and their limits.

## Core usage

### Command overview

Global options live on the root command: `--json`, `--config/-c PATH`, `--data-dir DIR`, `--verbose/-v`, `--version`; `--help/-h` works on every command. Most subcommands other than `version` also accept `--json` after the subcommand.

| Command | Purpose | Notes |
| --- | --- | --- |
| `codesentinel init [PATH] [--force]` | Write a `codesentinel.yaml` template and register the project | Refuses to write when the target is a symlink; keeps an existing template without `--force` (`config_created: false`); the template is not loaded automatically as control-plane config |
| `codesentinel scan [PATH] [--no-architecture]` | Read-only detection of languages, frameworks, manifests, tests, architecture | Never modifies or registers the project; `--no-architecture` skips the import graph and call-site index |
| `codesentinel audit [PATH] [--project-id ID] [--fix] [--max-ai-files N]` | Run an audit synchronously (repair stages depend on mode and policy) | `--fix` means `mode=audit_fix`; repair stages are planned only in that mode when `repair.enabled=true`; one of PATH or `--project-id` is required; exits 1 if the final status is not `completed` |
| `codesentinel fix --task ID [--auto / --finding FID] [--max N]` | Repair confirmed findings | Neither flag means a dry run; `--finding` repairs one finding; `--auto` runs/resumes an unfinished task first, then repairs `confirmed` findings whose severity is at least `repair.min_severity` (severity rank not higher than the threshold); `--max` accepts 0–100 |
| `codesentinel repairs --task ID [--page N] [--page-size N] [--json]` | List repair attempts for one task | Lightweight and paginated: newest first, with status, attempt number, strategy and finding summary only; no diffs, test logs, review or worktree path; `--task` is required; `--page` ≥ 1 (default 1), `--page-size` 1–200 (default 20); an unknown task returns an empty page instead of an error |
| `codesentinel patch --repair REPAIR_ID [--output FILE] [--sha256 HEX] [--json]` | Inspect stored verification and, optionally, export the verified patch | `--repair` takes a repair attempt ID only; without `-o` it inspects and prints metadata without writing a file or the diff; `-o` writes a new file (see "Review repair history and export a verified patch"); `--sha256` must match exactly; `--json` prints metadata only |
| `codesentinel test --task ID` | Run the detected test command | Runs in an isolated copy; exits 0 for `passed` or `no_tests`, 1 otherwise (the same exit code applies with `--json`) |
| `codesentinel report --task ID [-f markdown / md / json / summary] [-o FILE]` | Build or export the report, or counts-only summary | `-f summary` prints fixed counts; `-o` with `summary` only creates a new file; an invalid `-f` is rejected; see the `--json` rules below |
| `codesentinel compare --task ID --baseline ID [--kind all / added / changed / removed / unchanged] [--page N] [--page-size N] [--fail-on-new SEV] [--json]` | Compare two completed saved snapshots of the same project | Task IDs on both sides; read-only over saved reports, no rescan; `--fail-on-new` exits 3; see "Compare saved report snapshots" below |
| `codesentinel status TASK_ID` | Task, stages, finding counts | Does not list individual findings (`findings` is always `[]` in JSON) |
| `codesentinel resume TASK_ID` | Resume from the last checkpoint | Fails with `task <id> is already completed` for finished tasks; exits 1 unless the result is `completed` |
| `codesentinel config [get KEY / set KEY VALUE]` | Show or change runtime configuration | With no subcommand prints the full public config JSON regardless of `--json` |
| `codesentinel doctor [--check-providers]` | Diagnose environment, analyzers, sandbox, providers | Exits 1 only when the overall status is `error` (any `fail` check); `--check-providers` probes configured providers |
| `codesentinel serve [--host H] [--port P]` | Start the REST API and Web console | Loopback only, default `127.0.0.1:8765` |
| `codesentinel version` | Print the version | `codesentinel --version` works too; `version` does not accept `--json` |

Exit codes: `0` success; `1` domain error or a result that does not meet the success condition (the message goes to stderr with the prefix `error: `); `3` only from `compare --fail-on-new` when a new observation at or above the threshold exists; command-line usage errors exit non-zero (usually 2) via Typer. `repairs` and `patch` are the exception in `--json` mode: a domain error prints one `{"error": {...}}` line to stdout and exits 1 instead of the `error: ` line on stderr. The CLI has no enqueue flag: `audit` always runs synchronously in the current process. Use the REST API plus the standalone worker when you want a queue.

Exact `report` semantics:

- `-f` accepts only `markdown`, `md`, `json`, or `summary`; anything else is rejected as a usage error (`Choose markdown, md, json or summary`) with no fallback, and no output file is touched.
- Without `-o` and without `--json`: `-f markdown`/`md` (default) prints Markdown; `-f json` prints the report `content` as formatted JSON.
- Without `-o`, with `--json`: prints the report `content` as JSON regardless of `-f` (except `summary`, below).
- With `-o FILE`: writes the content selected by `-f`; with `--json` prints metadata `{"report_id", "output", "format"}`, otherwise prints `report written to <FILE>`.
- `-f summary` prints the fixed counts-only object (see "Compare saved report snapshots") and reads an existing completed report snapshot only; it never builds a missing report. With `-o FILE` the file must be new (exclusive creation): an existing or unwritable target fails with `error: Cannot create summary; specify a new writable file` and exit 1. Without `-o` it prints counts JSON; with `-o` and `--json` stdout still carries the counts JSON (not metadata), and with `-o` without `--json` it prints `Counts-only summary written.`.

`test --json` uses the same success condition as human output: only `passed` and `no_tests` exit 0; `failed`, `error`, and `timeout` exit 1 after printing JSON to stdout.

### JSON output

- `--json` affects successful responses. `test` still emits JSON before exiting 1 for non-passing results, and `compare --fail-on-new` emits the comparison before exiting 3. On domain errors stderr prints `error: <message>` and the exit code is 1 — **not JSON**; when `details` exist, a second line carries JSON truncated to 500 characters. Scripts should key off the exit code.
- JSON is printed by rich's `print_json` for most commands; the JSON printed by `report`, `compare --json`, and `report -f summary` is written as plain text via `print`/`typer.echo` (`compare --json` escapes non-ASCII). Terminal output may carry colours and indentation; redirected or piped output is plain text that `json.loads` accepts. `repairs` and `patch` print through `typer.echo`; with `--json` (including the global `--json` placed before the subcommand) a domain error is one `{"error": {"code", "message", "details"}}` line on stdout with exit code 1, while human mode writes the `error: …` line to stderr.

| Command | JSON shape |
| --- | --- |
| `init --json` | `{"config_file", "config_created", "project"}` |
| `scan --json` | Profile object: `name`, `root`, `primary_language`, `languages[]` (each with `language`, `files`, `lines`, `bytes`), `ecosystems`, `manifests` (list of manifest paths), `dependencies` (`{manifest_path: dependency_count}`), `test_frameworks`, `test_command`, `has_tests`, `entry_points`, `build_scripts`, `git`, `total_files`, `source_files`, `total_lines`, `warnings`; without `--no-architecture` also `architecture` (`modules`, `edges`, `cycles`, `layers`, `external_packages`, `top_hubs`, `call_index` where `call_index` contains `sites`, `indexed`, `truncated`, `missing`, `malformed`) |
| `audit --json`, `status --json`, `resume --json` | `{"task": {...}, "findings": [...]}`; `audit` includes up to 200 findings when the task is `completed`; `status` and `resume` always return an empty `findings` list |
| `fix --task ID --json` | Dry run: `{"task", "outcomes": [], "note": "dry run: specify --auto or --finding to execute"}`; `--auto`: `{"task", "outcomes": [...]}`; `--finding`: `{"single": {"finding": {...}, "outcome": {...}}}` |
| `test --task ID --json` | `{status, exit_code, passed, failed, errors, skipped, duration_ms, excerpt, command, notes}`; a normal run also includes `worktree_notes`; `status` is one of `passed`, `failed`, `no_tests`, `error`, `timeout` |
| `report --task ID --json` (no `-o`) | Report `content` as formatted JSON (regardless of `-f`, except `summary`) |
| `report --task ID -f json` (no `--json`) | Report `content` as formatted JSON |
| `report ... --output FILE --json` | `{"report_id", "output", "format"}` (not used with `-f summary`) |
| `report --task ID -f summary [--json]` | Counts-only summary object (fixed keys; see below); with `-o` and `--json`, stdout is still this object |
| `compare --task ID --baseline ID --json` | `{"report_id", "baseline_id", "counts", "added_by_severity", "warnings", "items", "total", "page", "page_size", "pages"}` |
| `repairs --task ID --json` | Pagination object `{items, total, page, page_size, pages}`; each item carries only `id`, `task_id`, `finding_id`, `attempt_no`, `status`, `strategy`, `started_at`, `finished_at` and `finding` (`id`, `rule_id`, `title`); no patches, diff, test logs, review or worktree path; `pages` is 0 when `total` is 0 |
| `patch --repair ID --json` | Metadata `{available, reason, sha256, source_sha256, bytes, baseline, regression}`, never the diff; when unavailable, `available` is `false`, `sha256`/`source_sha256` are `null`, `bytes` is `0`, and `baseline`/`regression` are `null` |
| `config --json` | Same public config as `GET /api/v1/config` (secrets masked, includes `runtime_overrides`) |
| `config get KEY --json` | `{"<key>": <value>}`; without `--json` a scalar value is printed bare (e.g. `3`) and an object or list is printed as JSON |
| `config set KEY VALUE --json` | `{"key", "value"}`; without `--json` prints `key = value` |
| `doctor --json` | `{status, version, platform, checks[], providers[], time}`; each `checks[]` entry is `{name, status, detail}` with `status` in `ok`/`warn`/`fail`, overall status in `ok`/`degraded`/`error` |

Fields of the `task` object: `id`, `project_id`, `status` (`pending`, `running`, `completed`, `failed`, `paused`; the model also defines `cancelled`), `mode` (`audit`, `audit_fix`), `config`, `summary`, `error`, `created_at`, `started_at`, `finished_at`. When a workflow execution exists it also carries `workflow` (`id`, `task_id`, `status`, `current_stage`, `degraded`, `error`, `stages[]` where each stage has `key`, `stage`, `status`, `started_at`, `finished_at`, `duration_ms`, `attempts`, `error`, `summary`). The output of `audit`, `status`, and `resume` additionally includes `finding_counts` (`total`, `by_severity`, `by_status`). API pagination objects always have the shape `{items, total, page, page_size, pages}`.

### Compare saved report snapshots

`codesentinel compare`, `GET /api/v1/reports/{report_id}/compare`, and the Reports page compare two local saved SQL report snapshots. They are read-only over already stored reports: they do not rescan the project, rebuild a missing report, read live findings, or compare workspace files. Both sides must be completed reports of the same project from two different tasks. Tool versions may differ, in which case a warning is added; cross-project pairs and same-task pairs are rejected.

Matching is exact on the full rule ID, category, path, line, and column (`column: null` is different from `column: 0`). There is no rule-family, message, or nearby-line matching. A moved line or column appears as one removal plus one addition. A removal means the observation is absent from the target snapshot at that location, not that a fix was verified. `verified` is the evidence-match boolean, not the repair-verification status.

| Change kind | Meaning |
| --- | --- |
| `added` | The location exists only in the target snapshot |
| `changed` | The location exists in both, and severity, status, or `verified` differs |
| `removed` | The location exists only in the baseline snapshot; not proof of a fix |
| `unchanged` | The location exists in both with the same severity, status, and `verified` |

Items are ordered by change kind (`added`, `changed`, `removed`, `unchanged`), then severity rank (P0 first), path, line, column (`null` first), rule ID, and category. `title` is not compared. If one snapshot has two findings with the same matching key, the comparison is rejected as ambiguous.

`counts` and `added_by_severity` always describe the whole comparison. `kind`, `page`, and `page_size` (1–100, default 20; page starts at 1) only filter and paginate `items`, `total`, and `pages`; they never change `counts` or `added_by_severity`. `warnings` is a server-generated list of fixed messages: exact locations and movement, degraded reports, differing tool versions, differing analyzer sets, and skipped analyzers or an empty analyzer inventory.

```bash
uv run codesentinel compare --baseline <baseline_task_id> --task <target_task_id>
uv run codesentinel compare --baseline <baseline_task_id> --task <target_task_id> \
  --kind added --page 1 --page-size 20 --fail-on-new P1 --json
```

- CLI `compare` takes task IDs on both sides; REST `compare` and the Web panel take report IDs. Missing reports are not generated on demand.
- `--fail-on-new SEV` exits 3 when `added_by_severity` contains any added observation at `SEV` or higher (for `P1`, that is P0 and P1). It covers all added observations in the whole comparison, including unconfirmed or model-proposed candidates, regardless of `--kind` or page. Severity-only changes are `changed`, not `added`, and do not trigger it. Exit 3 is a gate signal only: it is not a certification, and exit 0 does not prove the target has no issues. An invalid severity value is a usage error.
- `--json` prints plain JSON with non-ASCII escaped; human output prints counts, warnings, and a page table.

**Counts-only summary.** `report --task <task_id> -f summary` and `GET /api/v1/reports/{report_id}/export?format=summary` produce the same object for one completed snapshot (no baseline, no diff):

| Field | Content |
| --- | --- |
| `total_findings` | Number of findings in the snapshot |
| `by_severity` | Fixed keys `P0`–`P4`, each a count |
| `by_status` | Fixed keys `detected`, `confirmed`, `fix_planned`, `fixed`, `verified`, `failed`, `unresolved`, `suppressed`, each a count |
| `evidence_matched` | Findings whose `verified` evidence-match flag is true |
| `degraded_reports` | `0` or `1` from the snapshot's degraded flag |
| `analyzers_run`, `analyzers_skipped` | Counts of analyzer inventory entries whose `ran` is true or false |

The object is built from counts with fixed keys and enum names; it contains no code, file paths, finding IDs, titles, task IDs, or report IDs. It requires an existing completed report snapshot and never builds a missing report. `evidence_matched` is the evidence flag, not repair verification; counts are not a quality certificate. See the `report` semantics above for `-o` (new file only) and `--json` stdout rules, and the REST table below for download filenames.

### Review repair history and export a verified patch

`codesentinel repairs --task ID` pages through the repair attempts of one task, and `codesentinel patch --repair REPAIR_ID` inspects the stored verification evidence; only `-o` writes a patch file. Both read existing rows in the local database: they do not rescan the project, run tests, call models, or modify project files. An exported patch is the private snapshot stored at audit time, not a diff regenerated from the current checkout.

```bash
# Lightweight list: newest first, no diffs or test logs
uv run codesentinel repairs --task <task_id>

# Inspect only: availability, source fingerprint, patch digest, bytes and test counts
uv run codesentinel patch --repair <repair_id>

# Controlled export: check the digest first, then write a new file
# (the destination directory must already exist and lie outside the project)
install -d -m 700 ~/codesentinel-handoff
uv run codesentinel patch --repair <repair_id> \
  --sha256 <handoff.sha256> -o ~/codesentinel-handoff/codesentinel.patch
```

- `repairs --task` requires `--task` (marked required in `--help`); `--page` starts at 1 (default 1) and `--page-size` is 1–200 (default 20). Human-readable output prints the total and page number, then one line per attempt with ID, status, `#attempt_no` and rule ID; it hints the next page when `page < pages`, and `Inspect: codesentinel patch --repair REPAIR_ID` when the page has items. An unknown task ID prints `0 repair attempt(s) · page 1` and exits 0: listing does not check whether the task exists. REST `brief=1` is the same lightweight view (see the REST table below).
- Without `-o`, `patch --repair` only inspects: human mode prints `Verified patch · N bytes (private snapshot, not merged)`, `Source SHA-256` and `Patch SHA-256`, the `baseline`/`regression` counts, and a reminder to compare the source digest and review the diff; an unavailable handoff prints `Unavailable: <reason>` and exits 0 (when `--sha256` is also given, an unavailable handoff fails with exit 1 instead of printing `Unavailable:`). `--json` prints metadata only and never the diff. `--repair` accepts a repair attempt ID, not a finding or task ID.

**When a handoff is available.** On every detail read and every download the server rechecks the original stored record against the current rules; it looks neither at the current checkout nor at any redacted serialization. `handoff` in the detail response is `available: true` with `reason: "ready"` only when all of these hold:

- The repair attempt has `status: succeeded`, a finish time and no error, and maps to a `completed` audit of the same project whose registered root path is absolute.
- The finding has status `verified`, the evidence-match flag `verified` is true, and `model_proposed` is false.
- Independent review has `verdict: approve`, an empty `reasons` list, and every check true (`diff_non_empty`, `scope_limited`, `size_within_limit`, `no_test_modification`, `tests_not_weakened`, `no_dangerous_patterns`, `change_is_real`, `syntax_valid`, `tests_not_failing`, and any others present).
- There is exactly one applied `unified_diff` patch, it covers only the finding's one file, and it still satisfies the current patch policy: eligible path, no redaction marker, no `\r`, trailing newline, single-file diff of at most 256000 characters (the displayed byte count uses UTF-8), changed lines within the current `repair.max_patch_lines`, and line counts equal to the stored added/removed counts.
- The patch carries the receipt written upon application in the isolated copy (`version` 1 with `repair_id`, `source_sha256`, `sha256`), and recomputing it from the stored diff and the finding's stored `source_sha256` matches the stored values exactly.
- A baseline and a regression test row exist for the same command, and their counts match the stored test summaries item by item; the baseline status is `passed` or `failed` (never `no_tests`), the regression status is `passed` with `exit_code` 0 and `ok: true`, and `compare_tests` accepts it.

So a repair with no tests (`no_tests`) or one that only reached `fixed` cannot be handed off. Older records have no receipt and are never backfilled, so they stay unavailable; re-run the audit and repair with this version. Lowering `repair.max_patch_lines` later also makes a previously available patch fail the current policy on the next check.

**Controlled export.** A file is written only with `-o FILE`, and its bytes are exactly the stored snapshot that passed the digest check:

- The target must be a new file whose parent directory already exists; the resolved parent (including a symlinked alias) must lie outside the source project, otherwise `error: Save outside the source project.`; an empty name or `..` reports `error: Choose a new file outside the source project.`.
- An existing target (or a symlink pointing at one) reports `error: Output exists. Choose a new file.`; nothing is overwritten and no symlink is followed. The bytes are staged in a `.patch-*` temporary file in the same directory, `fsync`ed, and then hard-linked to the target name; a failure leaves no partial file and does not fall back to a cross-filesystem copy, reporting `error: Cannot save patch. Check the destination and hard-link support.`. A successful file is owner-read/write only (`0600`).
- `--sha256` requires 64 lowercase hex characters; a malformed value reports `error: Expected a lowercase SHA-256 digest.`, and a value that differs from the stored patch digest reports `error: Patch digest mismatch. Inspect the repair again.`; neither writes a file. `--sha256` without `-o` only re-verifies the digest. An API `sha256` query parameter outside `^[0-9a-f]{64}$` fails query validation with 422 `validation_error`.

**Review manually; no comparison, no merge.** A patch contains a source-code diff, so the exported file, the raw diff preview and reports are all private data; keep them in a directory only you can read. The tool never compares the patch with the current file: if the source changed after the audit, it neither detects nor reports that, and only `source_sha256` is available for your own fingerprint comparison; review an exported patch in an isolated copy (a temporary directory or disposable worktree) before deciding to use it. Download and export only copy bytes: nothing is applied, merged or committed, and project files stay untouched. `verified` describes tests and independent review inside an isolated copy, not a merge. The receipt is an integrity check for the trusted local database, not a digital signature: it detects inconsistencies between records but cannot prove the patch is correct, and anyone who can rewrite the database can rewrite the receipt.

### Config file and environment variables

Configuration is looked up in this order only (`core/config.py::discover_config_file`):

1. the path given to `--config` / `-c`;
2. the `CODESENTINEL_CONFIG` environment variable;
3. `~/.config/codesentinel/config.yaml`;
4. otherwise defaults plus environment variables only.

A `codesentinel.yaml` in the current directory or inside the audited project is **never** read automatically as control-plane configuration; project contents are data (`tests/regression/test_runtime_contract.py::test_no_project_config_discovery` pins this). `codesentinel init` only writes a config template into a project directory; using it requires an explicit `--config <path>` and should be limited to directories you trust. Keep the control-plane config in a directory only you can read:

```bash
install -d -m 700 ~/.config/codesentinel
$EDITOR ~/.config/codesentinel/config.yaml   # use ${VAR} references for secrets
chmod 600 ~/.config/codesentinel/config.yaml
```

- Strings in the config file support `${VAR}` and `${VAR:-default}` expansion at load time. Keep only references in the file and real secrets in environment variables. Model provider keys and custom header values are registered for redaction. `config`/`providers` expose `api_key_set: true|false` instead of these credentials. Redaction is best-effort, not a guarantee. Keep secrets out of other fields and fixtures and treat reports, events and logs as private.
- The data directory defaults to `~/.local/share/codesentinel`. The first container built by any command, the API, or the worker creates `workspaces/`, `reports/`, `logs/`, `plugins/`, `exports/`, and the SQLite database `codesentinel.db`; the `locks/` directory is created lazily with mode `0700` on first lock. Keep the data directory under a home directory only you can read and mind your umask.
- Override the data directory with `--data-dir DIR` or `CODESENTINEL_DATA_DIR` (the environment variable wins over `--data-dir`). **The worker has no `--data-dir` option**; point it at a data directory only through environment variables or the config file.

Precedence: defaults < config file < environment variables. `--data-dir` is passed as an explicit override, yet `CODESENTINEL_DATA_DIR` still wins over it.

- Environment variables that override the same key in the config file (`core/config.py::_env_overrides`): `CODESENTINEL_DATA_DIR`, `CODESENTINEL_DATABASE_URL`, `CODESENTINEL_API_HOST`, `CODESENTINEL_API_PORT`, `CODESENTINEL_LOG_LEVEL`, `CODESENTINEL_LOG_JSON`.
- Other `CODESENTINEL_<FIELD>` variables (nested ones as `CODESENTINEL_<SECTION>__<FIELD>`, e.g. `CODESENTINEL_AUDIT__MAX_FILES`, `CODESENTINEL_REPAIR__MIN_SEVERITY`) are read by pydantic-settings; when the config file already sets the same field, the config-file value wins.
- Environment variables read directly by other modules and not part of `Settings`: `CODESENTINEL_CONFIG` (config path), `CODESENTINEL_PROJECTS_ROOT` (API project root), `CODESENTINEL_FRONTEND_DIR` (frontend `dist` directory), `CODESENTINEL_TRUSTED_FIXTURES` (trusted test mode).
- Invalid types or out-of-range values produce `error: invalid configuration; check field types and bounds` without echoing the offending value.

Top-level config keys and defaults:

- Top level: `data_dir` (`~/.local/share/codesentinel`), `database_url` (empty, defaults to SQLite `data_dir/codesentinel.db`), `api_host` (`127.0.0.1`), `api_port` (`8765`), `log_level` (`INFO`), `log_json` (`false`), `config_file` (read-only, records the loaded path), `models`, `audit`, `repair`, `sandbox`, `workflow`, `plugins`.
- `models`: `providers[]`, `routing{}`, `circuit_breaker_threshold` 3, `circuit_breaker_cooldown_s` 60.
- `audit`: `max_files` 5000, `max_file_bytes` 1000000, `max_ai_files` 12, `max_ai_findings` 60, `severity_threshold` `P4`, `ignore_patterns` `[]`, `enabled_analyzers` `[]`, `disabled_rules` `[]`, `test_file_patterns` (a default set of test path patterns).
- `repair`: `enabled` `true`, `max_attempts_per_finding` 3, `max_findings_per_run` 5, `min_severity` `P3`, `run_tests` `true`, `require_review` `true`, `allow_ai_patches` `true`, `max_patch_lines` 200, `keep_worktrees` `false`.
- `sandbox`: `cpu_seconds` 180, `memory_mb` 1024, `file_size_mb` 128, `timeout_s` 300, `allow_network` `false`, `max_output_bytes` 200000, `require_network_isolation` `false`, `allowed_env` (`PATH`, `LANG`, `LC_ALL`, `TERM`, `HOME`, `TMPDIR`).
- `workflow`: `stage_timeout_s` 600, `max_stage_retries` 1.
- `plugins`: `dirs` `[]` (direct subdirectories of `data_dir/plugins` containing `plugin.py` are always loaded as well, plus the entry-point group `codesentinel.plugins`; plugins run in-process with the current user's privileges — there is no plugin sandbox).

Runtime-tunable configuration (`codesentinel config set KEY VALUE` or `PUT /api/v1/config`):

- Only the four sections `audit`, `repair`, `sandbox`, `workflow` are tunable, with keys shaped `<section>.<field>`. The value is parsed as JSON when possible, otherwise kept as a string. Results are stored under `override:<key>` in `system_config` and applied automatically the next time a container is built (`services/container.py::apply_runtime_overrides`); the current process also updates the relevant service settings.
- Execution policy is explicitly locked: `sandbox.allowed_env`, `sandbox.allow_network`, `sandbox.require_network_isolation`, `repair.require_review`, `repair.allow_ai_patches`, `repair.run_tests` fail with `execution policy is not runtime-editable`.
- Keys must contain a dot; an unknown section reports `section '<x>' is not runtime-configurable` with the allowed list; an unknown field reports `unknown setting '<key>'` with allowed fields; validation failures report `invalid value for <key>: N validation error(s)`. `audit.severity_threshold` must be one of `P0`–`P4` (labels `Critical`/`High`/`Medium`/`Low`/`Info` are also accepted); otherwise `invalid severity threshold: <value>`.
- Examples: `codesentinel config set repair.min_severity P2`, `codesentinel config set audit.max_ai_files 5`, `codesentinel config get repair.max_attempts_per_finding`.

```yaml
# ~/.config/codesentinel/config.yaml (example; secrets referenced via environment variables)
data_dir: ~/.local/share/codesentinel
api_host: 127.0.0.1
api_port: 8765
log_level: INFO

audit:
  max_ai_files: 8
  severity_threshold: P4

repair:
  enabled: true
  max_findings_per_run: 3
  min_severity: P3

workflow:
  stage_timeout_s: 600
```

Plugins: place a directory containing `plugin.py` under `data_dir/plugins/<name>/` or in a directory listed in `plugins.dirs`, or declare an entry point in the `codesentinel.plugins` group. `plugin.py` must define `register(registry)`; plugins can register only through `PluginRegistry.register_analyzer` and `register_rule`. Load failures are isolated in `PluginInfo.error` without affecting other plugins or the main flow. Plugins run in-process with the current user's privileges.

### Model providers

Providers go under `models.providers[]`; per-role routing goes under `models.routing{role: [id, ...]}`. No provider is required: the `ai_audit` stage is skipped and the run is marked degraded, and `repair` falls back to deterministic single-file strategies only.

| `type` | Default `base_url` | `api_key` |
| --- | --- | --- |
| `openai` | `https://api.openai.com/v1` | Required, otherwise the provider is skipped (`api_key not configured`) |
| `deepseek` | `https://api.deepseek.com/v1` | Required |
| `anthropic` | `https://api.anthropic.com` | Required |
| `openai_compatible` | `http://127.0.0.1:8000/v1` | Optional (local gateways) |
| `ollama` | `http://127.0.0.1:11434` | Not used |

- `base_url` accepts HTTPS, or HTTP whose host is `localhost`, `127.0.0.1`, or `::1`; it must not carry credentials, a query string, or a fragment, otherwise config validation fails.
- `api_key` and `headers` values support `${VAR}` and `${VAR:-default}`, expanded when config is loaded; these values are registered for redaction and omitted from `config`/`providers`. Treat all logs, events and reports as sensitive. The `model_providers` table stores non-secret metadata only.
- Remaining fields: `id`, `model`, `temperature` (0–2, default 0.1), `timeout_s` (>0 and ≤600, default 60), `max_retries` (0–5, default 2), `max_tokens` (16–200000, default 2048), `enabled` (default `true`), `headers`.
- **`max_tokens` is an upper bound on a single model response, not a floor**: when the caller passes a value, the router sends `min(caller_value, configured max_tokens)`; when the caller omits it, the configured value is used. OpenAI-compatible and Anthropic requests send it as `max_tokens`, Ollama as `options.num_predict`.
- Routing role names: `default`, `architecture`, `bug_hunter`, `compatibility`, `performance`, `quality`, `repair`, `review`. Provider IDs must be nonempty and unique. Use the role's list when present, otherwise `default`, otherwise all available providers in order. Configured lists are strict and deduplicated. An empty list or no usable listed ID means no completion request for that role. Use `default: []` for opt-in roles. Manual `doctor --check-providers` still probes all available providers.
- Failure handling: each routed call allows up to `1 + max_retries` logical attempts per provider. In JSON mode the OpenAI-compatible adapter can resend once without `response_format` after a 400 within an attempt. Agent schema repair can start another routed call. Timeout/unavailability retries back off and stop at the circuit limit, while auth/protocol errors jump to the next provider; the circuit breaker opens after 3 failures for 60 seconds by default (`models.circuit_breaker_threshold`, `models.circuit_breaker_cooldown_s`), and cooling providers receive no new completions. If all providers fail or are cooling, the error is `provider_unavailable`. New calls can try again after cooldown. The state belongs to one router instance; running requests are not cancelled.
- Structured model JSON is bounded to a nesting depth of 64. Deeper JSON, recursion or an oversized numeric literal fails as a sanitized `StructuredOutputError` without echoing the payload; the agent can retry once through schema repair, then degrades.
- Model output is always a proposal: it is re-checked against source, marked `model_proposed`, never severity-upranked, and is not used as input for automatic repair (on-demand repair requires statically confirmed findings).
- `doctor --check-providers` sends a health-check GET, not a completion request: OpenAI-compatible/DeepSeek query `GET {base_url}/models`, Anthropic queries `GET {base_url}/v1/models`, and Ollama queries `GET {base_url}/api/tags` (and also checks that the model is pulled). Unreachable providers are reported as `warn` in diagnostics.

```yaml
models:
  providers:
    - id: openai
      type: openai
      api_key: ${OPENAI_API_KEY}
      model: gpt-4o-mini
      timeout_s: 60
      max_retries: 2
      max_tokens: 2048
    - id: gateway
      type: openai_compatible
      base_url: https://llm.internal.example/v1
      api_key: ${LLM_GATEWAY_TOKEN}
      model: coder-large
    - id: local-ollama
      type: ollama
      base_url: http://127.0.0.1:11434
      model: qwen2.5-coder:7b
  routing:
    default: [openai]
    repair: [openai, gateway]
    review: [local-ollama]
```

Set the matching environment variables before starting the process (never commit them or put them in the config file):

```bash
export OPENAI_API_KEY="…"
export LLM_GATEWAY_TOKEN="…"
uv run codesentinel doctor --check-providers
```

**Verifying a provider.** Start with a non-sensitive synthetic input and an approved endpoint. Check the selected role, response validation and fallback status. A successful role or a mock response does not verify other providers, multi-agent inference or model-assisted repair. See the [release checklist](../RELEASE_CHECKLIST.md).

### Standalone worker: enqueue, claim, and recover

Rows in `audit_tasks` double as queue entries. Enqueue through the REST API only:

```bash
curl -s -X POST http://127.0.0.1:8765/api/v1/audits \
  -H 'Content-Type: application/json' \
  -d '{"path": "examples/no-tests", "mode": "audit", "queue": true}'
```

- Returns HTTP 202 with the task object: `status` is `pending` and `config` is `{"queued": true}`. With `queue: true` the server does not start in-process execution (`start` is ignored). `path` must sit inside `CODESENTINEL_PROJECTS_ROOT` (default: the server process's current directory).
- `queue: false` with `start: false` creates a `pending` task without `queued`: the server will not run it and the worker will not claim it; start it with `POST /api/v1/audits/{id}/resume` or `codesentinel resume <id>`.
- `POST /api/v1/audits` defaults to `start: true`; without `queue` it runs in the background inside the server process.

Start the worker (same data directory and configuration as the API; the worker has no `--data-dir`):

```bash
# The worker reads CODESENTINEL_CONFIG / ~/.config/codesentinel/config.yaml and CODESENTINEL_* variables
export CODESENTINEL_DATA_DIR="$HOME/.local/share/codesentinel"

uv run python -m codesentinel.worker --once      # claim and process at most one job, then exit
uv run python -m codesentinel.worker             # stay resident, poll every 1 second when idle
```

- Claim rule: the oldest `status=pending` task whose `config.queued` is true, in creation order; `pending` tasks without `queued` are skipped. The worker calls `WorkflowEngine.run(task_id, expected="pending")`; if it loses the race (`ConflictError`) it moves on to the next candidate.
- `--once` exits after processing one task (success or failure) or when nothing is claimable.
- Recover interrupted jobs:

```bash
uv run python -m codesentinel.worker --recover --once
```

`--recover` also considers tasks with `status=running` and reruns them with `resume=True`: known stages are skipped via checkpoints, stages left `running` are reset to `pending`, and `expected="running"` guards against another process taking over. If another process holds the task lease, `exclusive()` raises `ConflictError` and the worker skips that task. Without `--recover`, a `running` task left behind by a crashed process is never rerun automatically; recover it explicitly.

- Lease: a non-blocking `flock` on `data_dir/locks/<sha256(task_id)>` (`core/leases.py`). The kernel releases it when the process dies, so a stale `running` flag cannot block recovery forever; valid on a single host only.
- Execution is at-least-once per task, not exactly-once: the stage at the crash point runs again, and while handlers check for existing rows/worktrees before creating new ones, external side effects are not deduplicated.
- Other recovery paths: `codesentinel resume <task_id>` (synchronous) and `POST /api/v1/audits/{id}/resume` (202, background execution; returns 409 `conflict` with `Cannot resume a terminal task` for `completed`/`cancelled` tasks).
- `SIGINT`/`SIGTERM` make the resident worker exit cooperatively: it finishes the job in hand and then leaves.

### REST API and Web console

Start the server:

```bash
# From source: build the frontend first
cd frontend && npm ci && npm run build && cd ..
# A wheel install needs no build: the frontend is embedded in codesentinel/web
uv run codesentinel serve
# prints: CodeSentinel API listening on http://127.0.0.1:8765 (docs at /docs)
```

Frontend directory resolution (`api/app.py::_default_frontend_dir`): `CODESENTINEL_FRONTEND_DIR` → packaged `codesentinel/web` (the wheel location) → the source checkout's `frontend/dist`. A candidate counts only if it contains `index.html`; an unusable candidate is skipped and the next one is tried, and when none qualifies the server exposes the API alone, where `/` returns an API error JSON. In a source checkout, `frontend/dist` is found automatically after `npm run build`.

Open `http://127.0.0.1:8765/` for the Web console; `http://127.0.0.1:8765/docs` serves OpenAPI docs (`/api/v1/openapi.json`). Page routes: `/` (Dashboard), `/projects`, `/audits` (`/audits/:taskId`), `/findings`, `/repairs`, `/reports`, `/agents`, `/settings`. `/settings` shows providers and edits `audit`/`repair`/`sandbox`/`workflow` runtime configuration through `PUT /api/v1/config`, with six execution-policy fields kept read-only. Run doctor skips model probes by default. Selecting Contact model providers opts in to one health request for each enabled, usable built-in provider for this run only; this can send configured authentication. Model providers themselves are defined in the config file; the Web page only displays them.

On `/reports`, History is paginated server-side (20 per page). Select a target report first (from History, a `?id=` link, or a `?task=` deep link), then press `Pin baseline` on another completed report of the same project; the button appears only for eligible reports. Choose a category (`All`, `Added`, `Changed`, `Removed`, `Unchanged`) and press `Compare` to load results; after that, changing the category or page refreshes them from the server. The selected report and a pinned baseline survive History page changes; an ineligible baseline is flagged and disables comparison until another is pinned or the baseline is cleared. Counts are always totals; items are paginated 20 per page. Removed items are labeled as no longer observed, not fixed. `Download counts only` appears for completed reports and downloads `codesentinel-summary.json` (`format=summary`); full reports and comparisons are private.

On `/repairs`, the attempt list on the left is paginated server-side with `brief=1`, 20 per page; `?task=<task_id>` narrows it to one task (with a task-filter bar and `Clear filter`), `?id=<repair_id>` selects the detail, and both can be combined. The detail is hidden if the repair is outside the selected task. The list refreshes automatically; click `Refresh evidence` to reload the detail. A failed reload hides the stale download until a successful `Retry`. The `Verified patch handoff` panel in the detail shows the patch SHA-256, the original source fingerprint, the exact byte size, and the before (`Before (baseline)`) and after (`After (regression)`) counts for `Passed`, `Failed`, `Errors` and `Skipped`. The `Download verified patch` link (native download, filename `codesentinel.patch`, pointing at `/api/v1/repairs/{id}/patch?sha256=…`) appears only when `available: true`, `reason: "ready"`, both fingerprints and the byte size are well formed, the test counts are complete, and the handoff belongs to the selected `?id=`; the patch bytes are not requested until you activate the link. Otherwise the panel shows `Verified patch unavailable` with the server's reason, or `Verified patch blocked` when metadata is incomplete or the ID does not match, and download stays disabled. If the response has no `handoff` field (for example against an older server), the panel says the legacy record has no handoff metadata and keeps the raw patch preview, test runs and review checks below.

Local frontend development (hot reload): `cd frontend && npm run dev`; Vite listens on 5173 and proxies `/api` (including WebSocket) to `VITE_API_TARGET`, default `http://127.0.0.1:8765`.

Console polling is single-flight: a slow response does not overlap the next poll, and an explicit reload during an in-flight request runs as soon as it settles. A late response or error from a previous selection is discarded, so stale finding action messages and busy states do not appear on another finding. Persisted events use `created_at`; live stream frames may carry `ts`, and a missing or invalid timestamp renders as `—`.

Access restrictions of the server (a single-operator local authority, not multi-user authentication):

- `serve` accepts only loopback binds `127.0.0.1`, `localhost`, `::1`; any other `--host` raises `serve is loopback only` and exits non-zero.
- Every HTTP request and WebSocket checks that `Host` is `localhost`/`127.0.0.1`/`[::1]`/`testserver` (an optional port is allowed), that `Origin`, when sent, matches that host, and that `Sec-Fetch-Site` is neither `cross-site` nor `same-site`. Violations return 403 `origin_denied` (WebSocket closes with 1008). Reverse proxies that rewrite Host, and access through a LAN IP, both hit this rule.
- Normal responses carry `X-Request-ID`, `X-Response-Time-ms`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, and a `Content-Security-Policy` on everything except `/docs*`.
- Project paths sent to the API must resolve inside `CODESENTINEL_PROJECTS_ROOT` (default `.`, the `serve` working directory); otherwise 422 `validation_error` with `outside the configured project root`. Relative paths resolve against that root, so `examples/no-tests` works when `uv run codesentinel serve` is started in the repository root.

REST endpoints (base path `/api/v1`):

| Method and path | Purpose and main parameters |
| --- | --- |
| `GET /health` | `{status, version, database, providers_available, time}`; `status: degraded` when the database is unreachable |
| `GET /doctor?check_providers=` | Same as `codesentinel doctor --json` |
| `GET /config` | Public config with secrets masked, including `runtime_overrides` |
| `PUT /config` | Body `{"key", "value"}`, same as `config set`; returns the public config |
| `GET /providers` | `{"providers": [...], "router": {available, skipped, routing, circuits}}`; provider entries include `id`, `name`, `type`, `base_url`, `model`, `enabled`, `config` (non-secret fields), `api_key_set` |
| `GET /plugins` | `{"plugins": [{name, kind, version, path, description, status, error, registered}]}` |
| `POST /projects` | Body `{"path", "name"?}`, 201, idempotent (re-registering the same path refreshes the profile, same `id`) |
| `GET /projects?page=&page_size=&search=` | Paginated projects |
| `GET /projects/{project_id}` | Project detail |
| `POST /audits` | Body `{"project_id"?, "path"?, "mode"?, "start"?, "queue"?, "max_ai_files"?, "repair"?}`, 202; with `start=true` and `queue=false` it runs in the background inside the server process; `mode: "audit_fix"` with `repair: false` runs as `audit` |
| `GET /audits?project_id=&status=&page=&page_size=` | Paginated tasks (with `workflow_status`, `current_stage`) |
| `GET /audits/{task_id}` | Task detail plus `workflow` and `finding_counts` |
| `POST /audits/{task_id}/resume` | 202, background resume; 409 for terminal tasks (`completed`/`cancelled`) |
| `GET /audits/{task_id}/findings?category=&severity=&status=&search=&page=&page_size=` | Paginated findings for the task (with a `repairs` summary) |
| `GET /audits/{task_id}/agents` | `{"items": [...]}` agent executions |
| `GET /audits/{task_id}/workflow` | Workflow execution state; 404 when no execution exists |
| `GET /audits/{task_id}/report` | Report; built on demand when the task is `completed`/`failed`/`paused` and no report exists yet |
| `GET /audits/{task_id}/events?after_id=&type_prefix=&limit=` | `{"items": [...]}` persisted events, `limit` 1–1000 |
| `GET /findings?task_id=&project_id=&category=&severity=&status=&search=&page=&page_size=` | Paginated findings across tasks |
| `GET /findings/{finding_id}` | Finding detail with evidence, history, and repairs |
| `PATCH /findings/{finding_id}/status` | Body `{"status", "reason"?}`; invalid transitions return 422 `validation_error`; `fixed`/`verified`/`fix_planned` cannot be set directly without repair evidence |
| `POST /findings/{finding_id}/suppress` | Body `{"reason"?}`, defaults to `suppressed by user` |
| `POST /findings/{finding_id}/repair` | On-demand repair of one confirmed finding; returns `{"finding", "outcome"}`; requires a completed audit, a statically confirmed finding (not `model_proposed`), and an eligible path |
| `GET /repairs?task_id=&finding_id=&page=&page_size=&brief=` | Paginated repair attempts (`page_size` default 50, max 200); `brief=1` returns the lightweight view: newest first, items carry only `id`, `task_id`, `finding_id`, `attempt_no`, `status`, `strategy`, `started_at`, `finished_at` and `finding{id, rule_id, title}`, without patches, tests, review or worktree path; without `brief` the order is oldest first and patches and tests are included |
| `GET /repairs/{repair_id}` | Repair attempt detail with patches, tests, review, the finding and `handoff` metadata (`available`, `reason`, `sha256`, `source_sha256`, `bytes`, `baseline`, `regression`); `handoff` is recomputed from the stored record on every request, and older records usually return `available: false` with a reason |
| `GET /repairs/{repair_id}/patch?sha256=` | Download the exact stored bytes of a verified patch; rechecks stored evidence on every request and never applies the patch; 200 with `Content-Type: text/x-diff` and `Content-Disposition: attachment; filename="codesentinel.patch"`; `sha256` is optional and must match `^[0-9a-f]{64}$`; 404 `not_found` for an unknown attempt, 409 `conflict` when the handoff is unavailable or the digest differs, 422 `validation_error` for a malformed parameter |
| `GET /reports?page=&page_size=` | Reports list without `content`; items include `project_id`, `task_status`, `project_name`, and `summary` |
| `GET /reports/by-task/{task_id}` | Report for a task (built on demand when missing) |
| `GET /reports/{report_id}` | Report detail (Markdown and content) |
| `GET /reports/{report_id}/compare?baseline=&kind=&page=&page_size=` | Compare two saved snapshots of one project; both `report_id` and `baseline` are report IDs (1–64 chars); `kind` defaults to `all`; `page` ≥ 1, `page_size` 1–100 (default 20); returns counts, `added_by_severity`, warnings, and paginated items; 404 for a missing report, 409 for same task/different project/non-completed/inconsistent snapshots, 422 for invalid parameters |
| `GET /reports/{report_id}/export?format=` (`markdown`/`md`, `json`, `summary`) | Attachment download; `Content-Disposition` filename `<task_id>.md`, `<task_id>.json`, or fixed `codesentinel-summary.json` for `summary` (counts only, completed snapshot required); unsupported formats return 404 |
| `GET /events?task_id=&after_id=&type_prefix=&limit=` | Query persisted events |
| `WS /api/v1/ws/tasks/{task_id}?after_id=` | Live task event stream |

Error bodies are always `{"error": {"code", "message", "details"}}`. Common codes: `not_found` (404), `validation_error` (422), `config_error` (400), `conflict` (409), `policy_denied` (403), `origin_denied` (403), `provider_unavailable` (503), `provider_error` (502), `provider_timeout` (504), `structured_output_invalid` (502), `patch_error`/`patch_conflict` (422/409), `sandbox_error`/`sandbox_timeout` (500/504), `storage_unavailable` (503), `http_404`/`http_405`, `internal_error` (500).

```bash
# Typical calls (server already running on 127.0.0.1:8765)
curl -s http://127.0.0.1:8765/api/v1/health
curl -s -X POST http://127.0.0.1:8765/api/v1/projects \
  -H 'Content-Type: application/json' -d '{"path": "examples/no-tests"}'
curl -s -X POST http://127.0.0.1:8765/api/v1/audits \
  -H 'Content-Type: application/json' -d '{"path": "examples/no-tests", "start": true}'
curl -s http://127.0.0.1:8765/api/v1/audits/<task_id>
```

WebSocket `/api/v1/ws/tasks/{task_id}`: first replays up to 500 persisted events after `after_id` as `{"kind": "event", "id", "task_id", "type", "payload", "created_at"}`, then sends `{"kind": "ready", "task_id", "last_event_id"}`. Afterwards it polls the database every 0.75 s for new events and sends `{"kind": "heartbeat", "ts"}` after roughly 19 idle seconds. A missing task first receives `{"kind": "error", "code": "not_found", "message": ...}` and is then closed with 4404; a connection failing `allowed()` is closed with 1008. The database stays authoritative — delivery is only a wakeup. Event types include `task.created`, `task.status`, `stage.started`, `stage.finished`, `agent.started`, `agent.finished`, `finding.created`, `finding.status`, `repair.started`, `repair.finished`, `report.generated`, `sandbox.command`, `provider.call`, `warning`, `error`.

### PostgreSQL

The default is SQLite (`data_dir/codesentinel.db`, WAL, foreign keys, 5 s `busy_timeout`, `synchronous NORMAL`). To use PostgreSQL:

```bash
uv sync --locked --extra postgres
export CODESENTINEL_DATABASE_URL="${APP_DATABASE_URL:?Set APP_DATABASE_URL privately}"
```

Supply `APP_DATABASE_URL` through a trusted secret manager. Alternatively set `database_url: ${APP_DATABASE_URL}` in the trusted YAML and omit the export above. Use a full `postgresql+psycopg` URL with properly encoded components. The driver comes with the `postgres` extra. Treat connection URLs and diagnostic output as private even when masked.

- The schema is managed by the Alembic revisions packaged in `codesentinel.migrations`. When any entry point builds a container, `Database.create_all()` runs `alembic upgrade head`; an unversioned legacy database matching the frozen initial schema is stamped, an incompatible one is refused. Manual migration is normally unnecessary.
- Manual run: `uv run alembic -c alembic.ini upgrade head` (`migrations/env.py` takes the URL from `CODESENTINEL_DATABASE_URL`, then the URL resolved by `Settings.load()`; `sqlalchemy.url` in `alembic.ini` is only a fallback).
- Single-host limits are unchanged: leases are still a local `flock` under `data_dir/locks`, and worktrees, reports, and the sandbox audit log stay under the local `data_dir`, so PostgreSQL does not let several hosts share one run. When several processes share one database, still avoid running the same task concurrently.
- Before adopting it, run `alembic upgrade head` and `codesentinel doctor` against your own non-production database and record the result in the [Release checklist](../RELEASE_CHECKLIST.md).

### Test execution and trusted test mode

`codesentinel test` and the regression tests inside the repair flow both go through the same sandbox gate (`sandbox/runner.py`, `testing/runner.py`).

**By default (without `CODESENTINEL_TRUSTED_FIXTURES`) untrusted execution is blocked.** In untrusted mode the command is passed unchanged (keeping `python3` in argv, without rewriting it to an absolute interpreter path) to `sandbox/oci.py`, which requires `podman` on `PATH`, a non-root user, `sandbox.allow_network` false, and the exact command `["python3", "-m", "pytest", "-q"]`. If any precondition is unmet (for example no `podman`, `npm test`/`go test`, or network policy disallows it), it immediately returns exit code 126 with `killed_reason="blocked"` and stderr `Execution blocked: requires offline rootless Podman and the local pytest image`; the test status is recorded as `error`, never `passed`. This is a default-block path, not a general test runner: only the default Python pytest command can match it, and test commands for other languages are blocked by default.

That default path also requires the pre-provisioned local image `localhost/codesentinel-test:0.1.0` (`--pull=never`, `--network=none`, `--read-only`, `--cap-drop=ALL`, `--user=65534:65534`, and other flags in `sandbox/oci.py` and `sandbox/Containerfile`). The input archive skips `.env*`, `*.pem`, `*.key`, `.git`, `.venv`, `node_modules`, `__pycache__`, refuses symlinks, and enforces archive size and file-count limits.

**Trusted test mode (only for fixtures you trust).** Setting `CODESENTINEL_TRUSTED_FIXTURES=1` as a non-root user (read at process start/container construction; ignored for root) switches to the in-process restricted runner:

```bash
CODESENTINEL_TRUSTED_FIXTURES=1 uv run codesentinel test --task <task_id>
```

Limits in this mode: `RLIMIT_CPU` (`sandbox.cpu_seconds`), `RLIMIT_AS` (`memory_mb`), `RLIMIT_FSIZE` (`file_size_mb`), `RLIMIT_CORE=0`, `RLIMIT_NOFILE=256`; environment allowlist (`sandbox.allowed_env`, plus `PYTHONDONTWRITEBYTECODE=1`, `CI=1`, `HOME` pointing at the workdir, `TMPDIR` at `<workdir>/.tmp` or the system temp dir); when network is disabled, `http_proxy`/`https_proxy`/`all_proxy` etc. point at the `http://127.0.0.1:9` black hole, and if `unshare -rn true` succeeds the command is wrapped in `unshare -rn`; environment overrides whose names contain `KEY`/`TOKEN`/`SECRET`/`PASSWORD`/`CREDENTIAL` are rejected; cwd is refused when it is `/`, `/etc`, `/proc`, `/sys`, `/dev`, `/root`, `/boot`, `/var/run`, the user's home directory itself, or a subdirectory of `/proc`, `/sys`, `/dev`; timeouts kill the process group; every run appends a record to `data_dir/logs/sandbox_audit.jsonl`.

This is **not** an isolation boundary: the process runs as the current user and can read and write all your files and environment; project test code can read secrets on disk. `doctor`'s `sandbox_network_isolation` check is always `warn` and its detail includes `trusted fixtures are NOT isolated; Podman requires a live image test`; do not treat it as an "isolated" green light. Analyzers, agents, plugins, and review cannot bypass this gate, and execution-policy settings such as `sandbox.allow_network`, `sandbox.allowed_env`, and `repair.run_tests` are not runtime-editable (see "Config file and environment variables").

Test execution rules:

- Only the single `test_command` detected in the project profile runs (Python default `python3 -m pytest -q`, Node `npm test --silent`, Go `go test ./...`, Rust `cargo test --quiet`, Java `mvn -q test`, Ruby `bundle exec rspec`, PHP `vendor/bin/phpunit`, and similar common forms). No dependency installation and no build scripts are run; with no detected test command, `codesentinel test` returns `status: no_tests` and exits 0.
- Output is parsed heuristically from the last summary lines (pytest/unittest/node/cargo). Unittest skipped and expected-failure tests count as skipped, unexpected successes count as failed, and a final `Ran N tests` line without a following `OK`/`FAILED` summary is recorded as `error` with a note. Node TAP/spec summaries (`#` or `ℹ`) preserve skipped, todo and cancelled counts (cancelled as errors). Incidental "no tests" text does not override actual passed, failed or error counts; an empty collection with skipped modules remains `no_tests`. Missing counts in other output do not raise an error; exit codes 126/127 with no counts are recorded as `error`.
- `fixed` means the patch was applied and approved by independent review; it becomes `verified` only when regression tests pass and do not regress against baseline (`compare_tests`), and the report's `verified_fixed` counts only those. If the project has tests and `repair.run_tests=true` but tests are blocked, fail, or cannot be compared with baseline, the patch is rolled back (`rolled_back`) and the repair does not stay `fixed`. Only when tests are not configured or regression testing is disabled can a reviewed patch remain `fixed` (`verified=false`).

### Output files

Data directory (default `~/.local/share/codesentinel`, changeable with `--data-dir` or `CODESENTINEL_DATA_DIR`):

```text
<data_dir>/
  codesentinel.db          SQLite database (or database_url when configured)
  workspaces/              Git worktrees or shadow copies for repairs (cleaned up when repair.keep_worktrees=false)
  reports/<task_id>.json   Final report JSON
  reports/<task_id>.md     Final report Markdown
  logs/sandbox_audit.jsonl One JSON audit record per sandbox execution
  locks/<sha256(task_id)>  Task lease files (locks/ created lazily with 0700)
  plugins/                 Auto-loaded local plugin directory
  exports/                 Reserved for exported artifacts
```

- Reports are written to `reports/<task_id>.json|.md` in `final_reporting`, and can also be exported with `codesentinel report --task ID -o FILE` or API `GET /api/v1/reports/{report_id}/export`. When a task is `completed`/`failed`/`paused` and has no report yet, `report` and `GET /audits/{id}/report` build one on demand; `-f summary`, comparison, and the `summary` export never build reports. They do not update saved reports. The application may still initialize its directories and migrate the database during startup. `report -f summary -o FILE` requires a new output file.
- An exported verified patch is written to the new file named by `-o` or to the browser download directory, not into `data_dir/exports/` (still reserved); it may contain source code and is private data.
- Sandbox audit record fields: `ts`, `task_id`, `command`, `cwd`, `exit_code`, `timed_out`, `killed_reason`, `duration_ms`, `network_isolation`, `changed_files` (`added`/`modified`/`deleted`).
- Logs go to stderr only (no log files): `--verbose` sets DEBUG, `log_level` controls the level, and `log_json: true` or `CODESENTINEL_LOG_JSON=true` emits JSON lines. All logs, events, and reports pass through the redacting formatter, but redaction is a safety net only.
- The original audited project is not modified: patches are applied only in worktrees or shadow copies under `workspaces/`, and review rejection or test failure rolls back and cleans up.

## Common pitfalls and error messages

| Symptom or message | Cause and action |
| --- | --- |
| `error: invalid configuration; check field types and bounds` | Config or environment variable type/range is invalid (the offending value is not echoed). Check `api_port`, numeric fields, and provider `base_url` |
| `error: config file not found: <path>` | `--config` or `CODESENTINEL_CONFIG` points to a missing file |
| `error: cannot parse config file <path>` / `must contain a mapping at top level` | YAML syntax error, or the top level is not a mapping |
| `error: not a directory: <path>` | `init` path is not a directory (for `scan` the message is `path is not a directory`; project registration uses `project path is not a directory`) |
| `error: provide PATH or --project-id` | `audit` received neither a path nor `--project-id` |
| `error: audit task not found: <id>` | Wrong task id, or CLI and worker use different `data_dir` values |
| `error: task <id> has not produced a report yet (status: <status>)` | The task is still `pending`/`running`; reports are built on demand only for `completed`/`failed`/`paused` |
| `error: Saved report not found; wait for the audit to complete` / 404 | Comparison or `-f summary`/`format=summary` needs an existing saved report of a completed task; it never builds one. Check the ID and `data_dir` |
| `error: Choose two different audit tasks` / `error: Select reports from two different audit tasks` / 409 | Baseline and target are the same task or report, or two reports of one task |
| `error: Both reports must belong to the same project` / 409 | Comparison across projects is rejected |
| `error: Only completed report snapshots can be used` / 409 | One of the two tasks/reports is not completed; wait for it to finish |
| `error: Incomplete or inconsistent report snapshot; run a new audit` / `error: Report identity does not match its stored task` / 409 | Stored report content is incomplete, inconsistent, or does not match stored IDs; there is no partial comparison |
| `error: Ambiguous locations in report; cannot compare reliably` / 409 | One snapshot contains two findings with the same rule, category, path, line, and column |
| `error: Multiple saved reports for one task; select exact report IDs` / 409 | CLI `compare` keys on task IDs and the task has more than one saved report; use the REST endpoint with report IDs |
| `error: Use all, added, changed, removed or unchanged` / `error: Page starts at 1; page size must be 1 to 100` / `error: Expected a saved report or task identifier` / 422 | Invalid `kind`, `page`, `page_size`, or empty/over-64-character identifier (API returns 422 `validation_error`; CLI exits 1 for service validation errors, while range and required-option errors are Typer usage errors) |
| `error: Choose markdown, md, json or summary` | Invalid `report -f` value; it is rejected as a usage error without falling back, and existing files are untouched |
| `error: Cannot create summary; specify a new writable file` | `report -f summary -o FILE` refuses to overwrite: the target exists or is not writable |
| `compare` exits 3 | `--fail-on-new` found any added observation at or above the threshold in the whole comparison; this is the intended gate result, and exit 0 is not a certification |
| `error: task <id> is already completed` (CLI `resume`) / 409 `Cannot resume a terminal task` (API) | Do not resume a finished task (or a cancelled task through the API) |
| `error: Another process holds the task lease` / 409 `conflict` | Another process or worker holds the task; wait for it and never run the same task from the CLI and the worker at once |
| `error: requires a completed audit and statically confirmed source finding` | On-demand repair requires a completed task, a statically confirmed (not model-proposed) finding, and an eligible path |
| `error: finding in status '<x>' cannot be auto-repaired; only confirmed findings qualify` | Only `confirmed`/`fix_planned`/`failed`/`unresolved` can be auto-repaired, not `verified` or `suppressed` |
| `error: repair attempt budget exhausted` | `repair.max_attempts_per_finding` (default 3) is used up |
| `error: architecture findings are advisory and not auto-repaired` | `CS-A…` architecture advisories never take part in automatic repair |
| `error: automatic repair is disabled in configuration` | `repair.enabled` is `false` |
| `error: no deterministic strategy for this rule and no model provider is available` | No deterministic repair strategy for the rule and no available model provider |
| `error: Repair attempt not found.` (`patch --repair`) / 404 `not_found` | The repair attempt ID does not exist, or the CLI and API use different `data_dir` values; `--repair` does not take a finding or task ID |
| `error: Patch digest mismatch. Inspect the repair again.` / 409 `conflict` | `--sha256` or `sha256=` differs from the stored patch digest; read `handoff.sha256` (shown as `Patch SHA-256` in the CLI) again before exporting |
| `error: Expected a lowercase SHA-256 digest.` (CLI) / 422 `validation_error` (API) | `--sha256` is not 64 lowercase hex characters, or the API `sha256` query value does not match `^[0-9a-f]{64}$` |
| `error: Save outside the source project.` / `error: Choose a new file outside the source project.` / `error: Output exists. Choose a new file.` / `error: Cannot save patch. Check the destination and hard-link support.` (/ 409 `conflict`) | An `-o` target must be a new file outside the source project whose parent directory exists; an existing target (including a symlink), a missing directory, a full disk or a filesystem without hard links is refused, and existing files are never overwritten |
| `patch --repair` prints `Unavailable: …`, detail shows `handoff.available: false`, or download returns 409 | The record does not meet the handoff conditions. Common reasons: `Only a successful, finished repair can be exported.` (attempt not successful or unfinished), `This repair needs a matching completed audit.` (task not completed or project path missing), `A fix without verified regression evidence cannot be exported.` (finding is not `verified`, e.g. only `fixed`), `Independent approval and all review checks are required.` (review not approved or a check failed), `Exactly one applied patch is required.` / `The patch does not match this repair.` (patch count or ownership), `No patch receipt. Run a new audit and repair with this version.` (older record without a receipt; never backfilled), `Patch bytes or source fingerprint do not match the stored receipt.` / `Patch content or scope does not meet the current policy.` (digest, source fingerprint or current patch policy), `Matching baseline and passing regression runs are required.` (missing same-command baseline and regression runs, e.g. a project without tests). Run a new audit and repair with this version |
| `error: max must be between 0 and 100` / `finding belongs to a different task` | `fix --max` out of range, or `--finding` does not belong to `--task` |
| `error: execution policy is not runtime-editable` / `config key must look like '<section>.<field>'` / `section '<x>' is not runtime-configurable` / `unknown setting '<key>'` / `invalid value for <key>: N validation error(s)` | `config set` accepts only fields of `audit`, `repair`, `sandbox`, `workflow`, and execution-policy fields are locked; check key spelling and value bounds |
| `error: unknown config key: <key>` | The key does not exist in the public config (e.g. a typo); lookup walks dictionary keys only and cannot index list elements |
| `error: refusing to write a symbolic link` | The target `codesentinel.yaml` of `init` is a symlink |
| `serve is loopback only` | `serve --host` is not `127.0.0.1`/`localhost`/`::1` |
| 403 `origin_denied` / WebSocket 1008 | `Host` is not localhost/loopback, `Origin` mismatches `Host`, or `Sec-Fetch-Site` is cross-site/same-site. Open `http://127.0.0.1:8765` directly; do not use a reverse proxy that rewrites Host |
| 422 `outside the configured project root` | The `path` sent to the API is outside `CODESENTINEL_PROJECTS_ROOT`; the default is the `serve` working directory |
| `error: database migration failed: …` / `database unavailable` / `cannot create database engine` | Unwritable data directory, full disk, or a wrong `database_url`; credentials in the message are masked |
| `test` returns `error` with blocked wording in `notes`; exits 1 | Blocked by the default untrusted mode; see "Test execution and trusted test mode" |
| `doctor` reports `git` as `fail` | `git` is missing from `PATH`; worktree isolation is unavailable |
| `doctor` reports `analyzers` as `warn` and overall `degraded` | `ruff` or a core rule adapter is missing (optional); `uv sync --locked --extra dev --extra treesitter` installs analyzers and Tree-sitter |
| `doctor` reports `data_dir` as `fail` / `disk` as `warn` | The data directory is not writable, or free space is below 200 MiB |
| `doctor` overall status is always `degraded` | `sandbox_network_isolation` is always `warn`; the exit code is still 0 when no check `fail`s |
| `init --json` shows `config_created: false` | A `codesentinel.yaml` already exists and was not overwritten; add `--force` to replace it |
| `--json` output is not JSON | Errors go to stderr as `error: …`; successful output is plain JSON only when piped or redirected (`test` prints JSON first and then exits 1 for non-passing results) |
| The worker runs but a task stays `pending` | The task was not created with `queue: true`, or the worker uses a different `data_dir` (the worker has no `--data-dir`; check `CODESENTINEL_DATA_DIR` and the config file) |
| A task stays `running` after a crash | A worker without `--recover` never reclaims it; recover explicitly with `--recover` or `resume` |
| `scan` shows empty `architecture.call_index.sites` and language names under `missing` | The `treesitter` extra or a grammar is missing; core analysis is unaffected |
| Web UI shows only an API error JSON | No frontend directory with `index.html` was found; build it from source with `cd frontend && npm ci && npm run build`, or install a wheel with the embedded frontend; or set `export CODESENTINEL_FRONTEND_DIR="$PWD/frontend/dist"` |
| A provider is skipped or `provider_unavailable` occurs | Check `enabled`, `api_key`, and `base_url`; 429/5xx/timeouts follow retry and circuit-breaker rules and degrade; see above and the release checklist for real-model verification status |

## References and links

- [Architecture (English)](ARCHITECTURE.md) · [架构说明（中文）](../zh/ARCHITECTURE.md)
- [Deployment: containers and CI](../DEPLOYMENT.md)
- [Release checklist](../RELEASE_CHECKLIST.md) · [Verification map](../PROGRESS.md)
- [Contributing](../../CONTRIBUTING.md) · [Security policy](../../SECURITY.md) · [Code of conduct](../../CODE_OF_CONDUCT.md) · [README](../../README.md) · [License](../../LICENSE)

## Verification status

This guide describes the public interface, not a certification. Match [CI results](https://github.com/lhsll/CodeSentinel/actions/workflows/ci.yml) to the revision being evaluated. Review the [release checklist](../RELEASE_CHECKLIST.md) for checks outside CI.
