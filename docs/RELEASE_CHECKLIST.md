# Release criteria / 发布验收 · 0.3.0 preview

**Hold / 暂不可正式发布。** A local pass is not a hosted CI pass. This repository is for software correctness, quality, performance and repair. Its internal protections are not a vulnerability-discovery service. The application does not certify third-party software as safe. Record a specific revision, evidence and platform for each sign-off; never infer success from an absent tool.

## Reproduce on a disposable, unprivileged Linux host

1. Use a fresh checkout, a clean user environment, non-root Git, Python 3.12/3.13, uv, Node 22+ and npm. Do not share production configuration or credentials. Only run the reviewed fixture suite. See [development](../CONTRIBUTING.md) and [browser prerequisites](../frontend/e2e/README.md).
2. Run the backend job in [CI](../.github/workflows/ci.yml) on each supported interpreter. Require the full test result, lint, formatting, type checks, structural checks and migration tests. `scripts/coverage_gate.py` uses the sum of hit statements and branches divided by the sum of all statements and branches, not rounded per-file means. Minimums: Python package 80%, `codesentinel/core` 90%, `codesentinel/repair` 95%. These are not JS coverage numbers.
3. Run `scripts/discovery_smoke.py` with the Tree-sitter extra, then `scripts/worker_smoke.py`. Require six language call sites and distinct evidence grades, a 5,100-file input truncated with a warning, and explicit recovery with the same execution and finding IDs. The worker check intentionally exits one child with status 72.
4. Run the frontend job, including TypeScript, Vitest, Vite build and Chromium desktop + mobile fixtures. Build the wheel **after** the UI. In clean virtual environments install the wheel and check dependency consistency, the CLI version and migration/worker receipts. Run `node frontend/scripts/installed-smoke.mjs /absolute/path/to/venv/bin/codesentinel /new/private/receipt` with pytest in that environment. The last argument must be a **new** directory under an existing trusted parent outside the checkout. Never upload its raw contents. This last check runs the included synthetic cart fixture **in trusted mode** against a real loopback API, not an OCI sandbox. Expect 15 stage records, live events, one failed baseline test and two passing regression tests, approved diff, downloaded report, unchanged Git HEAD/status/content and no leftover worktree. Compare the second audit of that same original with the first report. Require agreement between CLI and HTTP, a filtered change in the UI, an accessible counts-only download and no horizontal page overflow at widths 320, 360, 390, 768 and 1440.
5. Verify patch delivery in that installed run: task history without payloads, original file and diff digests, byte-identical CLI export and Chromium download, and `git apply --check` without editing the input. In the integration suite require legacy, rolled-back and untested attempts to be refused. / 下载件与 CLI 导出须逐字节一致，原件保持不变；旧记录、回滚与无测试不得交接。
6. In a host without rootless Podman, `python -I scripts/oci_smoke.py --expect-blocked` checks the refusal path only. Review the [deployment guide](DEPLOYMENT.md) before any image builds. Keep the test runtime separate from the platform container. Never enable fixture mode on other projects.

## Release blockers / 未关闭项

- [ ] Independently inspect the actual source and distribution, license notices, example data and externally visible artifacts. No outstanding-blocker attestation has been obtained. / 代码、发布物、依赖许可证及运行权限仍需独立复核。
- [ ] Verify direct-provider inference, multi-agent collaboration and model-assisted repairs on approved synthetic inputs. Neither fixtures nor a single role satisfy the full gate. / 获准后分别验收提供商直连、跨角色协作和模型修复，单个角色或模拟回包不能代替完整验收。
- [ ] Require PostgreSQL 16 fresh migration, application, reopen, recovery and upgrade tests on the release candidate. The `postgres` CI job checks fresh setup, persistence after reopen, a second audit, comparison and count projection, not production recovery or version upgrades. / CI 的全新库验证不等同于生产数据库恢复和升级验收。
- [ ] Require a real Linux Docker build, Compose health checks and rootless Podman runs. The `images` smoke test does not establish resource limits under pressure, timeout cleanup or isolation on other hosts. / 镜像、控制台、断网运行、拒绝路径与高负载下的资源限制、超时及清理均须验证。
- [ ] All jobs on a hosted clean runner at the release revision. Verify the exact SHA in [GitHub Actions](https://github.com/lhsll/CodeSentinel/actions/workflows/ci.yml). / 以待发布提交的云端运行记录为准；公开源码不等于正式发版。
- [ ] Confirm distribution ownership, dependency provenance and package availability, approve a signed release and document rollback. / 确认仓库与包名归属，单独审批推送、标签与分发。不要覆盖旧版本。

## Public materials / 公开材料

- [ ] Keep raw receipts in a new private directory outside the checkout. Review the staged file list, public text, package contents and metadata. Use only approved synthetic examples. Run `python scripts/check_layout.py` on a clean checkout and review screenshots independently. / 原始回执保存在仓库外的私有新目录；检查暂存清单、文本、包内容、元数据与图片。检查脚本不能代替人工复核。
- [ ] Share only a public revision, check name, summary and known limitations. Follow the [publication guide](../CONTRIBUTING.md#publishing-examples--发布示例). / 公开记录只包含公开版本、检查项目、摘要与限制，勿附原始报告、运行编号或开发环境信息。

## Scope / 范围

No public-facing multi-user API, distributed scheduling, automatic merge, arbitrary-project execution warranty, semantic resolution of dynamic calls, or equivalent analysis depth for every language. Firefox, Safari, macOS and Windows are not part of the Chromium CI matrix. The app supports adapters, not every optional external tool. Project-level findings from regexes and models are not automatic confirmations. Review each patch separately; a successful audit is not a clean bill of health.

详见 [验证索引](PROGRESS.md)、[中文架构](zh/ARCHITECTURE.md)、[中文使用手册](zh/USAGE.md)。正式发布前每个勾选项须关联具体提交和实测回执。不要将检查单当作已经通过的证明。
