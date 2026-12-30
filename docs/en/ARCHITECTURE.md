# Architecture

Applies to CodeSentinel `0.3.0` preview. This document reflects the current `src/` working tree;
numbers quoted are source defaults in `core/config.py`. It covers only general correctness, quality,
performance, and compatibility analysis plus the platform's own safeguards. CodeSentinel is **not**
a vulnerability scanner and provides no exploit, attack, or external probing capability.

## Purpose and runtime shape

CodeSentinel is a local, single-user audit and repair engine. It inventories a project, runs
pluggable static analysis, optionally adds model-assisted review, validates findings against the
cited source, plans and patches eligible findings in an isolated worktree, optionally runs the
project's tests in a sandbox, reviews each patch, rolls back on failure, and writes JSON + Markdown
reports. Every stage is persisted, so a run is resumable.

| Aspect | Default |
| --- | --- |
| Package / license | `codesentinel` (`src/` layout), Apache-2.0, Python >= 3.12 |
| CLI | `codesentinel` → `codesentinel.cli.main:app` |
| HTTP API | FastAPI app `codesentinel.api.app:create_app`, `127.0.0.1:8765` by default |
| Worker | `python -m codesentinel.worker [--once] [--recover]` (single host) |
| Data directory | `~/.local/share/codesentinel` (`workspaces/`, `reports/`, `logs/`, `locks/`, `plugins/`, `exports/`) |
| Database | SQLite `data_dir/codesentinel.db` (WAL, foreign keys, 5 s busy timeout); PostgreSQL via `database_url` + `postgres` extra |
| Composition root | `services.container.build_container(settings)` |

## Module dependency graph

```
frontend --HTTP / WS--> api ─┐
cli ─────────────────────────┼─> services (container, events, application services)
worker ──────────────────────┘     ├─> workflow ──> storage, discovery, analyzers, bughunter
  └─> storage (queue)              │       └─────> agents, repair, scanner
                                   ├─> reporting ──> storage / Alembic
                                   └─> plugins ────> analyzers
repair ──> agents, testing, scanner, discovery, providers, sandbox
agents ──> providers, discovery, scanner      testing ──> sandbox
bughunter / performance / quality ──> analyzers ──> scanner
discovery ──> scanner                         foundation ──> core
```

- `core` depends on nothing internal. `storage` depends only on `core` and `migrations`.
- `scanner`/`discovery` are read-only over the project. `analyzers` and rule packs (`bughunter`,
  `performance`, `quality`) build on `analyzers.rulekit`; `analyzers.engine` imports packs lazily.
- `agents` sit on `providers`, `core`, and scanner/discovery models; they never write storage.
- `repair` composes agents, testing, sandbox, and `repair.policy` gates; it never edits the project.
- `workflow` orchestrates stages and persists through `storage`; it never imports `api` or `cli`.
- `services` is the only composition layer. `api` and `cli` call services. `worker` calls
  `workflow.run` under a lease. `plugins` registers analyzers/rules through `PluginRegistry` only.
- `reporting/snapshots.py` is a read-only projection over saved report JSON and its owning task;
  comparison never rescans the project, rebuilds reports, or reads worktrees.

## Stages (deterministic 15-stage state machine)

`Stage` in `core/enums.py`, executed in `STAGE_ORDER`:

| # | Stage | What it does |
| --- | --- | --- |
| 1 | `initialize` | Orchestrator builds `PlanOutput` from profile, provider availability, `max_ai_files`, task mode |
| 2 | `project_discovery` | Bounded inventory + profile persisted on the project |
| 3 | `project_understanding` | Import graph, architecture agent summary, `CS-A001` cycle advisories |
| 4 | `static_analysis` | Enabled analyzer adapters run; per-adapter stats, crashes isolated |
| 5 | `ai_audit` | Bounded high-risk files sent to analysis agents (skipped if AI off/no provider) |
| 6 | `finding_validation` | Drafts checked against source; contradictory evidence rejected; new rows start as `detected` |
| 7 | `finding_deduplication` | Fingerprint/similarity merge, strongest evidence kept, stale rows removed |
| 8 | `severity_assessment` | Context adjustment + rationale; verified findings confirmed |
| 9 | `repair_planning` | Eligible confirmed findings marked `fix_planned` |
| 10–14 | `patch_generation`, `patch_validation`, `isolated_execution`, `regression_testing`, `independent_review` | Repair round; keys `stage#r1`, `stage#r2`, … |
| 15 | `final_reporting` | JSON + Markdown report; task marked `completed` |

- Each stage returns `StageResult(status, summary, data, error, recoverable)`; `data` is
  JSON-serialisable and persisted as the stage checkpoint. `status` values: `pending`, `running`,
  `succeeded`, `failed`, `timeout`, `recoverable`, `skipped`.
- Steps depend on the plan: `ai_audit` is skipped when AI is disabled; all repair stages are skipped
  unless the task mode is `audit_fix` and repair is enabled.
- Repair rounds repeat after `independent_review` while attempts are `failed`, `rejected`, or
  `rolled_back`, AI patches are allowed with an available provider, and round <
  `repair.max_attempts_per_finding` (3).
- Retries/timeouts: `workflow.max_stage_retries` (1) retries inside the stage; each attempt is
  bounded by `workflow.stage_timeout_s` (600). Timeout or recoverable storage errors pause the task;
  other failures mark it `failed`. On resume, persisted `running` stages reset to `pending`.

### Evidence and version identity

A failed tool is not a clean result. A tool error degrades a partial scan; if there are errors and no analyzer ran successfully the stage fails. Missing optional tools are reported as skipped. Validation initially records `detected` rows. The boolean `verified` is about evidence, not the post-repair status. Built-in regex heuristics and model proposals stay advisory. Out-of-range lines are adjusted for display only. Adjacent hits of a rule, including distinct columns on the same line, remain distinct. Consolidation retains the winning record ID. Replaying a nonempty committed validation batch reuses its IDs; lost rejection counts are `null`, not zero. Other side effects may repeat.

`validation` stores the target file byte count and SHA-256. A changed target, an old record without a digest or a mismatched replacement worktree requires a fresh audit. This does not lock other files, dependencies or the test environment. `asyncio.wait_for` provides cooperative stage timeouts; synchronous work can overrun them and relies on separate tool deadlines.

## Roles: eight roles plus the controller

`OrchestratorAgent` is the deterministic controller (`uses_model=false`): it plans stages, selects
AI target files, merges findings, and chooses the repair set (severity, non-test, non-architecture,
up to `repair.max_findings_per_run`). The other eight roles:

| Role (`AgentSpec.name`) | Model | Input → Output |
| --- | --- | --- |
| `architecture` | optional | `ArchitectureInput` (counts, cycles, layers, hubs) → risks/strengths/recommendations |
| `bug_hunter`, `compatibility`, `performance`, `quality` | optional | `AnalysisInput` (bounded file blocks + existing findings) → findings (`AI-BUG`, `AI-COMPAT`, `AI-PERF`, `AI-QUAL`) |
| `repair` | required for model patches | `RepairInput` (finding brief, file content, prior attempts) → unified diff |
| `review` | optional | `ReviewInput` (finding, diff, before/after, test status) → `approve`/`reject` + reasons; deterministic checks always run and cannot be overridden |
| `test` | none | `TestInput` (workdir, command, timeout) → `TestOutput` (status, counts, excerpt); runs through the sandbox gate only |

Agents validate input, apply timeouts/retries, validate JSON output against their Pydantic schema,
and degrade to a failed `AgentResult` with a placeholder output instead of crashing the workflow.
Model output is always a proposal: it is re-checked against source, patch gates, tests, and review.

## Queue, leases, and workers

- A task row in `audit_tasks` doubles as the queue entry. `AuditService.create(queue=True)` stores
  `config_json={"queued": true}` and does not start background work. The API `POST /api/v1/audits`
  accepts `start` and `queue`; the CLI runs tasks directly.
- The worker polls the shared database for the oldest task with `status=pending` and `queued=true`
  (with `--recover`, also `running` tasks without a live lease). It calls `WorkflowEngine.run` with
  the observed status as an expected precondition; a lost race raises `ConflictError` and the
  worker moves on. Poll interval is 1 s; `SIGINT`/`SIGTERM` stop cooperatively; `--once` exits after
  one job.
- `WorkflowEngine.run` holds a non-blocking `flock` on
  `data_dir/locks/<sha256(task_id)>` for the whole run (`core/leases.py`). The kernel releases it if
  the process dies, so a stale `running` flag cannot block recovery. Single host only: leases,
  worktrees, and reports are local paths.
- Execution is at-least-once, not exactly-once. A crash mid-stage leaves `running` state that
  `resume=True` resets; handlers re-check existing rows/worktrees before creating new ones.
- The API server and CLI may also run tasks in-process; the same lease and persisted state apply.

## Persistence

ORM tables (`storage/models.py`): `projects`, `audit_tasks`, `workflow_executions` (stage states +
checkpoints), `agent_executions`, `findings`, `finding_history`, `repair_attempts`
(`UNIQUE(finding_id, attempt_no)`), `patches`, `test_executions`, `audit_reports`,
`model_providers` (non-secret metadata only), `system_config` (`override:<section>.<field>`),
`event_log`. IDs look like `<prefix>_<unix_seconds>_<8 hex>`.

Schema is managed by Alembic revisions packaged under `codesentinel.migrations`; at start,
`Database.create_all()` upgrades to head, stamps legacy databases matching the frozen initial
schema, and refuses incompatible ones. Writes use short sessions; Git, model, file, and SQL
operations are never one transaction.

Finding statuses follow `FINDING_TRANSITIONS` (`detected → confirmed → fix_planned → fixed →
verified`, with `failed`, `unresolved`, `suppressed` branches) and every change appends
`finding_history`. Repair attempts progress `patch_generated → applied → executed → tests_passed →
succeeded | rejected | rolled_back | failed`. Events are redacted, ring-buffered, persisted, and
streamed over WebSocket; the database remains authoritative and delivery is only a wakeup.

### Report snapshots and comparison

`ReportService.compare` and `summary_export` read both saved snapshots in one SELECT through
`ReportRepository.snapshots`, joining `audit_reports` to `audit_tasks` for report ID, task ID,
project ID, task status, and `content_json`. Nothing is rescanned, rebuilt, or read from the
workspace. `by_task=True` (CLI) keys on task IDs; HTTP and the Web panel key on report IDs. A
missing report is not built on demand, and a task with more than one report is rejected for
task-keyed lookup.

`reporting/snapshots.py::Snapshot` projects only report identity (`report_id`, `task_id`, embedded
`task.id`/`task.status`, `project.id`, `tool.version`), `summary.total_findings`,
`summary.degraded`, `findings[]` (`id`, `rule_id`, `category`, `location.path`, `line`, `column`,
`severity`, `status`, `verified`, `title`), and `analyzers[]` (`name`, `ran`). Names must be
nonempty strings, counts nonnegative strict integers, `line` a strict integer ≥ 1, `column` a
strict integer ≥ 0 or null, and `verified` a strict boolean. Validation rejects mismatched task
IDs, a total that differs from the finding count, duplicate finding IDs, an identity that differs
from the stored report/task/project, or either status not `completed`; errors carry fixed messages
and never echo report content. Both sides must be `completed` snapshots of the same project from
different tasks; tool versions may differ.

Findings are matched on the exact tuple `(rule_id, category, path, line, column)`; a null column is
distinct from column 0, and duplicate keys inside one snapshot raise a conflict. `added` means
present only in the target, `removed` only in the baseline, `changed` means severity, status, or
the evidence boolean `verified` differs, and `unchanged` means all three agree; `title` is not
compared. Moving a location therefore yields one removal and one addition, and a removal is not
proof of a fix. Changes are ordered by kind (`added`, `changed`, `removed`, `unchanged`), severity
rank, path, line, column (null as -1), rule ID, and category. Warnings are fixed strings derived
from metadata: exact locations and movement always, plus degraded reports, differing tool
versions, differing sets of analyzers that ran, and any skipped analyzer or empty analyzer
inventory.

`counts` (added, changed, removed, unchanged) and `added_by_severity` (fixed P0–P4 keys) always
cover the entire comparison; `kind`, `page`, and `page_size` (1–100) only slice `items`, `total`,
and `pages`. `exceeds_threshold` checks `added_by_severity` for any severity rank at or below the
threshold, so CLI `--fail-on-new` sees every added observation in the whole comparison, including
unconfirmed or model-proposed candidates, independent of filter and page; severity-only changes
are `changed` and never count as new. Exit code 3 is a gate signal, not a certification.

`Snapshot.counts_only()` constructs a new object with fixed keys: `total_findings`,
`by_severity` (P0–P4), `by_status` (all `FindingStatus` values), `evidence_matched` (count of
`verified` true), `degraded_reports` (0 or 1), `analyzers_run`, and `analyzers_skipped`. Keys come
from enums, not report strings, and no code, paths, finding IDs, titles, task IDs, or report IDs
appear in it. It describes a single completed snapshot and never builds one. `evidence_matched` is
the evidence flag, not repair verification. `ReportService.export` adds `format=summary` with media
type `application/json` and fixed filename `codesentinel-summary.json`; CLI `report -f summary`
prints the same object and, with `-o`, creates a new file only. Comparison and summary reads are
read-only; comparison items (finding IDs, titles, paths, rule IDs, statuses, severities) remain
private report data. Errors are 404 for missing reports, 409 for same-task, cross-project,
non-completed, inconsistent, ambiguous, or multi-report-per-task cases, and 422 for invalid kind,
paging, or identifiers.

## Extension contracts

- **Stage modules.** `StageHandlers` mixes `EvidenceSteps(AnalysisSteps)`, `ExecutionSteps`, and
  `ReviewSteps`, dispatching `handle(stage, key)` to `_stage_<stage.value>` on `StageBase` helpers.
  Stage keys are `<stage>` or `<stage>#r<n>`. Splitting files must keep `StageResult`, checkpoint
  JSON, and failure classification; only `WorkflowEngine.run/resume`, persisted state, and services
  are public.
- **Analyzers.** Subclass `AnalyzerAdapter` (`name` unique, `tool`, `languages`, `requires_binary`,
  `optional`, `analyze(ctx) -> list[FindingDraft]`); never mutate the project; exceptions are caught
  into `AnalyzerStats.error`. Built-ins: `rules` (packs `bughunter` incl. literals, `performance`,
  `quality`), optional `ruff`, optional `mypy`.
- **Rules.** `Rule` subclasses yield `RuleHit`s from a `RuleMeta` (ID `CS-B…/CS-L…/CS-Q…/CS-P…`,
  category, severity, languages, confidence, validation method, tags). Pattern hits whose snippet no
  longer matches become unverified. Deterministic single-file fixes live in
  `repair.strategies.STRATEGIES` by rule ID. The workflow tries them in round 1; a new on-demand
  invocation may retry the rule on its first attempt, never resetting the per-finding budget.
- **Verified patch handoff.** Both paths record the attempted diff's UTF-8 digest, source digest and
  attempt ID via `repair.receipt`. `RepairService` uses `services.handoff` to check these against
  one completed audit, approved single-file edit and matching baseline/regression records. No test,
  no verified download. The projection is read-only; legacy data is never backfilled. This assumes
  a trusted local database, not a signature or a check of the user's current project.
- **Repair policy.** `repair/policy.py` centralises `eligible` (plain relative source path, allowed
  extensions, non-test, not `setup.py`/`build.rs`), `patch_allowed` (single-file `---/+++` diff, valid
  hunk lines only, ≤ line limit, no NUL, redaction-stable, ≤ 256 000 chars), and `compare_tests`.
  Patches apply only inside a detached Git worktree or shadow copy (≤ 300 MiB), with rollback on
  rejection/failure.
- **Providers.** Implement `ModelProvider.complete()` and raise `ProviderError` subclasses;
  `ProviderRouter` handles role routing, per-provider retries, fallback, and a 3-failure / 60 s
  circuit breaker. API keys come from env expansion and stay out of the database.
- **Plugins.** Subdirectories of `plugins.dirs` and `data_dir/plugins` containing `plugin.py`, plus
  entry-point group `codesentinel.plugins`. `register(registry)` may call `register_analyzer` or
  `register_rule` (pack `plugin:<name>`); load errors are recorded redacted. Plugins run in-process
  with server-user privileges — there is no plugin sandbox.

## Interfaces

- **CLI:** `init`, `scan`, `audit`, `fix`, `repairs`, `patch`, `test`, `report`, `compare`, `status`, `resume`,
  `config get|set`, `doctor`, `serve`, `version`; global `--json`, `--config`, `--data-dir`,
  `--verbose`.
- **API base `/api/v1`:** `health`, `doctor`, `config`, `providers`, `plugins`, `projects`,
  `audits` (`/resume`, `/findings`, `/agents`, `/workflow`, `/report`, `/events`), `findings`
  (`/suppress`, `/repair`), `repairs` (`?brief=1`, `/{repair_id}/patch?sha256=…`), `reports` (`/{report_id}/compare`,
  `/export?format=summary`), `events`, WebSocket `/api/v1/ws/tasks/{task_id}`,
  `/docs`, `/api/v1/openapi.json`. Errors: `{"error": {"code", "message", "details"}}`.
- **Outputs:** reports under `data_dir/reports/<task_id>.json|.md`, sandbox audit log
  `data_dir/logs/sandbox_audit.jsonl`, worktrees under `data_dir/workspaces/`. Comparison and
  `summary` exports do not regenerate reports or modify audit rows. Normal application startup
  can still initialize directories and migrate the database. `report -f summary -o FILE` requires a new file.

## Platform safeguards and limits

- **Loopback same-origin console.** `serve` refuses any bind host other than loopback. Every HTTP
  request and WebSocket checks `Host` against `localhost`/`127.0.0.1`/`[::1]`/`testserver`, requires
  `Origin` (if sent) to match that host, and rejects `Sec-Fetch-Site` `cross-site`/`same-site`;
  otherwise 403 `origin_denied` (WebSocket close 1008). Responses add CSP (except `/docs`), `X-Frame-Options: DENY`,
  `nosniff`, `no-referrer`, `Cache-Control: no-store`. API-supplied project/audit paths must stay
  under `CODESENTINEL_PROJECTS_ROOT` (default `.`). There is no multi-user authentication; this is a
  single-operator local authority.
- **Tests blocked by default.** Untrusted execution goes to `sandbox/oci.py`: offline rootless
  Podman with a pre-provisioned local pytest image, no network, read-only root, dropped
  capabilities, non-root uid, bounded input archive (skips `.env*`, `*.pem`, `*.key`, symlinks),
  output cap. It runs only the exact command `["python3", "-m", "pytest", "-q"]` with network
  disallowed. Any unmet precondition (no Podman, root, network requested, other command) returns
  exit 126, `killed_reason="blocked"`, test status `error` — never `passed`.
- **Trusted test mode only.** Setting `CODESENTINEL_TRUSTED_FIXTURES=1` as a non-root user selects
  the in-process restricted runner instead (CPU/memory/file/fd limits, sanitised env, credential-like
  env overrides refused, protected cwd refused, netns or proxy blackhole). It is explicitly not an
  isolation boundary; `doctor` says so. The built-in test route uses this gate. Host tools and
  in-process plugins do not run in the test sandbox.
- **Redaction and provenance.** Configured secrets and pattern matches are redacted in logs,
  events, errors, and reports; model proposals are marked `model_proposed`, checked against source,
  and never severity-upranked. Prompts wrap project text in untrusted-data delimiters.
- **Bounds.** Inventory 5 000 files / 1 MB per file; AI 12 files, 16 000 chars each, 60 prior
  findings; repair 3 rounds, 5 findings per run, `P3` or higher, 200 changed lines; shadow copy
  300 MiB; sandbox 180 CPU s, 1024 MB, 128 MB file, 300 s, 200 000 bytes output.
- **Known limits.** Python-centric AST depth; static import graph; heuristic test-output parsing;
  SQLite/single-host concurrency; at-least-once recovery; plugins and the trusted test runner are
  unsandboxed. Check [the release criteria](../RELEASE_CHECKLIST.md) separately for provider
  inference, database recovery and container isolation. CI results apply to a specific revision.
