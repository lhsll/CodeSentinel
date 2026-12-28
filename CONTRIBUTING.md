# Contributing to CodeSentinel / 参与 CodeSentinel 开发

This guide explains how to set up a checkout, what changes must satisfy, and the boundaries kept in this repository. Security issues follow [SECURITY.md](SECURITY.md), not the public issue tracker. Community expectations are in [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md). Verification steps and release requirements are listed in [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md).

本文说明如何搭建开发环境、改动需要满足什么要求，以及本仓库坚持的边界。安全类问题按 [SECURITY.md](SECURITY.md) 私下报告，不要走公开 issue。社区行为准则见 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。验证与发布要求见 [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md)。

## Scope / 项目范围

CodeSentinel analyses ordinary software correctness, quality, performance, and compatibility, and protects its own execution boundary (loopback-only local service, sandbox gate, secret redaction, isolated patches). It does **not** perform vulnerability discovery and is **not** a vulnerability scanner. Contributions that add exploit generation, attack tooling, vulnerability hunting, or scanning against third-party systems without authorisation are out of scope.

CodeSentinel 只做普通软件的正确性、质量、性能与兼容性分析，并保护平台自身的运行边界（仅回环的本地服务、沙箱闸门、密钥脱敏、隔离补丁）。它**不做漏洞发现**，**不是**漏洞扫描器。用于漏洞利用、攻击、漏洞挖掘或未授权探测第三方的功能不在接收范围。

## Prerequisites / 前置条件

- Python 3.12 or newer (`requires-python = ">=3.12"`); dependencies are managed by `uv` and pinned in `uv.lock`.
- `git` on `PATH` for worktree isolation and project Git-state detection.
- Node.js and npm to build the Web frontend from source; `frontend/package.json` and `frontend/package-lock.json` pin the frontend toolchain.
- Optional: `ruff` and `mypy` via the `dev` extra; Tree-sitter grammars via the `treesitter` extra (optional runtime dependency for call-site indexing); `psycopg[binary]` via the `postgres` extra.
- Optional: offline rootless `podman` and the local image `localhost/codesentinel-test:0.1.0` for testing the untrusted test path (see `sandbox/Containerfile`).

- Python 3.12 及以上（`requires-python = ">=3.12"`），依赖由 `uv` 管理并以 `uv.lock` 锁定。
- `git` 需在 `PATH` 中，用于 worktree 隔离和项目 Git 状态检测。
- 从源码构建 Web 前端需要 Node.js 与 npm；`frontend/package.json` 和 `frontend/package-lock.json` 锁定前端工具链。
- 可选：`dev` extra 提供 `ruff`、`mypy`；`treesitter` extra 提供 Tree-sitter 语法包（调用点索引的可选依赖）；`postgres` extra 提供 `psycopg[binary]`。
- 可选：offline rootless `podman` 与本地镜像 `localhost/codesentinel-test:0.1.0`，用于验证未受信测试路径（见 `sandbox/Containerfile`）。

## Set up a checkout / 搭建开发环境

```bash
uv sync --locked --extra dev --extra treesitter
# add --extra postgres when working on PostgreSQL paths
cd frontend && npm ci && npm run build && cd ..
uv run codesentinel --version
```

- The Python environment works without extras for core CLI/API development; the frontend build (`tsc -b && vite build` into `frontend/dist`) is needed to run the Web console from source.
- `frontend/dist/` and the repository-root `dist/` are build outputs and are gitignored; do not commit them. The wheel build script `scripts/build_wheel.py` copies the built frontend into `codesentinel/web` inside the wheel. To check packaging locally:

```bash
cd frontend && npm ci && npm run build && cd ..
python3 scripts/build_wheel.py --output dist
```

`scripts/build_wheel.py` requires `uv` on `PATH`, verifies the embedded assets and Alembic migration, and prints the wheel's SHA-256. See [docs/zh/USAGE.md](docs/zh/USAGE.md) and [docs/en/USAGE.md](docs/en/USAGE.md) for end-user installation instructions.

- Python 环境不加 extra 也能开发核心 CLI/API；从源码运行 Web 控制台需要先构建前端（`tsc -b && vite build`，产物在 `frontend/dist`）。
- `frontend/dist/` 与仓库根目录的 `dist/` 是构建产物，已被 gitignore，不要提交。wheel 构建脚本 `scripts/build_wheel.py` 会把构建好的前端复制到 wheel 内的 `codesentinel/web`。本地核对打包：

```bash
cd frontend && npm ci && npm run build && cd ..
python3 scripts/build_wheel.py --output dist
```

`scripts/build_wheel.py` 需要 `uv` 在 `PATH` 中，并校验内嵌资源与 Alembic 迁移，成功后打印 wheel 的 SHA-256。面向用户的安装说明见 [docs/zh/USAGE.md](docs/zh/USAGE.md) 与 [docs/en/USAGE.md](docs/en/USAGE.md)。

## Repository layout / 代码结构

- `src/codesentinel/cli/` — Typer CLI; thin layer over services (`main.py`, `context.py`, `render.py`).
- `src/codesentinel/api/` — FastAPI app, REST/WebSocket routes, loopback/Host/Origin access checks, frontend lookup and SPA fallback.
- `src/codesentinel/services/` — persistence/orchestration services (`container.py` is the composition root).
- `src/codesentinel/workflow/` — deterministic 15-stage workflow engine and stage handlers.
- `src/codesentinel/discovery/`, `scanner/` — bounded project inventory, language/manifest detection, architecture map, optional Tree-sitter call index.
- `src/codesentinel/analyzers/`, `bughunter/`, `performance/`, `quality/` — built-in rule packs and optional ruff/mypy adapters.
- `src/codesentinel/agents/`, `providers/` — model-assisted proposals, provider routing/retry/circuit breaking and structured-output validation.
- `src/codesentinel/repair/` — single-file deterministic/model patches, policy, isolated worktrees/shadow copies, rollback.
- `src/codesentinel/sandbox/`, `testing/` — execution gate, OCI Podman backend, restricted trusted runner, test-output parsing.
- `src/codesentinel/storage/`, `migrations/`, `reporting/` — SQLAlchemy models, Alembic revisions (packaged in the wheel), JSON/Markdown reports.
- `frontend/` — React/Vite Web console; `scripts/build_wheel.py` embeds its build output into the wheel.
- `tests/` — `unit`, `regression`, `fault`, `security`, `integration`; `examples/` — controlled sample projects; `docs/` — Chinese/English manuals and deployment notes.

## Tests and checks / 测试与检查

```bash
uv sync --locked --extra dev --extra treesitter
.venv/bin/python -m pytest tests/unit/test_core.py
.venv/bin/python -m pytest --cov=codesentinel --cov-branch --cov-report=json
.venv/bin/python scripts/coverage_gate.py coverage.json
.venv/bin/ruff check src tests scripts
.venv/bin/ruff format --check src tests scripts
.venv/bin/mypy
.venv/bin/python -IB scripts/discovery_smoke.py
.venv/bin/python -IB scripts/worker_smoke.py
.venv/bin/python -IB scripts/check_layout.py
.venv/bin/python -IB scripts/check_deployment.py
(cd frontend && npm run typecheck && npm test && npm run build)
```

- Markers `slow`, `e2e`, `fault`, `security` are declared in `pyproject.toml`; pytest runs with `--strict-markers`.
- Tests must use the bundled `examples/` fixtures, temporary SQLite files, and the fake model transport in `tests/fake_llm.py`; never use real provider credentials or remote services.
- Real browser, container, PostgreSQL, and real-model checks are separate verification items; follow [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md) and publish reviewed summaries only.

- 标记 `slow`、`e2e`、`fault`、`security` 在 `pyproject.toml` 中声明；pytest 启用 `--strict-markers`。
- 测试只能使用仓库内的 `examples/` 样例、临时 SQLite 文件和 `tests/fake_llm.py` 的模型替身，不得使用真实模型凭据或远端服务。
- 真实浏览器、容器、PostgreSQL 与真实模型检查属于独立验证项；遵循 [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md)，仅公开核准的摘要。

## Rules that keep the project safe / 安全与边界规则

- **Never run an untrusted project's tests or build scripts without isolation.** Unit/integration tests use controlled fixtures only. Untrusted test execution goes through the Podman OCI gate and only accepts the exact `["python3", "-m", "pytest", "-q"]` command; other commands are blocked. `CODESENTINEL_TRUSTED_FIXTURES=1` is an in-process restricted mode for trusted fixtures only and is **not** an isolation boundary — never enable it for untrusted code.
- **Never load a scanned project's configuration as CodeSentinel's own configuration.** Control-plane settings are discovered only from `--config`, `CODESENTINEL_CONFIG`, and `~/.config/codesentinel/config.yaml` (plus defaults/environment). A scanned project's `codesentinel.yaml` is data, not control-plane config; pass `--config` explicitly from a trusted directory when needed.
- **Never commit secrets or real credentials**, including `.env` files, provider keys, or captured logs with tokens. Redaction is a safety net, not a guarantee; keep secrets in environment variables and use `${VAR}` references in config.
- **Do not expand scope into vulnerability research.** New rules and analyzers must stay at the level of general correctness, quality, performance, and compatibility evidence; do not add exploit construction, attack tooling, or attack guidance.
- **Do not weaken access controls.** The server is loopback-only and checks `Host`, `Origin`, and `Sec-Fetch-Site`; execution-policy settings (`sandbox.allow_network`, `sandbox.allowed_env`, `sandbox.require_network_isolation`, `repair.require_review`, `repair.allow_ai_patches`, `repair.run_tests`) are deliberately not runtime-editable.

- **不要在无隔离的本机运行不可信项目的测试或构建脚本。** 单元/集成测试只用受控样例。未受信测试执行走 Podman OCI 闸门，只接受精确命令 `["python3", "-m", "pytest", "-q"]`，其他命令一律阻止。`CODESENTINEL_TRUSTED_FIXTURES=1` 是仅用于受信夹具的进程内受限模式，**不是**隔离边界，绝不要对不可信代码启用。
- **不要把被扫描项目的配置当作平台控制面配置加载。** 控制面配置只从 `--config`、`CODESENTINEL_CONFIG`、`~/.config/codesentinel/config.yaml`（以及默认值/环境变量）查找。被扫描项目里的 `codesentinel.yaml` 是数据，不是控制面配置；需要时在可信目录中显式传 `--config`。
- **不要提交任何密钥或真实凭据**，包括 `.env`、provider key 与带令牌的日志；脱敏只是兜底，不是保密保证。密钥放环境变量，配置文件只写 `${VAR}` 引用。
- **不要把范围扩成漏洞研究。** 新规则与分析器应停留在普通正确性、质量、性能、兼容性证据层面，不编写利用步骤、攻击工具或攻击指引。
- **不要削弱访问控制。** 服务只监听回环并校验 `Host`、`Origin`、`Sec-Fetch-Site`；执行策略字段（`sandbox.allow_network`、`sandbox.allowed_env`、`sandbox.require_network_isolation`、`repair.require_review`、`repair.allow_ai_patches`、`repair.run_tests`）被有意设计为不可在运行时修改。

## Publishing examples / 发布示例

Treat installed-wheel receipts as private. Use a **new directory outside this checkout** with a restrictive umask. Do not attach the raw folder to an issue, release or CI artifact. For documentation, use the synthetic example only. Remove paths, IDs, timestamps, timings and raw events with opaque pixel replacements or cropping. Keep the actual diff, verdict and counts. Flatten the image, strip metadata and inspect the result visually and with local OCR. Label the edits.

After review, calculate the SHA-256 of the final PNG, update the approved entries in `scripts/check_layout.py` and run `python scripts/check_layout.py`. Review the image and the digest change together. The check detects drift and selected local traces in public text. It cannot read a screenshot, prove anonymity or erase Git history.

安装验收目录含私有回执，必须在仓库外新建并限制权限，勿将原件附到 issue、发行包或 CI 产物。文档只用仓库自带的合成样例。用不透明像素覆盖或裁切去除路径、编号、时间、耗时和原始事件；不要用模糊或可移除的覆盖层。保留真实补丁、结论和计数，合并图层、去掉元数据，经目视与本地 OCR 复核后说明改动。复核通过再计算最终 PNG 的 SHA-256，连同图片一起审阅并更新 `scripts/check_layout.py` 中的清单，执行 `python scripts/check_layout.py`。检查只识别图片变动和部分文本痕迹，不会读取图片文字、保证匿名或清除 Git 历史。

## Changing specific areas / 修改不同区域的要求

**Workflow stages.** The public contract is `WorkflowEngine.run` / `resume`, the stage key format (`<stage>` or `<stage>#r<round>`), persisted `stage_states` and JSON-serialisable `checkpoints`, and `StageResult` (`status`, `summary`, `data`, `error`, `recoverable`). Handler files may be split or reorganised; external code must not import private handlers. A stage that can fail transiently must return `StageStatus.TIMEOUT`/`RECOVERABLE` (or `recoverable=True`) so the task pauses instead of failing. Repair stages run only in `audit_fix` mode when repair is enabled. See `docs/zh/ARCHITECTURE.md` and `docs/en/ARCHITECTURE.md`.

**Plugins and analyzers.** Register through `PluginRegistry.register_analyzer` / `register_rule`; analyzer adapters must not modify the project and must return `FindingDraft`s. Rule IDs use a pack prefix (`CS-B`, `CS-L`, `CS-Q`, `CS-P`, `CS-A`). Built-in packs are loaded by `load_rule_packs()` as `bughunter` (bug rules plus literal rules), `performance`, and `quality`; a plugin rule pack registers under `plugin:<name>` (or `plugin:<name>:<pack>`). Keep plugin loading failures isolated (recorded in `PluginInfo.error`).

**Static rules.** Prefer `RuleMeta` + a `Rule` subclass in the appropriate pack; give every rule a deterministic check, a remediation string, and a `validation_method` that matches how the hit was produced. Rules whose snippet is pattern-based are treated as unverified when the snippet no longer matches the cited line.

**Repair and patch handling.** Deterministic strategies live in `repair/strategies.py` keyed by rule ID and only run in round 1. Patches are single-file unified diffs applied with `git apply` inside an isolated worktree or shadow copy; review must remain able to reject a patch and rollback must discard worktree changes. Never widen automatic repair to test files or multi-file patches. On-demand repair requires a completed audit and a statically confirmed finding; model-proposed findings are excluded.

**Storage and schema.** SQLAlchemy models live in `storage/models.py`; use an Alembic revision for any persistent schema change (`migrations/versions/`), keep SQLite and PostgreSQL compatibility, and do not store secrets in the database (`model_providers` holds non-secret metadata only). Migrations are packaged in the wheel and run automatically when the container is built.

**Configuration.** New settings belong in `core/config.py` with defaults and validation. Only `audit`, `repair`, `sandbox`, `workflow` sections are runtime-tunable through `codesentinel config set`; if you add a runtime-tunable field, update `ConfigService` and the doctor checks together, and keep execution-policy fields locked.

**Frontend, API, CLI and packaging.** CLI and API are thin layers over `services`; services own persistence and orchestration. Do not call `WorkflowEngine` internals from a route. Error responses use the `CodeSentinelError` hierarchy so the API keeps its documented error shape. Keep the frontend's `/api/v1` client in sync with backend schemas, keep the server loopback/Host/Origin checks intact, and keep `scripts/build_wheel.py` embedding `frontend/dist` into `codesentinel/web` when packaging changes. `CODESENTINEL_FRONTEND_DIR` remains an explicit override for source or custom builds.

**Docs and tests together.** Any change to behaviour, configuration, plugin contract, or CLI/API shape updates the corresponding Chinese and English document in the same PR (`docs/zh/USAGE.md`, `docs/en/USAGE.md`, architecture docs, or `CONTRIBUTING.md`). Bug fixes add a regression test under `tests/regression/`; apply the checks in `docs/RELEASE_CHECKLIST.md` instead of claiming unexecuted checks in manuals.

## Pull requests and issues / 提交与讨论

- Open an issue first for large or cross-cutting changes; small fixes can go straight to a PR.
- One PR, one problem. Keep refactors separate from behaviour changes.
- Fill in the PR template, including how you tested and any compatibility impact.
- Do not include generated artifacts (caches, virtual environments, build output, `frontend/dist`, `dist/`, or `node_modules`).
- No response-time or acceptance promise is implied by opening an issue or PR; maintainers review on a best-effort basis.

- 大改动或跨模块改动请先开 issue；小修正可直接提 PR。
- 一个 PR 只解决一个问题，重构与行为变化分开。
- 按 PR 模板填写测试方式与兼容性影响。
- 不要提交缓存、虚拟环境、构建产物、`frontend/dist`、`dist/` 或 `node_modules`。
- issue 与 PR 不附带响应时限或接受承诺，维护者按尽力而为的原则处理。

## License / 许可

By contributing you agree that your contribution is licensed under Apache-2.0, the license of this repository (`LICENSE`).

提交贡献即表示同意以本仓库的 Apache-2.0 许可证（见 `LICENSE`）发布你的贡献。
