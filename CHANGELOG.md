# Changelog

Entries follow [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). The project uses Semantic Versioning; the wheel currently carries version `0.1.0`. There is no public release or Git tag for this local preview.

## Unreleased — 0.1.0 preview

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
