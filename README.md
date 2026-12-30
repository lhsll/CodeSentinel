# CodeSentinel

**Autonomous AI Code Auditor & Repair Engine** · `0.3.0` local preview · [中文快速上手](#中文快速上手) · [Release criteria](docs/RELEASE_CHECKLIST.md)

CodeSentinel turns an ordinary software defect into a reviewable change. It records the source evidence, proposed diff, before/after tests and review separately. A completed audit does **not** mean all findings were repaired. No merge, push or in-place fix is performed.

[User guide](docs/en/USAGE.md) · [Architecture](docs/en/ARCHITECTURE.md) · [中文手册](docs/zh/USAGE.md) · [架构](docs/zh/ARCHITECTURE.md) · [Limits](SECURITY.md) · [Changelog](CHANGELOG.md)

## Try it locally

Use Linux as a regular user with Git, Python 3.12 or 3.13, uv and, for source builds of the console, Node 22+ and npm. No model account is required. See [CI runs](https://github.com/lhsll/CodeSentinel/actions/workflows/ci.yml) for the result at each revision. Public source is not a signed release.

```sh
umask 077
git clone https://github.com/lhsll/CodeSentinel.git
cd CodeSentinel
uv sync --locked --extra dev --extra treesitter
(cd frontend && npm ci && npm run build)
. .venv/bin/activate
codesentinel doctor
codesentinel scan examples/multilang --json
codesentinel audit examples/cart --json
CODESENTINEL_PROJECTS_ROOT="$PWD/examples" codesentinel serve
```

Open `http://127.0.0.1:8765/` and start an audit of `cart`. REST/OpenAPI: `/docs` and `/api/v1/openapi.json`. Live events: `/api/v1/ws/tasks/{task_id}`. The CLI and HTTP routes share application services, not separate implementations. They must point to the same data directory to share tasks. Start `python -m codesentinel.worker` separately for API jobs submitted with `queue: true`; use `--once --recover` for explicit recovery of an interrupted job. Only a single trusted host is supported.

```sh
# In another terminal, activate the same environment and use the returned task.id
. .venv/bin/activate
codesentinel status "$TASK_ID"
codesentinel fix --task "$TASK_ID"             # plan only
codesentinel fix --task "$TASK_ID" --auto      # gated worktree attempt
codesentinel test --task "$TASK_ID"
codesentinel report --task "$TASK_ID" -f json -o report.json
# For interrupted tasks only: codesentinel resume "$TASK_ID"
```

**Wheel with the web app:** after building `frontend/dist`, run `python scripts/build_wheel.py`. In a new virtual environment install the resulting file with `python -m pip install ./dist/codesentinel-0.3.0-py3-none-any.whl`. The bundled wheel needs neither Node nor a checkout at runtime. Installing directly from source without the Vite step is sufficient for CLI/API only. No public package registry release is implied.

## Verified patches in 0.3.0 / 导出已验证的补丁

After a repair, open **Audit Center → Repair history**. Select the attempt, compare the test counts and review its diff. **Download verified patch** appears only when the stored single-file change matches its receipt and has passing regression evidence and independent approval. A failed or untested edit stays visible for review but cannot be exported as verified.

```sh
codesentinel repairs --task "$TASK_ID" --json
# Set REPAIR_ID to an attempt's id (not the finding id).
codesentinel patch --repair "$REPAIR_ID" --json
# Set PATCH_SHA to the returned sha256 when available is true.
codesentinel patch --repair "$REPAIR_ID" --sha256 "$PATCH_SHA" -o "$HOME/cart.patch"
```

Choose a new file in a private directory outside the project. The patch contains source code. `sha256` identifies the diff; compare `source_sha256` with the target file in a separate checkout before use. A receipt checks consistency in the local database, not authorship or the state of your current checkout. Downloading does not apply or merge the patch.

从任务页打开 **Repair history**，选择一次修复，核对前后测试与差异。只有审查通过、回归通过、补丁与记录一致时才可下载。`sha256` 是补丁摘要，`source_sha256` 是审计时的源文件摘要。导出不会改写项目，也不会检查今天的源码是否已变化；请在独立副本核对后再决定是否采用。补丁含源码，请私密保存。

### Upgrading from 0.2.5 / 从 0.2.5 升级

Stop the API and worker, back up the data directory and update CLI, API and worker together. No schema or dependency change. Older reports and repair previews remain readable. Old attempts have no receipt; run a fresh audit and repair for a verified download. [Upgrade notes](docs/en/USAGE.md#upgrading-from-025) · [Verification map](docs/PROGRESS.md)

先停 API 和 worker，备份数据目录，再一起更新 CLI、API 和 worker。无需改表或更换独立测试镜像。历史记录仍可查看，不补发验证凭据；需要导出旧问题的补丁时请重新审计和修复。详见[升级步骤](docs/zh/USAGE.md#从-025-升级)。

## Compare audits / 比较审计结果

New in `0.2.0` (still available in `0.3.0`): run `audit` twice on the same registered project. Set `BASE_TASK` and `TASK_ID` to the two returned task IDs, in that order. The comparison uses the saved snapshots, not today's files.

```sh
codesentinel compare --baseline "$BASE_TASK" --task "$TASK_ID"
codesentinel compare --baseline "$BASE_TASK" --task "$TASK_ID" --kind added --fail-on-new P1 --json
codesentinel report --task "$TASK_ID" -f summary -o counts.json
```

The second command exits **3** for any newly observed P0/P1 finding, including candidates, even outside the displayed page. The third writes a **new** file with counts only. Review even aggregate statistics before sharing. Full reports and comparisons are private. No schema change is needed for reports from the previous preview. Stop the API and worker, back up the data directory, then update the CLI, API and worker together.

控制台打开 **Reports**，选中目标报告，在同项目另一份已完成的报告旁点 **Pin baseline → Compare**。可以查看新增、变化、不再出现和未变四类，按历史页选择基线。按规则、类别和文件行列精确匹配，移动代码可能造成一增一减；不再出现不等于已修复。仅需统计时点 **Download counts only**，不要公开完整报告和对比详情。升级前请停服务并备份数据，CLI、API 和 Worker 一起更新。

## Reading the result / 如何判读

`detected` is a candidate, not a verdict. Built-in text heuristics, including TypeScript `NaN` comparisons, are not automatically confirmed. Source evidence is recorded before repair. A change to the target file, even outside the cited line, can stop a repair with `rescan`: create a fresh audit. A test runner refusal is not a passing test. This is a source-version check on the target, not a transaction over the whole repository.

`detected` 只表示候选。内置文本启发式和模型提案不能直接触发自动修复；`confirmed` 指静态证据已核实，不等于已动态复现。收到 `rescan` 请新建审计，不要强行重用旧补丁。`verified` 是隔离副本中测试与审查的结果，不表示已合并。未配置的模型、跳过的分析器或失败的外部工具要看阶段记录，不能把零发现当作项目无缺陷。

## What runs

- Discovery indexes languages, manifests, tests and imports. Optional Tree-sitter indexes call sites in Python, JS, TS/TSX, Go, Rust and Java. This is a syntax index, not runtime dispatch resolution.
- 37 correctness, 6 performance and 9 quality rules are registered. Depth varies by language; Python has the most checks. Ruff and mypy are optional adapters. Evidence, severity, validation, deduplication and state history are persisted.
- The orchestrator uses 15 stage types. An audit-only workflow records ten entries including skipped steps; a repair run records 15 entries plus five per additional round. Architecture, correctness, compatibility, performance, quality, repair, testing and independent review are distinct roles. Model output is validated data, not executable commands. Without a model the system falls back to deterministic rules and five Python edit strategies.
- Repairs target one eligible file in an independent Git worktree or disposable snapshot. Failed candidates are discarded. `fixed` and `verified` are different: no tests means no verified fix. At most three repair rounds per finding by default; ineligible findings and deterministic failures can stop sooner.
- FastAPI, Typer and a separate worker use shared services, SQLAlchemy, Alembic and SQLite. PostgreSQL support requires the `postgres` extra and a dedicated database; see the release gates. React + TypeScript + Vite + Tailwind provide eight pages and report export.

## 中文快速上手

这是单机单用户的代码质量预览版，不是正式发布版。上方命令可直接从源码启动；只有安装包时，在新的 Linux 虚拟环境里安装随附 wheel，再运行 `codesentinel serve`，浏览器打开 `http://127.0.0.1:8765/`。默认只接受启动目录下的项目。先跑 `scan` 看项目画像，再用 `audit` 看证据。`init PATH` 会写配置模板，不是扫描的必要步骤。`--auto` 仅在隔离副本中试修，不会把改动写回原项目。

### Console walkthrough / 控制台示例

The installed console ran `examples/cart`, a synthetic example in which two calls share a list. These are real screenshots of the original `0.1.0` preview, not mockups of the new comparison view. Task identifiers, paths and timing details are masked; the workflow image stops before the raw event log. The patch and test results are unchanged. No live model or container was used for this example.

以下截图来自 `0.1.0` 预览版实际运行的 `examples/cart` 样例，不展示新增的对比界面：两个调用意外共享同一个列表。任务编号、路径与时间已隐去，流程图裁去了原始事件日志，补丁和测试结果保持原样。本例不涉及生产数据、真实模型或容器验证。

![Installed console, synthetic cart example](docs/images/dashboard.png)
![Regression evidence for the cart patch](docs/images/repair.png)

[All 15 workflow entries / 完整阶段](docs/images/workflow.png) · [Mobile layout / 窄屏预览](docs/images/mobile.png)

## Models and trust / 模型与信任边界

The default configuration has **no model providers**. Only configure an approved destination when you have permission to send the project's contents. `codesentinel init PATH` writes a template; the application does **not** auto-load a project's YAML. Keep your trusted configuration outside the project, e.g. `~/.config/codesentinel/config.yaml` or an explicit `--config` file. Example for an already provisioned local model:

```yaml
models:
  providers:
    - id: local
      type: ollama
      base_url: http://127.0.0.1:11434
      model: qwen2.5-coder:7b
      temperature: 0.1
      timeout_s: 45
      max_retries: 0
      max_tokens: 1024
  routing:
    default: [local]
```

OpenAI-compatible Chat Completions, DeepSeek and Anthropic adapters are included. For authenticated endpoints reference secrets in the trusted file with `api_key: ${OPENAI_API_KEY}` or the corresponding environment variable, never a checked-in key. The config is not a key vault. Treat reports, diffs, prompts, event history and workspaces as private. Redaction is best-effort. Only install trusted Python plugins; they share the host process. Do not expose the unauthenticated console to a network or other users.

**Isolation:** project tests are blocked by default without supported rootless Podman and a prebuilt local pytest image. Only the supported pytest command is accepted in that mode. The trusted fixture runner is for this repository's reviewed tests only. A separate worktree protects source history, not the host. This edition focuses on software correctness and performance, not vulnerability discovery or exploit testing.

默认不配置模型。启用外部模型意味着可能发送项目片段；日志脱敏不能保证识别所有秘密。修复只改副本。没有符合策略的测试环境会拒绝执行，不会自动切换到宿主机跑未知代码。Web 无多用户鉴权，不能公网部署。

## Docker and development

On a **dedicated Linux host** with Docker Compose, review [the deployment guide](docs/DEPLOYMENT.md) first. The platform uses host networking to keep the API on loopback, a read-only project mount and persistent data. It is **not** the untrusted-test sandbox. No Docker socket is mounted.

```sh
docker compose build api
docker compose up -d api
# Optional queue worker after the database is ready:
docker compose --profile worker up -d worker
# Stop the console and worker, preserve data:
docker compose --profile worker down
```

Development checkout, after the source installation above:

```sh
.venv/bin/ruff check src tests scripts
.venv/bin/mypy
.venv/bin/python -m pytest --cov=codesentinel --cov-branch --cov-report=json
.venv/bin/python scripts/coverage_gate.py
.venv/bin/python -I scripts/worker_smoke.py
.venv/bin/python scripts/check_layout.py
.venv/bin/python scripts/check_deployment.py
(cd frontend && npm run typecheck && npm test && npm run build)
```

The project's own code is Apache-2.0. For the bundled console, see [third-party notices](src/codesentinel/THIRD_PARTY_NOTICES.txt), also installed under `codesentinel/` in the wheel. Run `python -I scripts/web_notices.py` after `npm ci` to compare those notices with the locked components. Review any changes before distributing a new build.

Browser prerequisites: [Playwright guide](frontend/e2e/README.md). See [verification map](docs/PROGRESS.md), [review gates](docs/RELEASE_CHECKLIST.md), [contributor guide](CONTRIBUTING.md), [code of conduct](CODE_OF_CONDUCT.md) and [Apache-2.0 license](LICENSE).
