# Changelog

Entries follow [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). CodeSentinel uses Semantic Versioning. A preview is not a production sign-off or a release to a package index.

## 0.3.0 — Preview

### Added

- Browse repair attempts with `codesentinel repairs --task ID` or a task's **Repair history**. The `brief=1` API returns newest-first pages without diffs or test logs. The existing full list keeps its order and shape.
- Inspect a saved attempt with `codesentinel patch --repair ID`. For a verified edit, the CLI, REST and Repair Center offer the same stored diff, patch and source SHA-256 values and before/after counts. CLI file creation requires a new destination outside the project. The browser pins the digest when downloading.
- Recheck the stored receipt, patch scope, review and both test runs on each download. Old records, missing evidence, failed runs and untested fixes do not qualify. Treat patches as private source, not a signed release or an automatic merge.

### Fixed

- A new on-demand repair after rollback can retry a deterministic rule within the original attempt budget. An invocation without a model stops instead of consuming another empty attempt. Retrying a failed or unresolved finding records the return to `confirmed` before `fix_planned`; an existing plan is not recorded twice.

### Upgrading

No schema, dependency or offline runner change from `0.2.5`. Stop services, back up data and upgrade together. Older records are not rewritten. [Upgrade steps](docs/en/USAGE.md#upgrading-from-025).

### 中文摘要

新增分页修复历史、已验证补丁的查看与导出。CLI、API 和网页共用同一份补丁、源文件摘要与回归记录，不自动合并。旧记录和未验证的修复仍可查看，但不能作为已验证补丁下载。修复了回滚后手动重试会跳过已有规则、无模型时空耗次数的问题，累计上限不变。重试时，失败或未解决的问题先回到已确认状态，再进入修复计划；已在计划内的不重复记账。无需迁移或更新独立测试镜像，详见 [升级步骤](docs/zh/USAGE.md#从-025-升级)。

## 0.2.5 — Preview patch

### Fixed

- Web console: API polling is single-flight, so a slow response no longer stacks one request per polling tick; an explicit reload requested while a request is in flight runs once it settles. Late responses and errors from a previous selection are discarded, including stale finding action messages and busy states in Findings. Returning to an in-flight repair keeps that finding disabled and does not duplicate the request. Persisted events in the Audit Center use `created_at`, live stream frames may use `ts`, and a missing or invalid timestamp renders as `—` instead of an invalid date.
- Discovery: UTF-8 BOM is accepted for `.gitignore`, Python shebangs and manifests. Test files are classified by whole directory segments and Go/Ruby/Java conventions (`*_test.go`, `*_spec.rb`, `*Test.java`/`*Tests.java`) instead of substring matches, so paths such as `src/latest/app.py` are not tests. `go.mod` dependencies come only from `require` directives and blocks; comments and `exclude`/`replace`/`retract` entries are ignored. Poetry caret and wildcard constraints still identify dependencies and frameworks.
- Discovery: malformed but parseable manifests keep their valid fields and record a message in `extra["parse_error"]` instead of aborting project discovery.
- Testing: unittest skipped and expected-failure tests count as skipped, unexpected successes count as failed, only the last `Ran N tests` plus `OK`/`FAILED` summary is used, and a `Ran` line without a following summary records `status: error` with a note. Node TAP/spec summaries (`#` or `ℹ`) preserve skipped, todo and cancelled counts (cancelled as errors). Incidental "no tests" text does not override actual passed, failed or error counts; an empty collection with skipped modules remains `no_tests`.
- Model output: structured JSON extraction is bounded to a nesting depth of 64; recursion or an oversized numeric literal fails as a sanitized `StructuredOutputError` without echoing the payload. The affected agent may retry once with schema repair and then degrades.

### Changed

- Upgrading from `0.2.0` requires no database migration, schema or dependency change. Stop the API and worker, back up the data directory, then update the CLI, API and worker together. Saved `0.1.0`/`0.2.0` snapshots remain readable and comparable as stored without re-auditing; newer scans can report different counts because classification was corrected. No new live model call is used for verification, and the offline test image `localhost/codesentinel-test:0.1.0` is unchanged.

### 中文摘要

修复控制台轮询重叠与慢请求、事件时间显示、旧发现操作提示串到新选择的问题；修正发现与测试归类：BOM、测试路径整段匹配、Go/Ruby/Java 测试约定、`go.mod` 只读 `require`、Poetry 版本约束、畸形清单保留有效字段并记 `parse_error`；unittest 的跳过、预期失败、非预期成功与缺失摘要不再冒充通过，Node 汇总保留跳过/todo/取消；模型 JSON 限制嵌套 64 层并安全降级。无表结构或依赖变更，未新增真实模型调用，测试镜像仍为 `0.1.0`。从 `0.2.0` 升级请停 API 与 worker、备份数据目录后一起更新；旧快照保持原样可直接读取，无需重新审计，新扫描计数可能因归类修正而变化。

## 0.2.0 — Preview

### Added

- Compare two completed audit snapshots from the same project in Reports, `codesentinel compare` or the REST API. Pin a baseline across history pages, filter four change types and inspect side-by-side evidence status. Comparisons never rebuild a missing report.
- `--fail-on-new P1` reports the comparison and exits 3 on any new P0/P1 observation. This includes candidates across all pages. Location changes count as removal plus addition; disappearance alone is not evidence of a fix.
- `report -f summary` and **Download counts only** produce a new aggregate JSON document. No project, path, identifier, source, title, date, notes or free-form metadata are included. Detailed comparisons and full reports are private.

### Changed

- Reject unknown CLI report formats rather than silently producing a full private report. Summary exports to disk require a new file. Markdown and full JSON remain available.
- Keep wide tables scrollable inside the report on phones. Extend the installed-wheel test to a second audit, CLI/REST parity, summary download and five browser widths.
- No dependency or schema change. The application image advances to `codesentinel:0.2.0`; the separate offline test image stays on its existing contract. See [upgrade instructions](README.md#compare-audits--比较审计结果).

### 中文摘要

新增同项目报告对比、跨页基线、按新增严重度设置退出码、只含计数的 JSON 导出。修复长报告在窄屏上横向溢出的问题。旧版完整快照可直接读取，无需新迁移。仍为单机单用户预览，详见 [发布验收清单](docs/RELEASE_CHECKLIST.md)。

## 0.1.0 — Source preview

### Added

- Bounded project inventory, import graph, optional six-language Tree-sitter call-site index, correctness and performance checks, quality rules, source-linked findings and reports.
- Typed orchestration, per-role provider routing, degradation, persisted stage data, task resume, a separate single-host worker, CLI, REST, WebSocket and a bundled React console.
- Single-file patch review in disposable Git worktrees, before/after test evidence, explicit failure and rollback states, a rootless test-runner contract and an isolated fixture test mode.
- Frozen Alembic migrations, SQLite support, an optional PostgreSQL driver, Docker Compose and GitHub Actions definitions. English and Chinese manuals, policy, example projects and acceptance scripts.

### Documentation privacy

- Publish a verification map instead of workstation notes. Keep raw browser receipts outside the checkout. Label redacted console screenshots and verify their digests alongside the documentation.

### Fixed during preview

- Refuse a stale patch after a target edit; preserve changes on rapid same-size rewrites, compare actual test outcomes and avoid certifying untested patches.
- Keep workflow rows in execution order, including skipped stages and repair rounds. Keep snapshots during background reload, discard old task frames and coalesce event bursts.
- Reject duplicate provider IDs. Explicit routes cannot fall through to unrelated providers; cooldowns suppress new attempts. Malformed model envelopes select only an allowed fallback. Suppress remote diagnostic bodies.

### Limitations

- One trusted operator and host. No remote deployment or arbitrary-code safety claim. Five deterministic Python edits; other languages do not have equivalent coverage.
- See [release criteria](docs/RELEASE_CHECKLIST.md) for verification scope and unresolved release gates.

## 中文摘要

本地预览构建，不是正式发布。包含审计、回归、报告、恢复与控制台。修正同尺寸改写漏识别、修复轮次重复展示和角色路由越界回退。显式空列表会关闭该角色的补全请求；模型不可用时不越过列表。公开发布前必须复核运行时隔离、真实模型、数据库兼容性与托管 CI。
