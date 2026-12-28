# 使用说明

适用于 CodeSentinel `0.1.0`（2026-12-28 源码树）。本文覆盖安装、配置、CLI、独立 worker、REST/Web 控制台、模型提供商、PostgreSQL、测试执行限制与排障。安装、测试和本机环境的验收记录统一见 [发布检查单](../RELEASE_CHECKLIST.md)；本文只说明代码中的公开契约与已知限制。容器部署见 [部署说明](../DEPLOYMENT.md)。

## 目的与适用场景

CodeSentinel 是本地单用户的代码审计与自动修复引擎：清点项目文件，运行内置静态规则（可选叠加 ruff/mypy 适配器），可选叠加模型审查，对照被引用源码验证发现，在隔离的 Git worktree 或影子副本中生成并应用单文件补丁，可选运行项目测试，失败回滚，最后输出 JSON 与 Markdown 报告。每个阶段的状态都写入数据库，因此任务可以暂停并从检查点恢复。

它只做普通软件的正确性、质量、性能与兼容性分析，以及平台自身的运行边界防护（仅回环监听、参数校验、密钥脱敏、隔离补丁与受控测试执行）；**不做漏洞发现**，不是漏洞扫描器，也不提供漏洞利用、攻击或外部探测能力。没有多用户认证，API 只允许回环地址；租约、worktree 与报告都是本地路径，只支持单机。

## 前置条件

| 项 | 要求 |
| --- | --- |
| 操作系统与用户 | Linux，非 root 用户（受信测试模式另要求 `euid != 0`） |
| Python | `>= 3.12`（`pyproject.toml` 中 `requires-python = ">=3.12"`） |
| 依赖管理 | `uv`；源码安装和 wheel 构建脚本使用 `uv.lock` 与 `uv` |
| Git | `git` 在 `PATH` 中；修复隔离（worktree）与项目 Git 状态检测需要；缺失时 `doctor` 的 `git` 检查为 `fail` |
| 可选：静态分析器 | `ruff`、`mypy`，由 `dev` extra 安装；缺失时适配器跳过，`doctor` 的 `analyzers` 可能为 `warn` |
| 可选：Tree-sitter | `treesitter` extra，提供 `scan` 与架构图中的调用点索引；**只是可选依赖**，缺失时调用点索引为空并在 `missing` 中记录语言，不影响核心分析 |
| 可选：测试沙箱 | offline rootless `podman` 与本地镜像 `localhost/codesentinel-test:0.1.0`；未设置受信测试模式时用于运行未受信测试 |
| 可选：Web 前端构建 | Node.js 与 npm，仅在从源码构建 Web 控制台时需要 |
| 可选：PostgreSQL | `psycopg[binary]`，由 `postgres` extra 安装 |

### 从源码安装

```bash
cd /path/to/CodeSentinel
uv sync --locked --extra dev --extra treesitter
# 需要 PostgreSQL 时追加 --extra postgres
cd frontend && npm ci && npm run build && cd ..
uv run codesentinel --version
```

- `uv sync --locked` 按 `uv.lock` 解析依赖；不加 extra 也能运行核心 CLI/API。`dev` 安装 pytest、pytest-asyncio、pytest-cov、ruff、mypy、types-PyYAML；`treesitter` 安装 `tree-sitter` 与 python/javascript/typescript/go/java/rust 语法包；`postgres` 安装 `psycopg[binary]`。
- 从源码运行 Web 控制台前必须构建前端（`npm run build` 执行 `tsc -b && vite build`，产物在 `frontend/dist`）。HTTP API 和 CLI 不依赖前端文件。
- 源码树中 `serve` 会自动寻找 `frontend/dist`，通常不需要设置 `CODESENTINEL_FRONTEND_DIR`；显式设置该变量可以覆盖查找结果。
- `python -m codesentinel` 与 `python -m codesentinel.worker` 都是可用入口；`uv run codesentinel --version` 输出 `codesentinel 0.1.0`。

### 构建并安装 wheel（前端已内嵌）

Web 前端通过构建脚本打包进 wheel 的 `codesentinel/web`，安装后无需 Node.js，也不依赖源码目录：

```bash
cd /path/to/CodeSentinel
cd frontend && npm ci && npm run build && cd ..
python3 scripts/build_wheel.py --output dist
# 在目标虚拟环境中安装：
uv pip install dist/codesentinel-0.1.0-py3-none-any.whl
# 或 python3 -m pip install dist/codesentinel-0.1.0-py3-none-any.whl
codesentinel --version
```

- `scripts/build_wheel.py` 需要 `frontend/dist/index.html` 及 `assets/*.js`、`assets/*.css` 已存在，并要求 `uv` 在 `PATH` 中（它在临时目录调用 `uv build --wheel`）。缺少前端产物时报 `Missing assets: first run npm ci && npm run build in frontend/`；缺少 `uv` 时报 `uv is required to build a distribution`。
- 脚本会把前端资源复制到临时源码树的 `src/codesentinel/web/`，校验 HTML 引用的资源确实已打包，并断言 wheel 中包含 `codesentinel/web/*` 与 Alembic 迁移版本 `0001`，不包含 `node_modules`、`__pycache__`。成功后把 wheel 复制到 `--output` 目录（默认 `dist/`），并打印 SHA-256 与文件名。
- 安装后的 `serve` 会从包内 `codesentinel/web` 找到前端；`CODESENTINEL_FRONTEND_DIR` 仍可覆盖。若没有前端目录，服务只提供 API。

## 最小可运行示例

在仓库根目录执行（示例目录随源码提供）：

```bash
# 1) 只读扫描：语言、清单、测试命令与架构（不修改项目）
uv run codesentinel scan examples/no-tests

# 2) 同步跑一次完整审计，JSON 输出
uv run codesentinel audit examples/no-tests --json
#    输出形如 {"task": {...}, "findings": [...]}，记下 task.id

# 3) 查看任务状态、阶段表与计数
uv run codesentinel status <task_id>

# 4) 导出 Markdown 报告到文件
uv run codesentinel report --task <task_id> --output codesentinel-report.md
```

- 示例目录：`examples/buggy-python`（含可修复样例）、`examples/no-tests`（无测试）、`examples/clean-python`（有测试的干净项目）、`examples/multilang`（多语言与多清单）、`examples/prompt-injection`、`examples/dangerous-build`、`examples/cart`。不要在仓库的 `examples/` 上直接运行 `init`，它会写入 `codesentinel.yaml`；需要时先复制到临时目录。
- 任何命令首次构造容器时都会初始化数据目录和数据库；`scan` 对被测项目只读，但同样会创建本地数据目录。
- 没有配置模型提供商时，`audit` 仍会运行静态分析，`ai_audit` 阶段跳过并标记降级（degraded），任务可以正常完成。
- 安装后的完整校验步骤和本机测试记录见 [发布检查单](../RELEASE_CHECKLIST.md)。

## 核心用法

### 命令一览

全局选项位于根命令：`--json`、`--config/-c PATH`、`--data-dir DIR`、`--verbose/-v`、`--version`；`--help/-h` 在每个命令可用。除 `version` 外，大多数子命令也接受写在子命令后的 `--json`。

| 命令 | 作用 | 说明 |
| --- | --- | --- |
| `codesentinel init [PATH] [--force]` | 写入 `codesentinel.yaml` 模板并注册项目 | 目标是符号链接时拒绝；已有模板且未加 `--force` 时保留原文件（`config_created: false`）；该模板不会自动成为控制面配置 |
| `codesentinel scan [PATH] [--no-architecture]` | 只读检测语言、框架、清单、测试与架构 | 不修改项目、不注册项目；`--no-architecture` 跳过导入图与调用点索引 |
| `codesentinel audit [PATH] [--project-id ID] [--fix] [--max-ai-files N]` | 同步执行完整十五阶段工作流 | `--fix` 等价于 `mode=audit_fix`，只有该模式且 `repair.enabled=true` 时才规划修复；PATH 和 `--project-id` 至少给一个；结束时状态不是 `completed` 则退出码 1 |
| `codesentinel fix --task ID [--auto / --finding FID] [--max N]` | 修复已确认的发现 | 两者都不给为干跑；`--finding` 修单个；`--auto` 先完成/恢复任务，再批量修复 `confirmed` 且严重度不低于 `repair.min_severity`（即严重度编号不高于阈值）的发现；`--max` 范围 0–100 |
| `codesentinel test --task ID` | 运行项目画像里检测到的测试命令 | 在隔离副本中执行；状态 `passed` 或 `no_tests` 退出 0，其余退出 1（`--json` 模式同样退出 1） |
| `codesentinel report --task ID [-f markdown / json] [-o FILE]` | 生成或导出报告 | 不带 `-o` 打印报告；带 `-o` 写文件；`--json` 语义见下文 |
| `codesentinel status TASK_ID` | 任务、阶段、发现计数 | 不列出发现明细（JSON 里 `findings` 恒为 `[]`） |
| `codesentinel resume TASK_ID` | 从最后检查点恢复任务 | 对 `completed` 任务报错；结束时非 `completed` 退出 1 |
| `codesentinel config [get KEY / set KEY VALUE]` | 查看或修改运行时配置 | 无子命令时打印完整公开配置 JSON（不论是否加 `--json`） |
| `codesentinel doctor [--check-providers]` | 环境、分析器、沙箱、提供商诊断 | 只有总状态为 `error`（任一检查 `fail`）时退出 1；`--check-providers` 会探测已配置的模型提供商 |
| `codesentinel serve [--host H] [--port P]` | 启动 REST API 与 Web 控制台 | 只允许回环地址，默认 `127.0.0.1:8765` |
| `codesentinel version` | 打印版本 | 也可用 `codesentinel --version`；`version` 不接受 `--json` |

退出码：成功为 `0`；领域错误或结果不满足成功条件为 `1`（消息写到 stderr，前缀 `error: `）；命令行用法错误由 Typer 以非 0（通常为 2）退出。CLI 没有入队选项，`audit` 总是在当前进程同步执行；需要队列时使用 REST 加独立 worker（见下文）。

`report` 的精确语义：

- 不带 `-o`、不带 `--json`：`-f markdown`（默认）打印 Markdown，`-f json` 打印报告 `content` 的格式化 JSON。
- 不带 `-o`、带 `--json`：无论 `-f` 是什么，都输出报告 `content` 的 JSON。
- 带 `-o FILE`：按 `-f` 选择内容写入文件；带 `--json` 时输出 `{"report_id", "output", "format"}` 元数据，不带 `--json` 时打印 `report written to <FILE>`。

`test --json` 与人类可读模式的成功条件一致：只有 `passed` 和 `no_tests` 退出 0，`failed`、`error`、`timeout` 退出 1；JSON 仍会先打印到 stdout。

### JSON 输出

- `--json` 只影响成功路径（`test` 的非通过状态也会先输出 JSON 再以 1 退出）。领域错误时 stderr 打印 `error: <message>`，退出码 1，**不是 JSON**；有 `details` 时再跟一行截断到 500 字符的 JSON。脚本请以退出码为准。
- JSON 由 rich 的 `print_json` 输出：直接看终端可能带颜色与缩进，重定向或管道时是纯文本，`json.loads` 可解析。

| 命令 | JSON 形状 |
| --- | --- |
| `init --json` | `{"config_file", "config_created", "project"}` |
| `scan --json` | 画像对象：`name`、`root`、`primary_language`、`languages[]`（每项含 `language`、`files`、`lines`、`bytes`）、`ecosystems`、`manifests`（清单路径列表）、`dependencies`（`{清单路径: 依赖数}`）、`test_frameworks`、`test_command`、`has_tests`、`entry_points`、`build_scripts`、`git`、`total_files`、`source_files`、`total_lines`、`warnings`；未加 `--no-architecture` 时还有 `architecture`（`modules`、`edges`、`cycles`、`layers`、`external_packages`、`top_hubs`、`call_index`，其中 `call_index` 含 `sites`、`indexed`、`truncated`、`missing`、`malformed`） |
| `audit --json`、`status --json`、`resume --json` | `{"task": {...}, "findings": [...]}`；`audit` 在任务 `completed` 时带上最多 200 条发现，`status` 与 `resume` 的 `findings` 总是 `[]` |
| `fix --task ID --json` | 干跑：`{"task", "outcomes": [], "note": "dry run: specify --auto or --finding to execute"}`；`--auto`：`{"task", "outcomes": [...]}`；`--finding`：`{"single": {"finding": {...}, "outcome": {...}}}` |
| `test --task ID --json` | `{status, exit_code, passed, failed, errors, skipped, duration_ms, excerpt, command, notes}`；正常执行时还带 `worktree_notes`；`status` 取 `passed`、`failed`、`no_tests`、`error`、`timeout` |
| `report --task ID --json`（无 `-o`） | 报告 `content` 对象的格式化 JSON（与 `-f` 无关） |
| `report --task ID -f json`（无 `--json`） | 报告 `content` 对象的格式化 JSON |
| `report ... --output FILE --json` | `{"report_id", "output", "format"}` |
| `config --json` | 与 `GET /api/v1/config` 相同的公开配置（密钥被掩码，含 `runtime_overrides`） |
| `config get KEY --json` | `{"<key>": <value>}`；不加 `--json` 且值是标量时只打印值（例如 `3`），是对象或列表时打印 JSON |
| `config set KEY VALUE --json` | `{"key", "value"}`；不加 `--json` 时打印 `key = value` |
| `doctor --json` | `{status, version, platform, checks[], providers[], time}`；`checks[]` 每项 `{name, status, detail}`，`status` 取 `ok`、`warn`、`fail`，总状态取 `ok`、`degraded`、`error` |

`task` 对象的字段：`id`、`project_id`、`status`（`pending`、`running`、`completed`、`failed`、`paused`；模型中还定义了 `cancelled`）、`mode`（`audit`、`audit_fix`）、`config`、`summary`、`error`、`created_at`、`started_at`、`finished_at`；任务有工作流记录时还有 `workflow`（`id`、`task_id`、`status`、`current_stage`、`degraded`、`error`、`stages[]`，每个阶段含 `key`、`stage`、`status`、`started_at`、`finished_at`、`duration_ms`、`attempts`、`error`、`summary`）。`audit`、`status`、`resume` 的输出额外带 `finding_counts`（`total`、`by_severity`、`by_status`）。API 的分页对象统一为 `{items, total, page, page_size, pages}`。

### 配置文件与环境变量

配置文件只按以下顺序查找（`core/config.py::discover_config_file`）：

1. `--config` / `-c` 指定的路径；
2. 环境变量 `CODESENTINEL_CONFIG`；
3. `~/.config/codesentinel/config.yaml`；
4. 都没有则只用默认值与环境变量。

**不会**自动读取当前工作目录或被测项目里的 `codesentinel.yaml`——项目内容是数据，不是控制面配置（`tests/regression/test_runtime_contract.py::test_no_project_config_discovery` 固定了这一行为）。`codesentinel init` 只是把配置模板写进项目目录；想用它必须显式传 `--config <路径>`，并且只应指向你自己信任的目录。建议把控制面配置放在只有自己能读的目录里：

```bash
install -d -m 700 ~/.config/codesentinel
$EDITOR ~/.config/codesentinel/config.yaml   # 文案中用 ${VAR} 引用密钥
chmod 600 ~/.config/codesentinel/config.yaml
```

- 配置文件和 YAML 中的字符串支持 `${VAR}` 与 `${VAR:-默认值}` 展开（加载时解析）。建议只写引用，真实密钥放环境变量。提供商的 API key 和自定义请求头值登记到脱敏表。`config`/`providers` 不返回原始 key 或自定义头，显示 `api_key_set: true|false`。脱敏不是秘密识别保证；不要在其它配置字段、项目样例或日志中放入秘密，报告按私密数据处理。
- 数据目录默认是 `~/.local/share/codesentinel`。任意命令、API 或 worker 首次构造容器时创建 `workspaces/`、`reports/`、`logs/`、`plugins/`、`exports/` 和 SQLite 库 `codesentinel.db`；租约目录 `locks/` 在首次加锁时以 `0700` 创建。请把数据目录放在仅自己可读的主目录下并遵守本机 umask。
- 覆盖数据目录：CLI 用 `--data-dir DIR`，或设 `CODESENTINEL_DATA_DIR`（环境变量优先于 `--data-dir`）。**worker 没有 `--data-dir` 选项**，只能用环境变量或配置文件指定数据目录。

优先级：默认值 < 配置文件 < 环境变量。`--data-dir` 作为显式覆盖传入，但 `CODESENTINEL_DATA_DIR` 仍会盖过它。

- 会覆盖配置文件同名项的环境变量（`core/config.py::_env_overrides` 显式处理）：`CODESENTINEL_DATA_DIR`、`CODESENTINEL_DATABASE_URL`、`CODESENTINEL_API_HOST`、`CODESENTINEL_API_PORT`、`CODESENTINEL_LOG_LEVEL`、`CODESENTINEL_LOG_JSON`。
- 其余 `CODESENTINEL_<FIELD>`（嵌套用 `CODESENTINEL_<SECTION>__<FIELD>`，如 `CODESENTINEL_AUDIT__MAX_FILES`、`CODESENTINEL_REPAIR__MIN_SEVERITY`）由 pydantic-settings 读取；配置文件已经写了同一字段时以配置文件值为准。
- 被其他模块直接读取、不属于 `Settings` 字段的环境变量：`CODESENTINEL_CONFIG`（配置路径）、`CODESENTINEL_PROJECTS_ROOT`（API 项目根目录）、`CODESENTINEL_FRONTEND_DIR`（前端 `dist` 目录）、`CODESENTINEL_TRUSTED_FIXTURES`（受信测试模式）。
- 配置值类型或范围不合法时统一报 `error: invalid configuration; check field types and bounds`，不会回显具体值。

配置文件顶层键与默认值：

- 顶层：`data_dir`（`~/.local/share/codesentinel`）、`database_url`（空，默认 SQLite `data_dir/codesentinel.db`）、`api_host`（`127.0.0.1`）、`api_port`（`8765`）、`log_level`（`INFO`）、`log_json`（`false`）、`config_file`（只读，加载后记录来源路径）、`models`、`audit`、`repair`、`sandbox`、`workflow`、`plugins`。
- `models`：`providers[]`、`routing{}`、`circuit_breaker_threshold` 3、`circuit_breaker_cooldown_s` 60。
- `audit`：`max_files` 5000、`max_file_bytes` 1000000、`max_ai_files` 12、`max_ai_findings` 60、`severity_threshold` `P4`、`ignore_patterns` `[]`、`enabled_analyzers` `[]`、`disabled_rules` `[]`、`test_file_patterns`（默认一组测试路径模式）。
- `repair`：`enabled` `true`、`max_attempts_per_finding` 3、`max_findings_per_run` 5、`min_severity` `P3`、`run_tests` `true`、`require_review` `true`、`allow_ai_patches` `true`、`max_patch_lines` 200、`keep_worktrees` `false`。
- `sandbox`：`cpu_seconds` 180、`memory_mb` 1024、`file_size_mb` 128、`timeout_s` 300、`allow_network` `false`、`max_output_bytes` 200000、`require_network_isolation` `false`、`allowed_env`（`PATH`、`LANG`、`LC_ALL`、`TERM`、`HOME`、`TMPDIR`）。
- `workflow`：`stage_timeout_s` 600、`max_stage_retries` 1。
- `plugins`：`dirs` `[]`（另外总会加载 `data_dir/plugins` 下含 `plugin.py` 的直接子目录，以及入口点组 `codesentinel.plugins`；插件在进程内以当前用户权限运行，没有插件沙箱）。

运行时可调配置（`codesentinel config set KEY VALUE` 或 `PUT /api/v1/config`）：

- 只有 `audit`、`repair`、`sandbox`、`workflow` 四节可调，键形如 `<section>.<field>`；值先尝试按 JSON 解析，否则按字符串。结果写入 `system_config` 的 `override:<key>`，并在下次构造容器时自动套用（`services/container.py::apply_runtime_overrides`）；当前进程也会更新相关服务设置。
- 明确拒绝修改的执行策略：`sandbox.allowed_env`、`sandbox.allow_network`、`sandbox.require_network_isolation`、`repair.require_review`、`repair.allow_ai_patches`、`repair.run_tests`，报 `execution policy is not runtime-editable`。
- 键必须含点号；未知节报 `section '<x>' is not runtime-configurable` 并附允许列表；未知字段报 `unknown setting '<key>'` 并附允许字段；校验失败报 `invalid value for <key>: N validation error(s)`。`audit.severity_threshold` 要求是 `P0`–`P4` 之一（也接受 `Critical`/`High`/`Medium`/`Low`/`Info` 标签），否则报 `invalid severity threshold: <value>`。
- 例子：`codesentinel config set repair.min_severity P2`、`codesentinel config set audit.max_ai_files 5`、`codesentinel config get repair.max_attempts_per_finding`。

```yaml
# ~/.config/codesentinel/config.yaml（示例，密钥用环境变量引用）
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

插件：把含 `plugin.py` 的目录放进 `data_dir/plugins/<name>/` 或 `plugins.dirs` 中列出的目录，或在 Python 包中声明 `codesentinel.plugins` 入口点。`plugin.py` 必须定义 `register(registry)`；插件只能通过 `PluginRegistry.register_analyzer` 与 `register_rule` 注册，加载失败会隔离在 `PluginInfo.error`，不影响其他插件和主流程。插件在进程内运行，拥有当前用户权限。

### 模型提供商

提供商写在 `models.providers[]`，按角色路由写在 `models.routing{role: [id, ...]}`。不配置提供商也能用：`ai_audit` 阶段跳过并标记降级，`repair` 只用确定性单文件策略。

| `type` | 默认 `base_url` | `api_key` |
| --- | --- | --- |
| `openai` | `https://api.openai.com/v1` | 必需，否则该提供商被跳过（`api_key not configured`） |
| `deepseek` | `https://api.deepseek.com/v1` | 必需 |
| `anthropic` | `https://api.anthropic.com` | 必需 |
| `openai_compatible` | `http://127.0.0.1:8000/v1` | 可选（本地网关） |
| `ollama` | `http://127.0.0.1:11434` | 不使用 |

- `base_url` 只接受 HTTPS，或主机为 `localhost`/`127.0.0.1`/`::1` 的 HTTP；不能带用户名密码、查询串或片段，否则配置校验失败。
- `api_key` 与 `headers` 的值支持 `${VAR}`、`${VAR:-默认值}` 展开，在加载配置时解析；这些值会登记进脱敏表，`config`/`providers` 不返回原始 key 或自定义头；日志、事件与报告仍要按私密材料处理。`model_providers` 表只存非敏感字段。
- 其余字段：`id`、`model`、`temperature`（0–2，默认 0.1）、`timeout_s`（>0 且 ≤600，默认 60）、`max_retries`（0–5，默认 2）、`max_tokens`（16–200000，默认 2048）、`enabled`（默认 `true`）、`headers`。
- **`max_tokens` 是单次模型响应的 token 上限，不是下限**：调用方传入值时路由器取 `min(调用方请求值, 配置的 max_tokens)`，未传时使用配置值；OpenAI 兼容与 Anthropic 请求以 `max_tokens` 发送，Ollama 以 `options.num_predict` 发送。
- 路由 role 名：`default`、`architecture`、`bug_hunter`、`compatibility`、`performance`、`quality`、`repair`、`review`。提供方 id 非空且唯一。优先用明确的角色列表，再用 `default`。两项都不存在时，才按全部可用提供方的顺序尝试。列表去重后严格限制目的地；空列表或列出的提供方都不可用时不发请求，角色转为降级。只希望显式选中的角色可联网时设置 `default: []`。手动 `doctor --check-providers` 仍会检查所有配置且可用的提供方。
- 失败处理：每次路由在单个提供方上最多进行 `1 + max_retries` 次逻辑尝试。OpenAI 兼容端启用 JSON 模式时，HTTP 400 可能在该次尝试内去掉 `response_format` 再发一次；代理的结构化纠错也可能另发一次路由请求。超时与不可用在额度及熔断允许时才重试并退避，认证/协议错误直接跳到下一个提供方；默认连续 3 次失败后熔断 60 秒（`models.circuit_breaker_threshold`、`models.circuit_breaker_cooldown_s`），冷却中的提供方不会收到新的补全请求。全部不可用时返回 `provider_unavailable`；冷却到期后的新调用会重新尝试。在途请求不撤回，状态为路由器实例内存，不跨进程共享。
- 模型输出只是提案：会重新对照源码校验、标记 `model_proposed`、不提升严重度，也不作为自动修复的输入（按需修复要求静态确认的发现）。
- `doctor --check-providers` 发送的是健康检查 GET，而不是补全请求：OpenAI 兼容/DeepSeek 查 `GET {base_url}/models`，Anthropic 查 `GET {base_url}/v1/models`，Ollama 查 `GET {base_url}/api/tags`（还要求模型已拉取）。探测失败的提供方在诊断中记为 `warn`。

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

在启动进程前设置对应环境变量（不要写进仓库或配置文件）：

```bash
export OPENAI_API_KEY="…"
export LLM_GATEWAY_TOKEN="…"
uv run codesentinel doctor --check-providers
```

**真实模型验证状态（2026-12-28）：** 首次合成请求返回 HTTP 429，已降级，未重试。随后经独立授权，安装版质量 Agent 在另一条临时传输通道上完成了一次两行合成 Python 样例的真实推理，结构化输出通过校验。这不是各提供商原生直连、多角色协同或模型修复的验证。详见 [发布检查单](../RELEASE_CHECKLIST.md)。

### 独立 worker：入队、领取与恢复

任务行 `audit_tasks` 同时是队列项。入队只能通过 REST API：

```bash
curl -s -X POST http://127.0.0.1:8765/api/v1/audits \
  -H 'Content-Type: application/json' \
  -d '{"path": "examples/no-tests", "mode": "audit", "queue": true}'
```

- 返回 HTTP 202 和任务对象，`status` 为 `pending`、`config` 为 `{"queued": true}`；`queue: true` 时服务端不会在进程内启动执行（`start` 被忽略）。`path` 必须位于 `CODESENTINEL_PROJECTS_ROOT` 之内（默认是服务进程当前目录）。
- `queue: false` 且 `start: false` 创建的是不带 `queued` 的 `pending` 任务：服务端不跑，worker 也不会领；可用 `POST /api/v1/audits/{id}/resume` 或 `codesentinel resume <id>` 启动它。
- `POST /api/v1/audits` 的 `start` 默认是 `true`；不传 `queue` 时会在服务进程内后台执行。

启动 worker（与 API 共用同一个数据目录和配置；worker 没有 `--data-dir`）：

```bash
# worker 读取 CODESENTINEL_CONFIG / ~/.config/codesentinel/config.yaml 与 CODESENTINEL_* 环境变量
export CODESENTINEL_DATA_DIR="$HOME/.local/share/codesentinel"

uv run python -m codesentinel.worker --once      # 领取并处理至多一个任务后退出
uv run python -m codesentinel.worker             # 常驻，空闲时每 1 秒轮询
```

- 领取规则：按创建时间取最早的 `status=pending` 且 `config.queued=true` 的任务；普通 `pending`（无 `queued`）跳过。调用 `WorkflowEngine.run(task_id, expected="pending")`，竞争失败（`ConflictError`）就继续下一个候选。
- `--once`：处理完一个任务（无论成功、失败）或没有可领任务后退出。
- 恢复中断任务：

```bash
uv run python -m codesentinel.worker --recover --once
```

`--recover` 额外把 `status=running` 的任务纳入候选，以 `resume=True` 重跑：已知阶段按检查点跳过，中断时停在 `running` 的阶段重置为 `pending`，并带上 `expected="running"` 防止和别的进程抢。若另一个进程正持有该任务的租约，`exclusive()` 抛 `ConflictError`，worker 跳过它。不带 `--recover` 时，进程崩溃后遗留的 `running` 任务不会被自动重跑，需要显式恢复。

- 租约：`data_dir/locks/<sha256(task_id)>` 上的非阻塞 `flock`（`core/leases.py`），进程死亡即由内核释放，所以陈旧的 `running` 标志不会永久阻塞恢复；单机有效，不跨主机。
- 执行语义是任务级「至少一次」而非「恰好一次」：崩溃点所在的阶段会重跑，处理器在新建记录或 worktree 前会检查已有状态，但外部副作用不保证去重。
- 其他恢复入口：`codesentinel resume <task_id>`（同步）、`POST /api/v1/audits/{id}/resume`（202，后台执行；对 `completed`/`cancelled` 任务返回 409 `conflict`，消息 `Cannot resume a terminal task`）。
- `SIGINT`/`SIGTERM` 让常驻 worker 协作退出：收到信号时不会中断正在执行的任务，而是完成当前任务后退出。

### REST API 与 Web 控制台

启动服务：

```bash
# 从源码运行：先构建前端
cd frontend && npm ci && npm run build && cd ..
# 从 wheel 安装则不需要构建，前端已内嵌在 codesentinel/web
uv run codesentinel serve
# 输出：CodeSentinel API listening on http://127.0.0.1:8765 (docs at /docs)
```

前端目录解析顺序（`api/app.py::_default_frontend_dir`）：`CODESENTINEL_FRONTEND_DIR` → 包内 `codesentinel/web`（wheel 内嵌位置）→ 源码仓库的 `frontend/dist`。候选目录里必须有 `index.html`；某个候选不合格就继续看下一个，全都不存在时只提供 API，访问 `/` 会得到 API 错误 JSON。从源码运行时，只要已执行 `npm run build`，会自动命中 `frontend/dist`。

访问 `http://127.0.0.1:8765/` 打开 Web 控制台，`http://127.0.0.1:8765/docs` 是 OpenAPI 文档（`/api/v1/openapi.json`）。页面路由：`/`（Dashboard）、`/projects`、`/audits`（`/audits/:taskId`）、`/findings`、`/repairs`、`/reports`、`/agents`、`/settings`；`/settings` 展示提供商并可通过 `PUT /api/v1/config` 修改 `audit`/`repair`/`sandbox`/`workflow` 运行时配置，六项受保护的执行策略只读。Run doctor 默认不探测模型；若选中 Contact model providers，仅本次诊断对各启用且可用的内置提供商各请求一次健康信息，可能发送已配置的认证信息。模型提供商本身在配置文件中定义，Web 页面只展示。

本地前端开发（热更新）：`cd frontend && npm run dev`，Vite 监听 5173，把 `/api`（含 WebSocket）代理到 `VITE_API_TARGET`，默认 `http://127.0.0.1:8765`。

服务的访问限制（单操作者本地权限模型，不是多用户认证）：

- `serve` 只接受回环绑定 `127.0.0.1`、`localhost`、`::1`，其它 `--host` 报 `serve is loopback only` 并以非 0 退出。
- 每个 HTTP 请求与 WebSocket 都校验 `Host` 必须是 `localhost`/`127.0.0.1`/`[::1]`/`testserver`（可带端口）；携带的 `Origin` 必须与 `Host` 同源；`Sec-Fetch-Site` 不能是 `cross-site` 或 `same-site`。不满足返回 403 `origin_denied`（WebSocket 以 1008 关闭）。通过反向代理改 Host、或用局域网 IP 访问都会命中这一条。
- 正常响应附带 `X-Request-ID`、`X-Response-Time-ms`、`X-Frame-Options: DENY`、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`Cache-Control: no-store`，除 `/docs*` 外加 `Content-Security-Policy`。
- API 传入的项目路径解析后必须位于 `CODESENTINEL_PROJECTS_ROOT`（默认 `serve` 进程当前目录 `.`）之内，否则 422 `validation_error`，消息 `outside the configured project root`。相对路径相对于该根目录解析；在仓库根目录用 `uv run codesentinel serve` 时，示例里的 `examples/no-tests` 可直接用。

REST 端点（基路径 `/api/v1`）：

| 方法与路径 | 作用与主要参数 |
| --- | --- |
| `GET /health` | `{status, version, database, providers_available, time}`；数据库不可达时 `status: degraded` |
| `GET /doctor?check_providers=` | 同 `codesentinel doctor --json` |
| `GET /config` | 公开配置，密钥掩码，含 `runtime_overrides` |
| `PUT /config` | 体 `{"key", "value"}`，等同 `config set`，返回公开配置 |
| `GET /providers` | `{"providers": [...], "router": {available, skipped, routing, circuits}}`；提供商条目含 `id`、`name`、`type`、`base_url`、`model`、`enabled`、`config`（非敏感字段）、`api_key_set` |
| `GET /plugins` | `{"plugins": [{name, kind, version, path, description, status, error, registered}]}` |
| `POST /projects` | 体 `{"path", "name"?}`，201，幂等（同一路径再次注册刷新画像、`id` 不变） |
| `GET /projects?page=&page_size=&search=` | 分页项目列表 |
| `GET /projects/{project_id}` | 项目详情 |
| `POST /audits` | 体 `{"project_id"?, "path"?, "mode"?, "start"?, "queue"?, "max_ai_files"?, "repair"?}`，202；`start=true` 且 `queue=false` 时在服务进程内后台执行；`mode: "audit_fix"` 且 `repair: false` 时实际按 `audit` 执行 |
| `GET /audits?project_id=&status=&page=&page_size=` | 分页任务列表（含 `workflow_status`、`current_stage`） |
| `GET /audits/{task_id}` | 任务详情 + `workflow` + `finding_counts` |
| `POST /audits/{task_id}/resume` | 202，后台恢复；终态任务（`completed`/`cancelled`）409 |
| `GET /audits/{task_id}/findings?category=&severity=&status=&search=&page=&page_size=` | 任务内发现分页（带 `repairs` 摘要） |
| `GET /audits/{task_id}/agents` | `{"items": [...]}` 代理执行记录 |
| `GET /audits/{task_id}/workflow` | 工作流执行状态；无执行记录时 404 |
| `GET /audits/{task_id}/report` | 报告；任务状态为 `completed`/`failed`/`paused` 且尚未生成时按需构建 |
| `GET /audits/{task_id}/events?after_id=&type_prefix=&limit=` | `{"items": [...]}` 持久事件，`limit` 1–1000 |
| `GET /findings?task_id=&project_id=&category=&severity=&status=&search=&page=&page_size=` | 跨任务发现分页 |
| `GET /findings/{finding_id}` | 发现详情，含证据、历史、修复 |
| `PATCH /findings/{finding_id}/status` | 体 `{"status", "reason"?}`；非法状态迁移返回 422 `validation_error`；不能直接设为 `fixed`/`verified`/`fix_planned`（需真实修复证据） |
| `POST /findings/{finding_id}/suppress` | 体 `{"reason"?}`，默认 `suppressed by user` |
| `POST /findings/{finding_id}/repair` | 按需修复单个已确认发现，返回 `{"finding", "outcome"}`；要求任务已完成、发现为静态确认（非 `model_proposed`）且路径可修 |
| `GET /repairs?task_id=&finding_id=&page=&page_size=` | 修复尝试分页 |
| `GET /repairs/{repair_id}` | 修复尝试详情，含补丁、测试、评审、关联发现 |
| `GET /reports?page=&page_size=` | 报告列表（不含完整正文） |
| `GET /reports/by-task/{task_id}` | 按任务取报告（缺失时按需构建） |
| `GET /reports/{report_id}` | 报告详情（含 Markdown 与内容） |
| `GET /reports/{report_id}/export?format=`（`markdown` 或 `json`） | 以附件下载，`Content-Disposition` 文件名 `<task_id>.md` / `.json`；不支持的格式报 404 |
| `GET /events?task_id=&after_id=&type_prefix=&limit=` | 持久事件查询 |
| `WS /api/v1/ws/tasks/{task_id}?after_id=` | 实时任务事件流 |

错误包体统一为 `{"error": {"code", "message", "details"}}`。常见 code：`not_found`(404)、`validation_error`(422)、`config_error`(400)、`conflict`(409)、`policy_denied`(403)、`origin_denied`(403)、`provider_unavailable`(503)、`provider_error`(502)、`provider_timeout`(504)、`structured_output_invalid`(502)、`patch_error`/`patch_conflict`(422/409)、`sandbox_error`/`sandbox_timeout`(500/504)、`storage_unavailable`(503)、`http_404`/`http_405`、`internal_error`(500)。

```bash
# 典型调用（服务已在 127.0.0.1:8765 运行）
curl -s http://127.0.0.1:8765/api/v1/health
curl -s -X POST http://127.0.0.1:8765/api/v1/projects \
  -H 'Content-Type: application/json' -d '{"path": "examples/no-tests"}'
curl -s -X POST http://127.0.0.1:8765/api/v1/audits \
  -H 'Content-Type: application/json' -d '{"path": "examples/no-tests", "start": true}'
curl -s http://127.0.0.1:8765/api/v1/audits/<task_id>
```

WebSocket `/api/v1/ws/tasks/{task_id}`：先补发 `after_id` 之后最多 500 条持久事件（`{"kind": "event", "id", "task_id", "type", "payload", "created_at"}`），再发 `{"kind": "ready", "task_id", "last_event_id"}`；之后每 0.75 秒查库补发新事件，连续约 19 秒没有新事件时发 `{"kind": "heartbeat", "ts"}`。任务不存在时先收到 `{"kind": "error", "code": "not_found", "message": ...}`，随后以 4404 关闭；未通过 `allowed()` 校验时以 1008 关闭。数据库是权威来源，推送只是唤醒；事件类型包括 `task.created`、`task.status`、`stage.started`、`stage.finished`、`agent.started`、`agent.finished`、`finding.created`、`finding.status`、`repair.started`、`repair.finished`、`report.generated`、`sandbox.command`、`provider.call`、`warning`、`error`。

### PostgreSQL

默认是 SQLite（`data_dir/codesentinel.db`，WAL、外键、`busy_timeout` 5 秒、`synchronous NORMAL`）。改用 PostgreSQL：

```bash
uv sync --locked --extra postgres
export CODESENTINEL_DATABASE_URL='postgresql+psycopg://user:password@db.example:5432/codesentinel'
```

或在配置文件里写 `database_url: postgresql+psycopg://sentinel:${PG_PASSWORD}@db.example:5432/codesentinel`（`${PG_PASSWORD}` 在加载配置时展开）。需要 `psycopg` 驱动，也就是 `postgres` extra；URL 里的用户名和密码不会出现在输出里，`config`/`doctor` 将其掩码为 `postgresql+psycopg://***@host/...`，迁移与连接错误消息也做同样的脱敏。

- 模式由打包在 `codesentinel.migrations` 的 Alembic 版本管理。任何入口首次构造容器时，`Database.create_all()` 会自动执行 `alembic upgrade head`；匹配冻结初始版本的未版本化旧库会被打基线标记，不兼容的库被拒绝。一般不需要手工迁移。
- 手工执行：`uv run alembic -c alembic.ini upgrade head`（`migrations/env.py` 依次取 `CODESENTINEL_DATABASE_URL`、`Settings.load()` 解析出的 URL；`alembic.ini` 里的 `sqlalchemy.url` 只是兜底）。
- 单机限制不变：租约仍是 `data_dir/locks` 上的本地 `flock`，worktree、报告、沙箱审计日志仍在本地 `data_dir` 下，所以 PostgreSQL 不会让多个主机共享一次运行。多进程共用同一数据库时仍要避免对同一任务并发执行。
- 正式采用前，请先在自己的非生产库上运行 `alembic upgrade head` 与 `codesentinel doctor`，并把结果记录到 [发布检查单](../RELEASE_CHECKLIST.md)。

### 测试执行与受信测试模式

`codesentinel test` 与修复流程中的回归测试都经过同一个沙箱闸门（`sandbox/runner.py`、`testing/runner.py`）。

**默认（未设 `CODESENTINEL_TRUSTED_FIXTURES`）阻止未受信执行。** 未受信时命令原样（保持 `python3` 参数，不改写成解释器绝对路径）交给 `sandbox/oci.py`，并要求：本机有 `podman`、当前用户非 root、`sandbox.allow_network` 为 `false`，且待执行命令恰好是 `["python3", "-m", "pytest", "-q"]`。不满足任一项（例如缺 `podman`、命令是 `npm test` 或 `go test`、网络策略不允许）就立刻返回退出码 126、`killed_reason="blocked"`、stderr `Execution blocked: requires offline rootless Podman and the local pytest image`，测试状态记为 `error`，绝不记为 `passed`。这是默认阻止路径，不是可用的通用测试运行器；只有 Python 项目的默认 pytest 命令可能命中该路径，其他语言测试命令默认都被阻止。

使用默认路径还需要预先准备本地镜像 `localhost/codesentinel-test:0.1.0`（`--pull=never`、`--network=none`、`--read-only`、`--cap-drop=ALL`、`--user=65534:65534` 等参数见 `sandbox/oci.py` 与 `sandbox/Containerfile`）。输入归档跳过 `.env*`、`*.pem`、`*.key`、`.git`、`.venv`、`node_modules`、`__pycache__`，拒绝符号链接，归档大小与文件数有上限。

**受信测试模式（仅用于你自己信任的夹具）。** 以非 root 用户设置 `CODESENTINEL_TRUSTED_FIXTURES=1`（进程启动/容器构造时读取，root 设置无效）才改用进程内受限运行器：

```bash
CODESENTINEL_TRUSTED_FIXTURES=1 uv run codesentinel test --task <task_id>
```

该模式施加的限制：`RLIMIT_CPU`（`sandbox.cpu_seconds`）、`RLIMIT_AS`（`memory_mb`）、`RLIMIT_FSIZE`（`file_size_mb`）、`RLIMIT_CORE=0`、`RLIMIT_NOFILE=256`；环境变量白名单（`sandbox.allowed_env`，另加 `PYTHONDONTWRITEBYTECODE=1`、`CI=1`，`HOME` 指向工作目录，`TMPDIR` 指向 `<workdir>/.tmp` 或系统临时目录）；不设网络时把 `http_proxy`/`https_proxy`/`all_proxy` 等指向 `http://127.0.0.1:9` 黑洞，若 `unshare -rn true` 探测成功则用 `unshare -rn` 包住命令；拒绝传入名字含 `KEY`/`TOKEN`/`SECRET`/`PASSWORD`/`CREDENTIAL` 的环境变量；拒绝 cwd 为 `/`、`/etc`、`/proc`、`/sys`、`/dev`、`/root`、`/boot`、`/var/run`、用户家目录本身，以及 `/proc`、`/sys`、`/dev` 的子目录；超时杀进程组；每次执行向 `data_dir/logs/sandbox_audit.jsonl` 追加一条记录。

它**不是**隔离边界：进程以当前用户身份运行，能看到和读写你的全部文件和环境，项目测试代码可以读磁盘上的密钥。`doctor` 的 `sandbox_network_isolation` 检查固定为 `warn`，内容包含 `trusted fixtures are NOT isolated; Podman requires a live image test`，不要把它当成「已隔离」的绿灯。分析器、代理、插件与评审都不能绕过这个闸门，`sandbox.allow_network`、`sandbox.allowed_env`、`repair.run_tests` 等执行策略也不能在运行时修改（见「配置文件与环境变量」）。

测试执行本身的规则：

- 只运行项目画像检测出的那一条 `test_command`（Python 默认 `python3 -m pytest -q`、Node `npm test --silent`、Go `go test ./...`、Rust `cargo test --quiet`、Java `mvn -q test`、Ruby `bundle exec rspec`、PHP `vendor/bin/phpunit` 等常见形态），不会安装依赖、不会跑构建脚本；没有检测到测试命令时 `codesentinel test` 返回 `status: no_tests` 并退出 0。
- 测试输出按摘要行启发式解析（pytest/unittest/node/cargo），解析不到计数不报错；退出码 126/127 且无计数记为 `error`。
- `fixed` 表示补丁已应用且独立评审通过；只有回归测试通过且与基线相比不倒退（`compare_tests`）才会升为 `verified`，报告里的 `verified_fixed` 只统计这些。若项目有测试且 `repair.run_tests=true`，但测试被阻止、失败或无法比较基线，补丁会回滚（`rolled_back`），修复不会留在 `fixed`。只有没配置测试或关闭回归测试时，评审通过的补丁才可能停在 `fixed`（`verified=false`）。

### 输出文件

数据目录（默认 `~/.local/share/codesentinel`，可用 `--data-dir` 或 `CODESENTINEL_DATA_DIR` 改）：

```text
<data_dir>/
  codesentinel.db          SQLite 库（或改用 database_url）
  workspaces/              修复用 Git worktree 或影子副本（repair.keep_worktrees=false 时用后清理）
  reports/<task_id>.json   最终报告 JSON
  reports/<task_id>.md     最终报告 Markdown
  logs/sandbox_audit.jsonl 每次沙箱执行的审计记录（每行一条 JSON）
  locks/<sha256(task_id)>  任务租约文件（首次加锁时以 0700 创建 locks/）
  plugins/                 自动加载的本地插件目录
  exports/                 预留给导出物
```

- 报告在 `final_reporting` 阶段写入 `reports/<task_id>.json|.md`，也可用 `codesentinel report --task ID -o FILE` 或 API `GET /api/v1/reports/{report_id}/export` 导出；任务状态为 `completed`/`failed`/`paused` 且还没生成报告时，`report` 与 `GET /audits/{id}/report` 会按需构建。
- 沙箱审计记录字段：`ts`、`task_id`、`command`、`cwd`、`exit_code`、`timed_out`、`killed_reason`、`duration_ms`、`network_isolation`、`changed_files`（`added`/`modified`/`deleted`）。
- 日志只写 stderr（不落文件）：`--verbose` 为 DEBUG，`log_level` 控制级别，`log_json: true` 或 `CODESENTINEL_LOG_JSON=true` 输出 JSON 行；所有日志、事件与报告都经过脱敏格式化器，但脱敏只是兜底。
- 被审计的原项目不会被修改：补丁只应用到 `workspaces/` 里的 worktree 或影子副本，评审拒绝或测试失败即回滚并清理。

## 常见坑与错误信息

| 现象或消息 | 原因与处理 |
| --- | --- |
| `error: invalid configuration; check field types and bounds` | 配置或环境变量类型/范围不合法（不会回显具体值）。检查 `api_port`、数值字段、`models.providers` 的 `base_url` |
| `error: config file not found: <path>` | `--config` 或 `CODESENTINEL_CONFIG` 指向不存在的文件 |
| `error: cannot parse config file <path>` / `must contain a mapping at top level` | YAML 语法错误或顶层不是映射 |
| `error: not a directory: <path>` | `init` 的路径不是目录（`scan` 的对应消息是 `path is not a directory`，项目注册是 `project path is not a directory`） |
| `error: provide PATH or --project-id` | `audit` 既没给路径也没给 `--project-id` |
| `error: audit task not found: <id>` | 任务 id 不存在或数据目录换错了（worker/CLI 用了不同的 `data_dir`） |
| `error: task <id> has not produced a report yet (status: <status>)` | 任务仍在 `pending`/`running`，报告只在 `completed`/`failed`/`paused` 时按需生成 |
| `error: task <id> is already completed`（CLI `resume`）/ 409 `Cannot resume a terminal task`（API） | 不要恢复已完成（或 API 中已取消）的任务 |
| `error: Another process holds the task lease` / 409 `conflict` | 同一任务正被另一个进程或 worker 持有；等它结束，不要同时用 CLI 和 worker 跑同一任务 |
| `error: requires a completed audit and statically confirmed source finding` | 按需修复要求任务已完成、发现经静态确认且非模型提议、路径可修 |
| `error: finding in status '<x>' cannot be auto-repaired; only confirmed findings qualify` | 只有 `confirmed`/`fix_planned`/`failed`/`unresolved` 可自动修复；`verified`、`suppressed` 不行 |
| `error: repair attempt budget exhausted` | 已达 `repair.max_attempts_per_finding`（默认 3） |
| `error: architecture findings are advisory and not auto-repaired` | `CS-A…` 架构建议不参与自动修复 |
| `error: automatic repair is disabled in configuration` | `repair.enabled` 为 `false` |
| `error: no deterministic strategy for this rule and no model provider is available` | 该规则没有确定性修复策略，且没有可用模型提供商 |
| `error: max must be between 0 and 100` / `finding belongs to a different task` | `fix --max` 越界，或 `--finding` 不属于 `--task` |
| `error: execution policy is not runtime-editable` / `config key must look like '<section>.<field>'` / `section '<x>' is not runtime-configurable` / `unknown setting '<key>'` / `invalid value for <key>: N validation error(s)` | `config set` 只接受 `audit`、`repair`、`sandbox`、`workflow` 的字段，且执行策略字段被锁定；检查键名与值范围 |
| `error: unknown config key: <key>` | `config get` 的键在公开配置里不存在（例如拼写错误）；查找只按字典键逐层走，不能索引列表元素 |
| `error: refusing to write a symbolic link` | `init` 目标 `codesentinel.yaml` 是符号链接 |
| `serve is loopback only` | `serve --host` 不是 `127.0.0.1`/`localhost`/`::1` |
| 403 `origin_denied` / WebSocket 1008 | `Host` 不是 localhost/回环，或 `Origin` 与 `Host` 不同源，或 `Sec-Fetch-Site` 为 cross-site/same-site；用 `http://127.0.0.1:8765` 直接访问，不要经改 Host 的反向代理 |
| 422 `outside the configured project root` | API 传入的 `path` 不在 `CODESENTINEL_PROJECTS_ROOT` 内；默认是 `serve` 进程的当前目录 |
| `error: database migration failed: …` / `database unavailable` / `cannot create database engine` | 数据目录不可写、磁盘满或 `database_url` 错误；消息中的凭据已掩码 |
| `test` 结果为 `error`、`notes` 含 blocked 字样；`test` 退出 1 | 默认未受信模式阻止执行；见「测试执行与受信测试模式」 |
| `doctor` 中 `git` 为 `fail` | `git` 未安装或不在 `PATH`；worktree 隔离不可用 |
| `doctor` 中 `analyzers` 为 `warn`、总状态 `degraded` | `ruff` 缺失或核心规则适配器不可用（可选）；`uv sync --locked --extra dev --extra treesitter` 可补齐分析器与 Tree-sitter |
| `doctor` 中 `data_dir` 为 `fail` / `disk` 为 `warn` | 数据目录不可写，或空闲空间低于 200 MiB |
| `doctor` 总状态总是 `degraded` | `sandbox_network_isolation` 固定为 `warn`；只要没有 `fail` 检查，退出码仍为 0 |
| `init --json` 里 `config_created: false` | 目录里已有 `codesentinel.yaml`，未覆盖；需要覆盖加 `--force` |
| `--json` 时输出不是 JSON | 出错走 stderr 的 `error: …`；成功输出在管道/重定向下才是纯 JSON（`test` 非通过时会先输出 JSON 再退出 1） |
| worker 启动了但任务一直 `pending` | 任务不是用 `queue: true` 创建的，或 worker 用了另一个 `data_dir`（worker 没有 `--data-dir`，检查 `CODESENTINEL_DATA_DIR` 与配置文件） |
| 崩溃后任务停在 `running` | 不带 `--recover` 的 worker 不会重领；用 `--recover` 或 `resume` 显式恢复 |
| `scan` 结果里 `architecture.call_index.sites` 为空、`missing` 有语言名 | 未安装 `treesitter` extra，或该语言语法包缺失；核心分析不受影响 |
| Web 页面只看到 API 错误 JSON | 没有找到含 `index.html` 的前端目录；从源码运行时先执行 `cd frontend && npm ci && npm run build`，或使用内嵌前端的 wheel；也可显式 `export CODESENTINEL_FRONTEND_DIR="$PWD/frontend/dist"` |
| 模型提供商被跳过或 `provider_unavailable` | 检查 `enabled`、`api_key` 是否配置、`base_url` 是否合法；429/5xx/超时会按重试与熔断规则降级，真实模型验证状态见上文与发布检查单 |

## 参考与链接

- [架构说明（中文）](ARCHITECTURE.md) · [Architecture (English)](../en/ARCHITECTURE.md)
- [部署说明：容器与 CI](../DEPLOYMENT.md)
- [发布检查单](../RELEASE_CHECKLIST.md) · [工程账本](../PROGRESS.md)
- [贡献指南](../../CONTRIBUTING.md) · [安全策略](../../SECURITY.md) · [行为准则](../../CODE_OF_CONDUCT.md) · [README](../../README.md) · [许可证](../../LICENSE)

## 验证状态

本文只记录源码中的公开用法与限制，不声明测试或验收通过。安装、测试、PostgreSQL/容器/真实模型等验证记录统一以 [发布检查单](../RELEASE_CHECKLIST.md) 为准。截至 2026-12-28，真实模型调用只有一次经临时传输桥返回 HTTP 429 并按设计降级，尚无成功的真实模型端到端结果；该结果不能写成通过，也不应据此重试或宣称模型链路已验证。
