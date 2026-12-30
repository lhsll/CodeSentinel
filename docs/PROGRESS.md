# Verification map / 验证索引 · 0.3.0 preview

This page maps each area to its verification entry points. It is not a snapshot of a developer machine or a release sign-off. Run the checks against the **same revision**. Look up the corresponding [GitHub Actions run](https://github.com/lhsll/CodeSentinel/actions/workflows/ci.yml) and review the remaining [release criteria](RELEASE_CHECKLIST.md).

下表列出各阶段要检查的内容与复验入口，不代表各项已经通过。按 [贡献指南](../CONTRIBUTING.md) 准备隔离环境；同一候选版本应复核依赖关系、信任边界、回归结果和双语文档。只在公开记录中保留经过审阅的汇总结论。

| Phase | Area / 检查内容 | Entry points / 复验入口 |
| --- | --- | --- |
| 0 | Packaging, licensing and layout / 包、许可、目录结构 | `pyproject.toml`, `LICENSE`, `uv.lock`, `scripts/check_layout.py`, `tests/unit/test_core.py` |
| 1 | Language, manifest and call indexing / 语言、清单及静态调用索引 | `scripts/discovery_smoke.py`, `tests/unit/test_discovery.py`, `examples/multilang` |
| 2 | Evidence, severity and deduplication / 证据、分级与去重 | `tests/unit/test_rules.py`, `tests/unit/test_pipeline.py`, `tests/regression/test_evidence_identity.py` |
| 3 | Agent roles, routing, validation and recovery / 角色、路由、校验与恢复 | `tests/unit/test_agents.py`, `tests/unit/test_providers.py`, `tests/unit/test_workflow.py` |
| 4 | Patch scope and independent worktrees / 补丁范围及独立工作树 | `tests/regression/test_patch_contract.py`, `tests/regression/test_worktree_contract.py` |
| 5 | Regression, rollback, migrations and interruption / 回归、回滚、迁移、中断 | `tests/fault`, `tests/regression/test_migrations.py`, `scripts/worker_smoke.py` |
| 6 | CLI and JSON / 命令行接口 | `tests/integration/test_cli.py`, `tests/regression/test_cli_json_contract.py` |
| 7 | REST, events and task control / 接口、事件流与任务管理 | `tests/integration/test_api.py`, `tests/integration/test_cart.py` |
| 8 | Console, mobile layout and offline states / 控制台、移动布局及离线状态 | `frontend/src/test`, [Playwright](../frontend/e2e/README.md) |
| 9 | Coverage, failure handling and execution limits / 覆盖率、故障及执行边界 | `scripts/coverage_gate.py`, `tests/security`, `tests/unit/test_sandbox.py`, `scripts/oci_smoke.py` |
| 10 | Distribution, installation and deployment / 构建、安装与部署 | `scripts/build_wheel.py`, `frontend/scripts/installed-smoke.mjs`, [deployment](DEPLOYMENT.md), [CI](../.github/workflows/ci.yml) |

## 0.3.0 verified patch checks / 已验证补丁复验

- `tests/unit/test_handoff.py` — compare exact UTF-8 bytes and reject incomplete evidence, mixed attempts, dropped tests, stale digests, output collisions and partial writes. `tests/unit/test_repair.py` checks rollback followed by a new invocation with the remaining budget.
- `tests/integration/test_patch_delivery.py` — exercise staged, on-demand and retry paths, failure after a missing runner, old records, untested edits, manual changes, CLI/REST parity and `git apply --check` without applying.
- `frontend/src/test/repairHandoff.test.tsx` and `frontend/e2e/patch.spec.ts` — paging, stale selections, legacy states and a local download fixture whose preview deliberately differs from its bytes.
- `frontend/scripts/installed-smoke.mjs` — use an installed wheel, not mocked data. Compare the CLI export and browser download with each other and with the expected digests. Check that the original Git checkout is unchanged.
- 从自动修复与按需修复各取样；比较 CLI、API、浏览器下载原始字节。未验证或回滚的尝试不得借用后续成功记录，旧记录不回填。完整补丁与安装验收输出不得上传。

## Snapshot checks / 报告对比复验

- Run `tests/unit/test_snapshots.py` and `tests/integration/test_report_views.py` for exact site identity, pagination, exit thresholds, snapshot isolation, malformed data and counts-only projections. Review `frontend/src/test/reportComparison.test.tsx` for stale responses, filters and baseline selection.
- Run `frontend/scripts/installed-smoke.mjs` against a clean wheel. Check the second audit of the untouched original against the first worktree repair. Verify CLI/API agreement, actual downloads, narrow tables and the original Git state. `scripts/postgres_smoke.py` exercises comparison after a reopen only in the disposable CI service.
- 升级前后在同一临时数据目录对合成样例各执行一次 `audit`；旧任务仍可查看和比较、版本差异有提示、旧快照不变。只分享必要的统计数字，完整对比结果属于私有资料。

## 0.2.5 patch checks / 0.2.5 补丁复验

Run these entry points on the same revision; this section maps the checks and records no outcomes. They use local fixtures or a fake router unless otherwise stated.

- `tests/regression/test_discovery_025.py` — BOM handling in `.gitignore`, shebangs and manifests; whole-segment test paths plus Go/Ruby/Java conventions; `go.mod` `require`-only dependencies; Poetry caret/wildcard framework detection; malformed manifests keep valid fields and report `parse_error`.
- `tests/regression/test_snapshot_025.py` — stored-snapshot boundaries: old-version snapshots stay comparable with a version warning only, malformed or identity-mismatched snapshots fail closed, and `column: null` differs from `0`.
- `tests/regression/test_test_summary_025.py` — unittest skip/expected-failure/unexpected-success and missing-summary handling, Node TAP/spec summary counts, and incidental "no tests" text not overriding results.
- `tests/regression/test_structured_025.py` — model JSON depth limit 64, recursion and huge numeric literals mapped to a sanitized `StructuredOutputError`, fake-router retry then degradation. This makes no live model call.
- `frontend/src/test/useApi.test.tsx`, `frontend/src/test/eventLog.test.tsx`, `frontend/src/test/pages-states.test.tsx` — single-flight polling, queued explicit reload, stale responses and finding action messages discarded, and event times read from `created_at` or `ts`.
- Upgrade check: audit a synthetic sample in a temporary data directory before and after the update; old reports stay readable and comparable without a re-audit, while new scans may show corrected counts. Do not publish private report content. / 升级前后在临时数据目录各跑一次审计；旧报告无需重新审计即可读取和比较，新扫描计数可能因归类修正变化。

## Interpreting results / 如何理解结果

- A static call index is not a runtime trace. Text heuristics and model suggestions need supporting evidence. / 语法索引不能证明运行时调用关系；文本与模型候选必须另有证据。
- Regression must not drop tests or substitute a skipped or refused run for a pass. A verified copy is not a merge. / 不得用例数减少、跳过或拒绝执行冒充验证通过。副本验证不等于合并。
- Mock inference, live inference and model-assisted repair are separate checks. Do not send private projects to a provider for release testing. / 模拟推理、真实推理和模型辅助修复分别验收；不用私有项目做外部模型验收。
- Worktrees protect source history, not the host. Trusted sample runs do not attest to sandbox isolation. / 工作树保护原始代码，不隔离宿主机；受信样例通过不代表沙箱通过。
- External processes and Git changes are not atomic with database writes. Test recovery separately. / 外部进程和 Git 变更不与数据库构成单一事务，须单独验证恢复。
