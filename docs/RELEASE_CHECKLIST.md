# Release criteria / 发布验收 · 0.1.0 preview

**Hold / 暂不可正式发布。** A local pass is not a hosted CI pass. This repository is for software correctness, quality, performance and repair. Its internal protections are not a vulnerability-discovery service. The application does not certify third-party software as safe. Record a specific revision, evidence and platform for each sign-off; never infer success from an absent tool.

## Reproduce on a disposable, unprivileged Linux host

1. Use a fresh checkout, a clean user environment, non-root Git, Python 3.12/3.13, uv, Node 22+ and npm. Do not share production configuration or credentials. Only run the reviewed fixture suite. See [development](../CONTRIBUTING.md) and [browser prerequisites](../frontend/e2e/README.md).
2. Run the backend job in [CI](../.github/workflows/ci.yml) on each supported interpreter. Require the full test result, lint, formatting, type checks, structural checks and migration tests. `scripts/coverage_gate.py` uses the sum of hit statements and branches divided by the sum of all statements and branches, not rounded per-file means. Minimums: Python package 80%, `codesentinel/core` 90%, `codesentinel/repair` 95%. These are not JS coverage numbers.
3. Run `scripts/discovery_smoke.py` with the Tree-sitter extra, then `scripts/worker_smoke.py`. Require six language call sites and distinct evidence grades, a 5,100-file input truncated with a warning, and explicit recovery with the same execution and finding IDs. The worker check intentionally exits one child with status 72.
4. Run the frontend job, including TypeScript, Vitest, Vite build and Chromium desktop + mobile fixtures. Build the wheel **after** the UI. In clean virtual environments install the wheel and check dependency consistency, the CLI version and migration/worker receipts. Run `node frontend/scripts/installed-smoke.mjs /absolute/path/to/venv/bin/codesentinel /new/receipt/dir` with pytest installed there. This last check runs the included synthetic cart fixture **in trusted mode** against a real loopback API, not an OCI sandbox. Expect 15 stage records, live events, one failed baseline test and two passing regression tests, approved diff, downloaded report, unchanged Git HEAD/status/content and no leftover worktree.
5. In a host without rootless Podman, `python -I scripts/oci_smoke.py --expect-blocked` checks the refusal path only. Review the [deployment guide](DEPLOYMENT.md) before any image builds. Keep the test runtime separate from the platform container. Never enable fixture mode on other projects.

## Release blockers / 未关闭项

- [ ] Independently inspect the actual source and distribution, license notices, example data and externally visible artifacts. No outstanding-blocker attestation has been obtained. / 代码、发布物、依赖许可证及运行权限仍需独立复核。
- [ ] Verify opt-in direct-provider inference and model-assisted repairs on intended endpoints. A separately authorized quality-agent call via a temporary transport succeeded after an earlier HTTP 429 on a different route. See [local evidence](PROGRESS.md); neither this single role nor HTTP fixtures satisfy the full gate. / 临时通道单角色真实推理已通过；其余正式链路仍待独立验收。
- [ ] Require PostgreSQL 16 fresh migration, application, reopen, recovery and upgrade tests on the release candidate. The `postgres` CI job checks fresh setup, a completed audit and persisted results after reopen, not production recovery or version upgrades. / CI 的全新库验证不等同于生产数据库恢复和升级验收。
- [ ] Require real Linux Docker build/Compose health and rootless Podman runs including cleanup, isolation, quota, timeout and rejection checks. [Hosted smoke on `7f041da`](https://github.com/lhsll/CodeSentinel/actions/runs/52296314744/job/161731882385) passed for the image, loopback console, isolated sample and rejection path. It does not prove resource enforcement under pressure. / 镜像、控制台及无网络沙箱样例已实测，资源耗尽、超时与回收仍需专项验证。
- [ ] All jobs on a hosted clean runner at the release revision. Verify the exact SHA in [GitHub Actions](https://github.com/lhsll/CodeSentinel/actions/workflows/ci.yml). / 以待发布提交的云端运行记录为准；公开源码不等于正式发版。
- [ ] Confirm distribution ownership, dependency provenance and package availability, approve a signed release and document rollback. / 确认仓库与包名归属，单独审批推送、标签与分发。不要覆盖旧版本。

## Scope / 范围

No public-facing multi-user API, distributed scheduling, automatic merge, arbitrary-project execution warranty, semantic resolution of dynamic calls, or equivalent analysis depth for every language. Firefox, Safari, macOS and Windows are not part of the local browser matrix. The app supports adapters, not every optional external tool. Project-level findings from regexes and models are not automatic confirmations. Review each patch separately; a successful audit is not a clean bill of health.

详见 [阶段账本](PROGRESS.md)、[中文架构](zh/ARCHITECTURE.md)、[中文使用手册](zh/USAGE.md)。正式发布前每个勾选项须关联具体提交和实测回执。不要将检查单当作已经通过的证明。
