# Changelog

Entries follow [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). CodeSentinel uses Semantic Versioning. A preview is not a production sign-off or a release to a package index.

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
